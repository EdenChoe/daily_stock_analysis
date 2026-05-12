# -*- coding: utf-8 -*-
"""Persist last-pushed signal state to a lightweight SQLite table.

Uses a standalone sqlite3 connection (not the main SQLAlchemy engine) so that
the monitor module has zero impact on the existing storage layer. The table
is created on first use.
"""

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from src.monitor.signal_extractor import MonitorSignal

logger = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS monitor_signal_state (
    code                TEXT PRIMARY KEY,
    no_position_signal  TEXT NOT NULL DEFAULT 'HOLD',
    has_position_signal TEXT NOT NULL DEFAULT 'HOLD',
    last_pushed_at      TEXT NOT NULL,
    baseline_query_id   TEXT
);
"""

DAILY_STATE_DDL = """
CREATE TABLE IF NOT EXISTS monitor_daily_state (
    date                TEXT PRIMARY KEY,
    full_push_sent_at   TEXT NOT NULL
);
"""


@dataclass
class SignalChange:
    """A detected change in signal state for a monitored code."""

    code: str
    name: str
    old_no_position_signal: Optional[str]  # None means this code is new
    new_no_position_signal: str
    old_has_position_signal: Optional[str]
    new_has_position_signal: str
    current_price: Optional[float] = None
    change_pct: Optional[float] = None
    # Baseline report context (for notification enrichment)
    analysis_summary: str = ""
    buy_reason: str = ""
    report_operation_advice: str = ""
    trend_prediction: str = ""
    no_position_text: str = ""   # 空仓买卖点原文
    has_position_text: str = ""  # 持仓买卖点原文
    # Structured sniper points (Float from AnalysisHistory)
    ideal_buy: Optional[float] = None
    secondary_buy: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None


class SignalTracker:
    """Track last-pushed signal state for each code and compute diffs.

    The tracker stores (no_position_signal, has_position_signal) per code.
    A diff is emitted when either signal changes from its last-pushed value.
    """

    def __init__(self, db_path: str = ":memory:"):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(DDL)
        self._conn.execute(DAILY_STATE_DDL)
        self._conn.commit()

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def get_last_signal(self, code: str) -> Optional[Dict]:
        """Return the last-pushed signal for *code*, or None."""
        row = self._conn.execute(
            "SELECT * FROM monitor_signal_state WHERE code = ?", (code,)
        ).fetchone()
        if row is None:
            return None
        return dict(row)

    def update_signal(self, code: str, no_pos: str, has_pos: str):
        """Insert or update the last-pushed signal for a single code."""
        now = datetime.now().isoformat()
        self._conn.execute(
            """
            INSERT INTO monitor_signal_state
                (code, no_position_signal, has_position_signal, last_pushed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                no_position_signal  = excluded.no_position_signal,
                has_position_signal = excluded.has_position_signal,
                last_pushed_at      = excluded.last_pushed_at
            """,
            (code, no_pos, has_pos, now),
        )
        self._conn.commit()

    def update_all(self, current_signals: Dict[str, MonitorSignal]):
        """Bulk-update last-pushed state for every code in *current_signals*."""
        for code, sig in current_signals.items():
            self.update_signal(
                code, no_pos=sig.no_position_signal, has_pos=sig.has_position_signal
            )

    # ------------------------------------------------------------------
    # Daily state (full-push tracking)
    # ------------------------------------------------------------------

    def is_full_push_sent_today(self, date_str: str) -> bool:
        """Check if today's date already has a full push recorded."""
        row = self._conn.execute(
            "SELECT 1 FROM monitor_daily_state WHERE date = ?", (date_str,)
        ).fetchone()
        return row is not None

    def mark_full_push_sent(self, date_str: str) -> None:
        """Record that a full push was sent for today."""
        now = datetime.now().isoformat()
        self._conn.execute(
            "INSERT OR REPLACE INTO monitor_daily_state (date, full_push_sent_at) VALUES (?, ?)",
            (date_str, now),
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Diff computation
    # ------------------------------------------------------------------

    def compute_diff(
        self, current_signals: Dict[str, MonitorSignal]
    ) -> List[SignalChange]:
        """Compare *current_signals* against last-pushed state.

        Returns a SignalChange for every code where either the no-position
        or has-position signal differs from what was last pushed.  Codes
        that have never been pushed are treated as changes (old = None).
        """
        changes: List[SignalChange] = []

        # Load last-pushed state for all codes in one query
        codes = list(current_signals.keys())
        if not codes:
            return changes

        placeholders = ",".join("?" for _ in codes)
        rows = self._conn.execute(
            f"SELECT * FROM monitor_signal_state WHERE code IN ({placeholders})",
            codes,
        ).fetchall()
        last_state: Dict[str, Dict] = {r["code"]: dict(r) for r in rows}

        for code, sig in current_signals.items():
            prev = last_state.get(code)
            no_changed = prev is None or prev["no_position_signal"] != sig.no_position_signal
            has_changed = prev is None or prev["has_position_signal"] != sig.has_position_signal

            if no_changed or has_changed:
                changes.append(
                    SignalChange(
                        code=code,
                        name=sig.name,
                        old_no_position_signal=prev["no_position_signal"] if prev else None,
                        new_no_position_signal=sig.no_position_signal,
                        old_has_position_signal=prev["has_position_signal"] if prev else None,
                        new_has_position_signal=sig.has_position_signal,
                        current_price=sig.current_price,
                        change_pct=sig.change_pct,
                        analysis_summary=sig.analysis_summary,
                        buy_reason=sig.buy_reason,
                        report_operation_advice=sig.report_operation_advice,
                        trend_prediction=sig.trend_prediction,
                        no_position_text=sig.no_position_text,
                        has_position_text=sig.has_position_text,
                        ideal_buy=sig.ideal_buy,
                        secondary_buy=sig.secondary_buy,
                        stop_loss=sig.stop_loss,
                        take_profit=sig.take_profit,
                    )
                )

        return changes
