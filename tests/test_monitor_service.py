# -*- coding: utf-8 -*-
"""Unit tests for src/monitor/monitor_service.py — TDD Phase 3."""

import os
import sys
import unittest
from unittest import mock
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import json

from src.monitor.monitor_service import MonitorService
from src.monitor.signal_extractor import MonitorSignal, SignalExtractor
from src.monitor.signal_tracker import SignalTracker, SignalChange
from src.analyzer import AnalysisResult


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_db_row(code, operation_advice="持有", **kwargs):
    """Create a mock DB row resembling AnalysisHistory."""
    row = mock.MagicMock()
    row.code = code
    row.name = kwargs.pop("name", f"Stock{code}")
    row.sentiment_score = kwargs.pop("sentiment_score", 60)
    row.trend_prediction = kwargs.pop("trend_prediction", "震荡")
    row.operation_advice = operation_advice
    row.ideal_buy = kwargs.pop("ideal_buy", None)
    row.secondary_buy = kwargs.pop("secondary_buy", None)
    row.stop_loss = kwargs.pop("stop_loss", None)
    row.take_profit = kwargs.pop("take_profit", None)
    # Store current_price and change_pct in raw_result JSON
    raw = {"current_price": kwargs.pop("current_price", None),
           "change_pct": kwargs.pop("change_pct", None)}
    row.raw_result = json.dumps(raw)
    return row


# Mock realtime quote that behaves like UnifiedRealtimeQuote enough for the monitor
class _FakeQuote:
    def __init__(self, price, name="", change_pct=0.0):
        self.price = price
        self.name = name
        self.change_pct = change_pct


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestMonitorServiceRunOnce(unittest.TestCase):
    """Test run_once() logic — the core of the monitoring cycle."""

    def setUp(self):
        self.codes = ["600519", "000001"]
        self.tracker = SignalTracker(db_path=":memory:")
        self.extractor = SignalExtractor()

        # Mock dependencies
        self.mock_db = mock.MagicMock()
        self.mock_fetcher = mock.MagicMock()
        self.mock_notifier = mock.MagicMock()
        self.mock_notifier.is_available.return_value = True

    def _make_service(self, **overrides):
        kwargs = dict(
            stock_codes=self.codes,
            config=mock.MagicMock(),
            signal_tracker=self.tracker,
            signal_extractor=self.extractor,
            db=self.mock_db,
            fetcher_manager=self.mock_fetcher,
            notifier=self.mock_notifier,
        )
        kwargs.update(overrides)
        return MonitorService(**kwargs)

    def _setup_baseline_reports(self, **reports):
        """reports: {code: AnalysisResult} — returned from mocked DB."""
        def _get_history(code=None, **kw):
            if code and code in reports:
                return [reports[code]]
            return []
        self.mock_db.get_analysis_history.side_effect = _get_history

    def _setup_realtime_quotes(self, **quotes):
        """quotes: {code: _FakeQuote} — returned from mocked fetcher."""
        def _get_quote(code, **kw):
            return quotes.get(code)
        self.mock_fetcher.get_realtime_quote.side_effect = _get_quote

    # ------------------------------------------------------------------
    # Full push (first run / 9am)
    # ------------------------------------------------------------------

    def test_first_run_full_push_all_codes(self):
        self._setup_baseline_reports(
            **{
                "600519": _make_db_row("600519", operation_advice="买入", decision_type="buy"),
                "000001": _make_db_row("000001", operation_advice="持有", decision_type="hold"),
            }
        )
        self._setup_realtime_quotes(
            **{
                "600519": _FakeQuote(1680.0, "茅台", 1.2),
                "000001": _FakeQuote(12.5, "平安银行", -0.3),
            }
        )
        svc = self._make_service()

        changes, is_full = svc.run_once()

        self.assertTrue(is_full)
        self.assertEqual(len(changes), 2)
        codes_in_changes = {c.code for c in changes}
        self.assertEqual(codes_in_changes, {"600519", "000001"})

    def test_first_run_signals_are_stored(self):
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="买入", decision_type="buy")}
        )
        self._setup_realtime_quotes(**{"600519": _FakeQuote(1680.0)})
        svc = self._make_service()

        svc.run_once()

        stored = self.tracker.get_last_signal("600519")
        self.assertIsNotNone(stored)
        self.assertEqual(stored["no_position_signal"], "BUY")

    # ------------------------------------------------------------------
    # Subsequent runs — diff only
    # ------------------------------------------------------------------

    def test_subsequent_run_no_changes_returns_empty(self):
        # Mark today's full push as done AND seed tracker state
        today = datetime.now().strftime("%Y-%m-%d")
        self.tracker.mark_full_push_sent(today)
        self.tracker.update_signal("600519", no_pos="HOLD", has_pos="HOLD")
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="持有", decision_type="hold")}
        )
        self._setup_realtime_quotes(**{"600519": _FakeQuote(1680.0)})
        svc = self._make_service()

        changes, is_full = svc.run_once()

        self.assertFalse(is_full)
        self.assertEqual(len(changes), 0)

    def test_subsequent_run_with_change_returns_diff(self):
        today = datetime.now().strftime("%Y-%m-%d")
        self.tracker.mark_full_push_sent(today)
        self.tracker.update_signal("600519", no_pos="HOLD", has_pos="HOLD")
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="买入", decision_type="buy")}
        )
        self._setup_realtime_quotes(**{"600519": _FakeQuote(1710.0, change_pct=3.0)})
        svc = self._make_service()

        changes, is_full = svc.run_once()

        self.assertFalse(is_full)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].code, "600519")
        self.assertEqual(changes[0].old_no_position_signal, "HOLD")
        self.assertEqual(changes[0].new_no_position_signal, "BUY")
        self.assertEqual(changes[0].current_price, 1710.0)

    # ------------------------------------------------------------------
    # Edge cases
    # ------------------------------------------------------------------

    def test_no_baseline_report_skips_code(self):
        self._setup_baseline_reports()  # empty — no reports
        self._setup_realtime_quotes(**{"600519": _FakeQuote(1680.0)})
        svc = self._make_service()

        changes, is_full = svc.run_once()

        self.assertTrue(is_full)
        self.assertEqual(len(changes), 0)

    def test_realtime_quote_unavailable_uses_report_price(self):
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="持有", current_price=1650.0)}
        )
        self._setup_realtime_quotes()  # nothing available
        svc = self._make_service()

        changes, is_full = svc.run_once()

        self.assertTrue(is_full)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0].current_price, 1650.0)

    def test_market_closed_returns_empty(self):
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="买入")}
        )
        svc = self._make_service()

        # Force market closed by all markets being closed
        with mock.patch("src.monitor.monitor_service.get_open_markets_today", return_value=set()):
            changes, is_full = svc.run_once()

        self.assertEqual(len(changes), 0)

    # ------------------------------------------------------------------
    # Feature 1: Daily full-push tracking
    # ------------------------------------------------------------------

    def test_full_push_recorded_after_run_once(self):
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="持有")}
        )
        self._setup_realtime_quotes(**{"600519": _FakeQuote(1680.0)})
        svc = self._make_service()

        today_str = datetime.now().strftime("%Y-%m-%d")
        self.assertFalse(self.tracker.is_full_push_sent_today(today_str))

        changes, is_full = svc.run_once()

        self.assertTrue(is_full)
        self.assertTrue(self.tracker.is_full_push_sent_today(today_str))

    def test_second_run_after_full_push_is_incremental(self):
        self._setup_baseline_reports(
            **{"600519": _make_db_row("600519", operation_advice="持有")}
        )
        self._setup_realtime_quotes(**{"600519": _FakeQuote(1680.0)})
        svc = self._make_service()

        changes1, is_full1 = svc.run_once()
        self.assertTrue(is_full1)

        changes2, is_full2 = svc.run_once()
        self.assertFalse(is_full2)

    def test_no_baseline_does_not_record_full_push(self):
        self._setup_baseline_reports()  # empty
        svc = self._make_service()

        today_str = datetime.now().strftime("%Y-%m-%d")
        changes, is_full = svc.run_once()

        self.assertTrue(is_full)  # "first" by date check
        self.assertFalse(self.tracker.is_full_push_sent_today(today_str))


class TestMonitorServiceNotification(unittest.TestCase):
    """Test notification formatting for monitor pushes."""

    def setUp(self):
        self.mock_notifier = mock.MagicMock()
        self.mock_notifier.is_available.return_value = True

    def _make_service(self):
        return MonitorService(
            stock_codes=["600519"],
            config=mock.MagicMock(),
            signal_tracker=SignalTracker(db_path=":memory:"),
            signal_extractor=SignalExtractor(),
            db=mock.MagicMock(),
            fetcher_manager=mock.MagicMock(),
            notifier=self.mock_notifier,
        )

    def test_full_push_calls_notifier(self):
        changes = [
            SignalChange(
                code="600519", name="茅台",
                old_no_position_signal=None, new_no_position_signal="BUY",
                old_has_position_signal=None, new_has_position_signal="HOLD",
                current_price=1680.0, change_pct=1.2,
            ),
        ]
        svc = self._make_service()
        svc._push_signals(changes, is_full=True)

        self.mock_notifier.send.assert_called_once()
        call_args = self.mock_notifier.send.call_args
        report = call_args[0][0]
        self.assertIn("开盘全量推送", report)
        self.assertIn("盘中空仓", report)
        self.assertIn("盘中持仓", report)

    def test_diff_push_calls_notifier(self):
        changes = [
            SignalChange(
                code="600519", name="茅台",
                old_no_position_signal="HOLD", new_no_position_signal="BUY",
                old_has_position_signal="HOLD", new_has_position_signal="HOLD",
                current_price=1710.0, change_pct=3.0,
            ),
        ]
        svc = self._make_service()
        svc._push_signals(changes, is_full=False)

        self.mock_notifier.send.assert_called_once()
        call_args = self.mock_notifier.send.call_args
        report = call_args[0][0]
        self.assertIn("信号变化", report)
        self.assertIn("→ 可买", report)

    def test_no_push_when_no_changes(self):
        svc = self._make_service()
        svc._push_signals([], is_full=False)
        self.mock_notifier.send.assert_not_called()

    def test_no_push_when_notifier_unavailable(self):
        self.mock_notifier.is_available.return_value = False
        changes = [
            SignalChange(code="600519", name="茅台",
                         old_no_position_signal=None, new_no_position_signal="BUY",
                         old_has_position_signal=None, new_has_position_signal="HOLD"),
        ]
        svc = self._make_service()
        svc._push_signals(changes, is_full=True)
        self.mock_notifier.send.assert_not_called()

    def test_full_push_shows_sniper_points(self):
        changes = [
            SignalChange(
                code="600519", name="茅台",
                old_no_position_signal=None, new_no_position_signal="BUY",
                old_has_position_signal=None, new_has_position_signal="HOLD",
                current_price=1680.0, change_pct=1.2,
                ideal_buy=1650.0, stop_loss=1620.0, take_profit=1750.0,
                report_operation_advice="买入",
            ),
        ]
        svc = self._make_service()
        svc._push_signals(changes, is_full=True)

        self.mock_notifier.send.assert_called_once()
        report = self.mock_notifier.send.call_args[0][0]
        self.assertIn("入场", report)
        self.assertIn("1650.00", report)
        self.assertIn("止损", report)
        self.assertIn("1620.00", report)
        self.assertIn("目标", report)
        self.assertIn("1750.00", report)

    def test_no_sniper_points_shows_price_reason(self):
        changes = [
            SignalChange(
                code="600519", name="茅台",
                old_no_position_signal=None, new_no_position_signal="BUY",
                old_has_position_signal=None, new_has_position_signal="HOLD",
                current_price=1680.0, change_pct=1.2,
                ideal_buy=1650.0, stop_loss=1620.0, take_profit=None,
                report_operation_advice="买入",
                analysis_summary="现价1680.000＞入场1650.000，已错过理想点位；持有观察",
            ),
        ]
        svc = self._make_service()
        svc._push_signals(changes, is_full=True)

        self.mock_notifier.send.assert_called_once()
        report = self.mock_notifier.send.call_args[0][0]
        self.assertIn("已错过理想点位", report)
        self.assertIn("入场1650.00", report)


if __name__ == "__main__":
    unittest.main()
