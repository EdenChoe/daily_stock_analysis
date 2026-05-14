# -*- coding: utf-8 -*-
"""Intraday buy/sell signal monitoring service (persistent daemon).

Continuously detects signal changes relative to the latest post-close
analysis report; computes/pushes only during market sessions, sleeps
otherwise — never exits automatically.
"""

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from src.core.trading_calendar import (
    get_open_markets_today,
    get_market_for_stock,
    is_market_session_ended,
    get_market_session_status,
)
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

        Skips computation and returns empty when no monitored market is
        currently in an active trading session (pre-open, lunch-break,
        post-close, or non-trading day).

        Returns:
            (changes, is_full_push)
            - changes: list of signal diffs (empty if nothing changed)
            - is_full_push: True if this is the first push of the session
        """
        open_markets = get_open_markets_today()
        if not open_markets:
            logger.info("Monitor: all markets closed, skipping cycle")
            return [], False

        any_in_session = any(
            get_market_session_status(get_market_for_stock(code) or "cn") == "in-session"
            for code in self.stock_codes
        )
        if not any_in_session:
            logger.debug("Monitor: no monitored market currently in session, skipping cycle")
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

        # Full push: include ALL monitored codes regardless of signal change.
        # The diff (changes) is only for intra-session incremental pushes;
        # the opening push must report every stock so users see a complete
        # morning snapshot.
        if is_full_push:
            full_changes = self._build_full_changes(current_signals)
            logger.info(
                "Monitor: full push — %d codes, %d changes",
                len(current_signals), len(changes),
            )
            return full_changes, True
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

    def _refresh_stock_list(self) -> None:
        """Re-read MONITOR_STOCK_LIST from .env and update self.stock_codes.

        Called once per calendar day so that edits to .env take effect
        without restarting the daemon.  New codes are logged; removed codes
        are silently dropped from subsequent cycles.
        """
        from src.config import Config

        raw = Config._resolve_env_value(
            'MONITOR_STOCK_LIST', default='', prefer_env_file=True,
        )
        new_codes = [
            (c or "").strip().upper()
            for c in (raw or "").split(",")
            if (c or "").strip()
        ]

        old_set = set(self.stock_codes)
        new_set = set(new_codes)

        if new_set == old_set:
            return

        added = new_set - old_set
        removed = old_set - new_set

        logger.info(
            "Monitor: stock list changed — +%s -%s → %d codes",
            ",".join(sorted(added)) if added else "0",
            ",".join(sorted(removed)) if removed else "0",
            len(new_codes),
        )
        self.stock_codes = new_codes

    def _ensure_fresh_baselines(self) -> None:
        """Run analysis for stocks whose latest report predates today.

        Called once per trading day before the first monitor cycle.  Guards:
        - Runs at most once per calendar day (idempotent).
        - Re-reads MONITOR_STOCK_LIST from .env each day so edits take effect
          without restarting the daemon.
        - Only refreshes stocks whose market is open today.
        - Failures are logged but never crash the monitor loop.
        """
        today_str = datetime.now().strftime("%Y-%m-%d")
        if getattr(self, '_daily_refresh_done_for', '') == today_str:
            return

        # --- Re-read monitor list from env (picks up .env edits) ---
        self._refresh_stock_list()

        # Determine which markets are open today so we only refresh stocks
        # that can actually be analysed right now.
        open_markets = get_open_markets_today()

        stale_codes: List[str] = []
        for code in self.stock_codes:
            market = get_market_for_stock(code)
            if market is not None and market not in open_markets:
                continue  # market closed today — no point refreshing yet

            history = self.db.get_analysis_history(code=code, days=1, limit=1)
            if not history:
                stale_codes.append(code)
                continue

            created = getattr(history[0], 'created_at', None)
            if created is None:
                stale_codes.append(code)
                continue

            if isinstance(created, str):
                created_date = created[:10]
            else:
                created_date = created.strftime("%Y-%m-%d")
            if created_date < today_str:
                stale_codes.append(code)

        self._daily_refresh_done_for = today_str

        if not stale_codes:
            logger.debug("Monitor: daily refresh — all %d codes already fresh", len(self.stock_codes))
            return

        logger.info(
            "Monitor: daily refresh — %d/%d codes need fresh analysis: %s",
            len(stale_codes), len(self.stock_codes), ", ".join(stale_codes),
        )

        try:
            from src.core.pipeline import StockAnalysisPipeline

            pipeline = StockAnalysisPipeline(
                config=self.config,
                max_workers=2,
            )
            results = pipeline.run(
                stock_codes=stale_codes,
                send_notification=False,  # monitor handles the first push
            )
            success = len(results) if results else 0
            failed = len(pipeline.failed_items) if pipeline.failed_items else 0
            logger.info(
                "Monitor: daily refresh complete — %d succeeded, %d failed",
                success, failed,
            )
        except Exception as e:
            logger.error(
                "Monitor: daily refresh failed: %s. "
                "Monitor will continue with existing baseline reports.",
                e,
            )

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

    def _build_full_changes(
        self, current_signals: Dict[str, MonitorSignal]
    ) -> List[SignalChange]:
        """Build SignalChange entries for *every* code in current_signals.

        Old signal values are set to None so the formatter renders a clean
        snapshot table rather than diff arrows.  Used only for the first push
        of the day (opening full push).
        """
        from src.monitor.signal_tracker import SignalChange

        changes: List[SignalChange] = []
        for code, sig in current_signals.items():
            changes.append(
                SignalChange(
                    code=code,
                    name=sig.name,
                    old_no_position_signal=None,
                    new_no_position_signal=sig.no_position_signal,
                    old_has_position_signal=None,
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

    def _build_current_signals(self, baseline: Dict[str, AnalysisResult]) -> Dict[str, MonitorSignal]:
        """Extract signals from baseline reports, enriching with real-time prices.

        After enrichment, OVERRIDES the no_position_signal and has_position_signal
        with intraday price-based signals computed from real-time price vs the
        report's structured levels (ideal_buy / stop_loss / take_profit).
        """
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

            # Compute intraday signals based on real-time price vs report levels
            if signal.current_price is not None:
                intraday_no_pos, intraday_has_pos, reason = self._compute_intraday_signal(
                    current_price=signal.current_price,
                    report_advice=signal.report_operation_advice,
                    ideal_buy=signal.ideal_buy,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit,
                )
                signal.no_position_signal = intraday_no_pos
                signal.has_position_signal = intraday_has_pos
                signal.analysis_summary = reason  # reuse field for intraday reason
            # If no realtime price, keep the report's original signals

            signals[code] = signal
        return signals

    @staticmethod
    def _compute_intraday_signal(
        current_price: float,
        report_advice: str,
        ideal_buy: Optional[float],
        stop_loss: Optional[float],
        take_profit: Optional[float],
    ) -> Tuple[str, str, str]:
        """Compute intraday signals from real-time price vs report price levels.

        Returns (no_position_signal, has_position_signal, reason_string).
        Signals use the same BUY/HOLD/SELL constants as _advice_to_signal().

        Rules:
          No-position (空仓):
            price <= stop_loss → HOLD (破位，不建议入场)
            stop_loss < price <= ideal_buy → BUY (在入场区间)
            ideal_buy < price <= take_profit → HOLD (已过入场点)
            price > take_profit → SELL (目标已达，勿追)

          Has-position (持仓):
            price <= stop_loss → SELL (跌破止损)
            stop_loss < price <= take_profit → HOLD (持有中)
            price > take_profit → SELL (到达止盈目标)
        """
        from src.monitor.signal_extractor import _advice_to_signal

        # Default: fall back to report advice if levels are missing
        if ideal_buy is None and stop_loss is None and take_profit is None:
            sig = _advice_to_signal(report_advice)
            return sig, sig, "无结构化价位，沿用报告信号"

        # Compute no-position signal
        if stop_loss is not None and current_price <= stop_loss:
            no_pos = "HOLD"
            no_reason = f"现价{current_price:.3f}≤止损{stop_loss:.3f}，不入场"
        elif take_profit is not None and current_price >= take_profit:
            no_pos = "SELL"
            no_reason = f"现价{current_price:.3f}≥目标{take_profit:.3f}，勿追"
        elif ideal_buy is not None and current_price <= ideal_buy:
            no_pos = "BUY"
            no_reason = f"现价{current_price:.3f}≤入场{ideal_buy:.3f}，可介入"
        elif ideal_buy is not None:
            no_pos = "HOLD"
            no_reason = f"现价{current_price:.3f}＞入场{ideal_buy:.3f}，已错过理想点位"
        elif stop_loss is not None and take_profit is not None:
            # Have stop+target but no ideal_buy — use midpoint heuristic
            if current_price <= stop_loss:
                no_pos = "HOLD"
                no_reason = f"现价{current_price:.3f}≤止损，不入场"
            elif current_price >= take_profit:
                no_pos = "SELL"
                no_reason = f"现价{current_price:.3f}≥目标，勿追"
            else:
                no_pos = "HOLD"
                no_reason = "无入场价位参考"
        else:
            no_pos = _advice_to_signal(report_advice)
            no_reason = "不足以判断"

        # Compute has-position signal
        if stop_loss is not None and current_price <= stop_loss:
            has_pos = "SELL"
            has_reason = f"现价{current_price:.3f}≤止损{stop_loss:.3f}，止损离场"
        elif take_profit is not None and current_price >= take_profit:
            has_pos = "SELL"
            has_reason = f"现价{current_price:.3f}≥目标{take_profit:.3f}，止盈离场"
        else:
            has_pos = "HOLD"
            has_reason = "持有观察"

        # Combine reasons for display
        reason = f"{no_reason}；{has_reason}"
        return no_pos, has_pos, reason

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
                "| 标的 | 代码 | 现价 | 涨跌 | 盘中空仓 | 盘中持仓 |",
                "|------|------|------|------|----------|----------|",
            ]
            for c in changes:
                price = f"{c.current_price:.2f}" if c.current_price else "—"
                pct = f"{c.change_pct:+.1f}%" if c.change_pct is not None else "—"
                reason = c.analysis_summary or ""
                no_disp = self._signal_display(c.new_no_position_signal, reason)
                has_disp = self._signal_display(c.new_has_position_signal, reason)
                lines.append(
                    f"| {c.name} | {c.code} | {price} | {pct} "
                    f"| {no_disp} | {has_disp} |"
                )
        else:
            lines = [
                f"## 📡 盘中信号变化 — {now}",
                "",
                f"> {len(changes)} 只标的信号发生变化",
                "",
                "| 标的 | 代码 | 现价 | 涨跌 | 盘中空仓 | 盘中持仓 |",
                "|------|------|------|------|----------|----------|",
            ]
            for c in changes:
                price = f"{c.current_price:.2f}" if c.current_price else "—"
                pct = f"{c.change_pct:+.1f}%" if c.change_pct is not None else "—"
                reason = c.analysis_summary or ""
                old_no_disp = self._signal_display(c.old_no_position_signal or "", reason)
                new_no_disp = self._signal_display(c.new_no_position_signal, reason)
                old_has_disp = self._signal_display(c.old_has_position_signal or "", reason)
                new_has_disp = self._signal_display(c.new_has_position_signal, reason)
                no_pos_change = self._arrow(old_no_disp, new_no_disp)
                has_pos_change = self._arrow(old_has_disp, new_has_disp)
                lines.append(
                    f"| {c.name} | {c.code} | {price} | {pct} "
                    f"| {no_pos_change} | {has_pos_change} |"
                )

        # Append per-stock detail with intraday reasoning
        detail_lines = []
        for c in changes:
            price = f"现价 {c.current_price:.2f}" if c.current_price else "现价 —"
            pct = f" ({c.change_pct:+.1f}%)" if c.change_pct is not None else ""
            label = c.report_operation_advice

            # Build price levels string
            levels = []
            if c.ideal_buy:
                levels.append(f"入场{c.ideal_buy:.2f}")
            if c.stop_loss:
                levels.append(f"止损{c.stop_loss:.2f}")
            if c.take_profit:
                levels.append(f"目标{c.take_profit:.2f}")
            levels_str = " | ".join(levels) if levels else ""

            # Intraday signal labels
            reason = c.analysis_summary or ""
            no_disp = self._signal_display(c.new_no_position_signal, reason)
            has_disp = self._signal_display(c.new_has_position_signal, reason)

            detail_lines.append(
                f"- **{c.name}** ({c.code}) — {price}{pct} | "
                f"空仓:**{no_disp}**·持仓:**{has_disp}**"
            )
            if levels_str:
                detail_lines.append(f"  报告价位: {levels_str}")
            if reason:
                detail_lines.append(f"  {reason}")

        if detail_lines:
            lines.append("")
            lines.append("---")
            lines.append("")
            for dl in detail_lines:
                lines.append(dl)
        lines.append("")

        return "\n".join(lines)

    # Intraday signal display labels — deliberately different from report's 买入/持有/卖出
    _SIGNAL_LABEL = {"BUY": "可买", "HOLD": "等待", "SELL": "离场"}

    @staticmethod
    def _signal_display(signal: str, reason: str) -> str:
        """Map BUY/HOLD/SELL to intraday-specific Chinese label."""
        if signal == "SELL":
            if "止盈" in reason:
                return "止盈"
            if "止损" in reason:
                return "止损"
        return MonitorService._SIGNAL_LABEL.get(signal, signal)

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

    # A-share market hours (CN timezone)
    _CN_MORNING_OPEN = (9, 30)   # 9:30
    _CN_MORNING_CLOSE = (11, 30) # 11:30
    _CN_AFTERNOON_OPEN = (13, 0) # 13:00
    _CN_AFTERNOON_CLOSE = (15, 0) # 15:00
    _PRE_OPEN_MINUTES = 30       # start monitoring this many minutes before open
    _PRE_CLOSE_MINUTES = 30      # switch to fast interval this many minutes before close

    def _current_interval(self) -> int:
        """Determine the monitoring interval (minutes) based on current time.

        Returns 10 minutes during pre-open and pre-close windows,
        otherwise returns the default 30 minutes.
        """
        now = datetime.now()
        h, m = now.hour, now.minute
        t = h * 60 + m  # minutes since midnight

        morning_open = self._CN_MORNING_OPEN[0] * 60 + self._CN_MORNING_OPEN[1]
        morning_close = self._CN_MORNING_CLOSE[0] * 60 + self._CN_MORNING_CLOSE[1]
        afternoon_open = self._CN_AFTERNOON_OPEN[0] * 60 + self._CN_AFTERNOON_OPEN[1]
        afternoon_close = self._CN_AFTERNOON_CLOSE[0] * 60 + self._CN_AFTERNOON_CLOSE[1]

        # Pre-open: 30 min before morning session
        pre_open_start = morning_open - self._PRE_OPEN_MINUTES
        if pre_open_start <= t < morning_open:
            return 10

        # Pre-close: 30 min before afternoon close
        pre_close_start = afternoon_close - self._PRE_CLOSE_MINUTES
        if pre_close_start <= t < afternoon_close:
            return 10

        return 30

    def run_loop(self, interval_minutes: int = 30):
        """Run daemon monitoring loop — runs forever, only computes in session.

        Automatically switches to 10-minute intervals during:
        - Pre-open window (30 min before 9:30)
        - Pre-close window (last 30 min before 15:00)
        Otherwise uses the configured interval (default 30 min).

        When all monitored markets are closed (non-trading day, or all
        sessions ended for the day), the loop sleeps (30 min) and retries
        without computing — it never exits automatically.
        """
        logger.info(
            "Monitor: starting daemon loop — %d codes, interval=%d min",
            len(self.stock_codes), interval_minutes,
        )

        while True:
            open_markets = get_open_markets_today()
            if not open_markets:
                logger.debug("Monitor: no markets open today, sleeping %d min", interval_minutes)
                self._sleep_to_next_check(max(interval_minutes, 30))
                continue

            all_ended = all(
                is_market_session_ended(get_market_for_stock(code) or "cn")
                for code in self.stock_codes
            )
            if all_ended:
                logger.debug(
                    "Monitor: all monitored markets closed for today, "
                    "sleeping %d min",
                    interval_minutes,
                )
                self._sleep_to_next_check(max(interval_minutes, 30))
                continue

            # Daily refresh: before the first cycle of each trading day,
            # ensure every monitored stock has a baseline report created
            # today.  If yesterday's report is still the latest, re-run
            # analysis so the monitor pushes fresh structured levels.
            self._ensure_fresh_baselines()

            changes, is_full = self.run_once()

            if is_full or changes:
                self._push_signals(changes, is_full)

            # Dynamic interval: fast (10min) near open/close, normal otherwise
            effective_interval = self._current_interval()
            self._sleep_to_next_check(effective_interval)

    def _sleep_to_next_check(self, interval_minutes: int):
        """Sleep until the next interval boundary minute mark."""
        now = datetime.now()
        current_minute = now.minute
        remainder = current_minute % interval_minutes
        if remainder == 0:
            wait = interval_minutes * 60
        else:
            wait = (interval_minutes - remainder) * 60
        wait -= now.second
        if wait < 0:
            wait = 60
        logger.debug("Monitor: sleeping %d seconds until next check (interval=%d min)", wait, interval_minutes)
        time.sleep(wait)
