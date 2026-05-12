# -*- coding: utf-8 -*-
"""Intraday buy/sell signal monitoring service.

Runs during market hours, comparing real-time data against the latest
post-close analysis report to detect signal changes.
"""

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from src.core.trading_calendar import get_open_markets_today, get_market_for_stock
from src.monitor.signal_extractor import MonitorSignal, SignalExtractor
from src.monitor.signal_tracker import SignalChange, SignalTracker
from src.analyzer import AnalysisResult

logger = logging.getLogger(__name__)


class MonitorService:
    """Orchestrate intraday signal monitoring.

    Responsibilities:
    1. Load the latest post-close analysis report per monitored code
    2. Fetch real-time quotes and extract current signals
    3. Compare against last-pushed state; identify changes
    4. Push notifications (full at open, diff-only thereafter)
    """

    def __init__(
        self,
        stock_codes: List[str],
        config,
        signal_tracker: SignalTracker,
        signal_extractor: SignalExtractor,
        db,
        fetcher_manager,
        notifier,
    ):
        self.stock_codes = stock_codes
        self.config = config
        self.tracker = signal_tracker
        self.extractor = signal_extractor
        self.db = db
        self.fetcher = fetcher_manager
        self.notifier = notifier

    # ------------------------------------------------------------------
    # Core cycle
    # ------------------------------------------------------------------

    def run_once(self) -> Tuple[List[SignalChange], bool]:
        """Execute one monitoring cycle.

        Returns:
            (changes, is_full_push)
            - changes: list of signal diffs (empty if nothing changed)
            - is_full_push: True if this is the first push of the session
        """
        open_markets = get_open_markets_today()
        if not open_markets:
            logger.info("Monitor: all markets closed, skipping cycle")
            return [], False

        # Determine if this is the first push of the session
        # (tracker has no prior state for any monitored code)
        is_full_push = self._is_first_push()

        # 1. Load baseline reports from DB
        baseline = self._load_baseline_reports()

        # 2. Build current signals (baseline advice + real-time prices)
        current_signals = self._build_current_signals(baseline)

        if not current_signals:
            logger.info("Monitor: no baseline reports available, skipping")
            return [], is_full_push

        # 3. Compute diffs against last-pushed state
        changes = self.tracker.compute_diff(current_signals)

        # 4. Persist current state for next cycle
        self.tracker.update_all(current_signals)

        # 5. Mark today's full push as sent
        if is_full_push and current_signals:
            today_str = datetime.now().strftime("%Y-%m-%d")
            self.tracker.mark_full_push_sent(today_str)

        if is_full_push:
            logger.info(
                "Monitor: full push — %d codes, %d changes",
                len(current_signals), len(changes),
            )
        elif changes:
            logger.info("Monitor: diff push — %d changes", len(changes))
        else:
            logger.debug("Monitor: no signal changes detected")

        return changes, is_full_push

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _is_first_push(self) -> bool:
        """Return True if today has NOT had a full push yet."""
        today_str = datetime.now().strftime("%Y-%m-%d")
        return not self.tracker.is_full_push_sent_today(today_str)

    def _load_baseline_reports(self) -> Dict[str, AnalysisResult]:
        """Load the latest AnalysisResult for each monitored code from DB.

        Returns dict {code: AnalysisResult}. Codes with no stored report
        are silently skipped.
        """
        reports: Dict[str, AnalysisResult] = {}
        for code in self.stock_codes:
            history = self.db.get_analysis_history(code=code, days=3, limit=1)
            if not history:
                logger.debug("Monitor: no baseline report for %s", code)
                continue
            latest = history[0]

            # Read sniper point columns directly from AnalysisHistory row
            sniper_ideal_buy = getattr(latest, 'ideal_buy', None)
            sniper_secondary_buy = getattr(latest, 'secondary_buy', None)
            sniper_stop_loss = getattr(latest, 'stop_loss', None)
            sniper_take_profit = getattr(latest, 'take_profit', None)

            # Extract fields from raw_result JSON if available
            current_price = None
            change_pct = None
            analysis_summary = ""
            buy_reason = ""
            no_position_text = ""
            has_position_text = ""
            raw = getattr(latest, "raw_result", None)
            if raw and isinstance(raw, str):
                try:
                    parsed = json.loads(raw)
                    current_price = parsed.get("current_price")
                    change_pct = parsed.get("change_pct")
                    analysis_summary = parsed.get("analysis_summary", "") or ""
                    buy_reason = parsed.get("buy_reason", "") or ""
                    pa = parsed.get("dashboard", {}).get("core_conclusion", {}).get("position_advice", {})
                    if isinstance(pa, dict):
                        no_position_text = pa.get("no_position", "") or ""
                        has_position_text = pa.get("has_position", "") or ""
                except (json.JSONDecodeError, TypeError):
                    pass

            try:
                result = AnalysisResult(
                    code=latest.code,
                    name=latest.name or latest.code,
                    sentiment_score=latest.sentiment_score or 50,
                    trend_prediction=latest.trend_prediction or "震荡",
                    operation_advice=latest.operation_advice or "持有",
                    confidence_level="中",
                    current_price=current_price,
                    change_pct=change_pct,
                    analysis_summary=analysis_summary,
                    buy_reason=buy_reason,
                    ideal_buy=sniper_ideal_buy,
                    secondary_buy=sniper_secondary_buy,
                    stop_loss=sniper_stop_loss,
                    take_profit=sniper_take_profit,
                )
                # Attach raw position texts for downstream enrichment
                setattr(result, '_no_position_text', no_position_text)
                setattr(result, '_has_position_text', has_position_text)
                reports[code] = result
            except Exception as e:
                logger.warning("Monitor: failed to reconstruct result for %s: %s", code, e)
        return reports

    def _build_current_signals(self, baseline: Dict[str, AnalysisResult]) -> Dict[str, MonitorSignal]:
        """Extract signals from baseline reports, enriching with real-time prices."""
        signals: Dict[str, MonitorSignal] = {}
        for code, result in baseline.items():
            signal = self.extractor.extract(result)
            signal.no_position_text = getattr(result, '_no_position_text', '') or ''
            signal.has_position_text = getattr(result, '_has_position_text', '') or ''

            # Enrich with real-time price if available
            try:
                quote = self.fetcher.get_realtime_quote(code, log_final_failure=False)
                if quote and quote.price:
                    signal.current_price = quote.price
                    signal.change_pct = getattr(quote, "change_pct", None)
                    if getattr(quote, "name", None):
                        signal.name = quote.name
            except Exception as e:
                logger.debug("Monitor: real-time quote unavailable for %s: %s", code, e)

            signals[code] = signal
        return signals

    # ------------------------------------------------------------------
    # Push
    # ------------------------------------------------------------------

    def _push_signals(self, changes: List[SignalChange], is_full: bool):
        """Format and send signal notifications."""
        if not changes:
            return
        if not self.notifier.is_available():
            logger.info("Monitor: notifier unavailable, skipping push")
            return

        report = self._format_report(changes, is_full)
        try:
            self.notifier.send(report, email_subject="买卖点提醒")
            logger.info("Monitor: pushed %s report (%d codes)", "full" if is_full else "diff", len(changes))
        except Exception as e:
            logger.error("Monitor: push failed: %s", e)

    def _format_report(self, changes: List[SignalChange], is_full: bool) -> str:
        """Build the markdown notification body."""
        now = datetime.now().strftime("%H:%M")

        # Sort: BUY first, HOLD mid, SELL last
        _order = {"BUY": 0, "HOLD": 1, "SELL": 2}
        changes = sorted(changes, key=lambda c: _order.get(c.new_no_position_signal, 1))

        if is_full:
            lines = [
                f"## 📡 盘中信号监控 — {now} 开盘全量推送",
                "",
                f"> 监控 {len(changes)} 只标的 | 基于上一交易日收盘后最新分析报告",
                "",
                "| 标的 | 代码 | 现价 | 涨跌 | 空仓建议 | 持仓建议 |",
                "|------|------|------|------|----------|----------|",
            ]
            for c in changes:
                price = f"{c.current_price:.2f}" if c.current_price else "—"
                pct = f"{c.change_pct:+.1f}%" if c.change_pct is not None else "—"
                lines.append(
                    f"| {c.name} | {c.code} | {price} | {pct} "
                    f"| {c.new_no_position_signal} | {c.new_has_position_signal} |"
                )
        else:
            lines = [
                f"## 📡 盘中信号变化 — {now}",
                "",
                f"> {len(changes)} 只标的信号发生变化",
                "",
                "| 标的 | 代码 | 现价 | 涨跌 | 空仓 | 持仓 |",
                "|------|------|------|------|------|------|",
            ]
            for c in changes:
                price = f"{c.current_price:.2f}" if c.current_price else "—"
                pct = f"{c.change_pct:+.1f}%" if c.change_pct is not None else "—"
                no_pos_change = self._arrow(c.old_no_position_signal, c.new_no_position_signal)
                has_pos_change = self._arrow(c.old_has_position_signal, c.new_has_position_signal)
                lines.append(
                    f"| {c.name} | {c.code} | {price} | {pct} "
                    f"| {no_pos_change} | {has_pos_change} |"
                )

        # Append per-stock signal detail
        # BUY  → structured sniper points (or fallback to raw text)
        # SELL → structured sniper points (or fallback to raw text)
        # HOLD → nothing
        detail_lines = []
        for c in changes:
            price = f"现价 {c.current_price:.2f}" if c.current_price else "现价 —"
            pct = f" ({c.change_pct:+.1f}%)" if c.change_pct is not None else ""
            label = c.report_operation_advice

            if c.new_no_position_signal == "BUY":
                parts = []
                if c.ideal_buy:
                    parts.append(f"入场: {c.ideal_buy:.2f}")
                if c.stop_loss:
                    parts.append(f"止损: {c.stop_loss:.2f}")
                if c.take_profit:
                    parts.append(f"目标: {c.take_profit:.2f}")
                if parts:
                    detail_lines.append(
                        f"- **{c.name}** ({c.code}) — {price}{pct} | "
                        f"{label} | " + " | ".join(parts)
                    )
                elif c.no_position_text:
                    detail_lines.append(
                        f"- **{c.name}** ({c.code}) — {price}{pct} | "
                        f"{label} → {c.no_position_text}"
                    )

            elif c.new_has_position_signal == "SELL":
                parts = []
                if c.stop_loss:
                    parts.append(f"止损: {c.stop_loss:.2f}")
                if c.take_profit:
                    parts.append(f"目标: {c.take_profit:.2f}")
                if parts:
                    detail_lines.append(
                        f"- **{c.name}** ({c.code}) — {price}{pct} | "
                        f"{label} | " + " | ".join(parts)
                    )
                elif c.has_position_text:
                    detail_lines.append(
                        f"- **{c.name}** ({c.code}) — {price}{pct} | "
                        f"{label} → {c.has_position_text}"
                    )

        if detail_lines:
            lines.append("")
            lines.append("---")
            lines.append("")
            for dl in detail_lines:
                lines.append(dl)
        lines.append("")

        return "\n".join(lines)

    @staticmethod
    def _arrow(old: Optional[str], new: str) -> str:
        """Format a signal change as 'OLD → NEW' or just 'NEW' for new codes."""
        if old is None:
            return new
        if old == new:
            return new
        return f"{old} → {new}"

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def run_loop(self, interval_minutes: int = 30):
        """Run monitoring loop during market hours.

        Sleeps until the next :00 or :30 mark between cycles. Exits when
        all monitored markets have closed for the day.
        """
        logger.info(
            "Monitor: starting loop — %d codes, interval=%d min",
            len(self.stock_codes), interval_minutes,
        )

        while True:
            open_markets = get_open_markets_today()
            if not open_markets:
                logger.info("Monitor: all markets closed, exiting loop")
                break

            changes, is_full = self.run_once()

            if is_full or changes:
                self._push_signals(changes, is_full)

            # Sleep until next check point
            self._sleep_to_next_check(interval_minutes)

    def _sleep_to_next_check(self, interval_minutes: int):
        """Sleep until the next :00 or :30 minute mark."""
        now = datetime.now()
        current_minute = now.minute
        # Find the next interval boundary
        remainder = current_minute % interval_minutes
        if remainder == 0:
            # Right on the boundary — wait full interval
            wait = interval_minutes * 60
        else:
            wait = (interval_minutes - remainder) * 60
        # Subtract seconds to land just before the boundary
        wait -= now.second
        if wait < 0:
            wait = 60  # safety floor
        logger.debug("Monitor: sleeping %d seconds until next check", wait)
        time.sleep(wait)
