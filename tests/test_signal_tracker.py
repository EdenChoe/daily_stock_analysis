# -*- coding: utf-8 -*-
"""Unit tests for src/monitor/signal_tracker.py — TDD Phase 2."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.monitor.signal_tracker import SignalTracker, SignalChange
from src.monitor.signal_extractor import MonitorSignal


def _make_signal(code, no_pos="HOLD", has_pos="HOLD", **kwargs):
    return MonitorSignal(
        code=code,
        name=kwargs.pop("name", f"Stock{code}"),
        no_position_signal=no_pos,
        has_position_signal=has_pos,
        confidence=kwargs.pop("confidence", "中"),
        current_price=kwargs.pop("current_price", None),
        change_pct=kwargs.pop("change_pct", None),
        **kwargs,
    )


class TestSignalTrackerRoundTrip(unittest.TestCase):
    """Test persist and load cycle."""

    def setUp(self):
        self.tracker = SignalTracker(db_path=":memory:")

    def tearDown(self):
        self.tracker.close()

    def test_save_and_load_single_signal(self):
        self.tracker.update_signal("600519", no_pos="BUY", has_pos="HOLD")
        record = self.tracker.get_last_signal("600519")
        self.assertIsNotNone(record)
        self.assertEqual(record["no_position_signal"], "BUY")
        self.assertEqual(record["has_position_signal"], "HOLD")

    def test_initial_load_returns_none_for_unknown_code(self):
        record = self.tracker.get_last_signal("999999")
        self.assertIsNone(record)

    def test_update_overwrites_previous_signal(self):
        self.tracker.update_signal("600519", no_pos="HOLD", has_pos="HOLD")
        self.tracker.update_signal("600519", no_pos="SELL", has_pos="SELL")
        record = self.tracker.get_last_signal("600519")
        self.assertEqual(record["no_position_signal"], "SELL")
        self.assertEqual(record["has_position_signal"], "SELL")

    def test_multiple_codes_independent(self):
        self.tracker.update_signal("000001", no_pos="BUY", has_pos="HOLD")
        self.tracker.update_signal("600519", no_pos="SELL", has_pos="SELL")
        r1 = self.tracker.get_last_signal("000001")
        r2 = self.tracker.get_last_signal("600519")
        self.assertEqual(r1["no_position_signal"], "BUY")
        self.assertEqual(r2["no_position_signal"], "SELL")


class TestSignalTrackerDiff(unittest.TestCase):
    """Test diff computation between current and last-pushed signals."""

    def setUp(self):
        self.tracker = SignalTracker(db_path=":memory:")

    def tearDown(self):
        self.tracker.close()

    def _seed(self, **codes):
        for code, signals in codes.items():
            self.tracker.update_signal(
                code,
                no_pos=signals.get("no_pos", "HOLD"),
                has_pos=signals.get("has_pos", "HOLD"),
            )

    def test_no_diff_when_signals_unchanged(self):
        self._seed(**{"600519": {"no_pos": "BUY", "has_pos": "HOLD"}})
        current = {"600519": _make_signal("600519", no_pos="BUY", has_pos="HOLD")}
        diffs = self.tracker.compute_diff(current)
        self.assertEqual(len(diffs), 0)

    def test_diff_when_no_position_signal_changes(self):
        self._seed(**{"600519": {"no_pos": "HOLD", "has_pos": "HOLD"}})
        current = {"600519": _make_signal("600519", no_pos="BUY", has_pos="HOLD")}
        diffs = self.tracker.compute_diff(current)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0].code, "600519")
        self.assertEqual(diffs[0].old_no_position_signal, "HOLD")
        self.assertEqual(diffs[0].new_no_position_signal, "BUY")

    def test_diff_when_has_position_signal_changes(self):
        self._seed(**{"600519": {"no_pos": "HOLD", "has_pos": "HOLD"}})
        current = {"600519": _make_signal("600519", no_pos="HOLD", has_pos="SELL")}
        diffs = self.tracker.compute_diff(current)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0].old_has_position_signal, "HOLD")
        self.assertEqual(diffs[0].new_has_position_signal, "SELL")

    def test_diff_when_both_signals_change(self):
        self._seed(**{"600519": {"no_pos": "HOLD", "has_pos": "HOLD"}})
        current = {"600519": _make_signal("600519", no_pos="BUY", has_pos="SELL")}
        diffs = self.tracker.compute_diff(current)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0].old_no_position_signal, "HOLD")
        self.assertEqual(diffs[0].new_no_position_signal, "BUY")
        self.assertEqual(diffs[0].old_has_position_signal, "HOLD")
        self.assertEqual(diffs[0].new_has_position_signal, "SELL")

    def test_diff_only_includes_changed_codes(self):
        self._seed(
            **{
                "000001": {"no_pos": "BUY", "has_pos": "HOLD"},
                "600519": {"no_pos": "HOLD", "has_pos": "HOLD"},
                "300750": {"no_pos": "SELL", "has_pos": "SELL"},
            }
        )
        current = {
            "000001": _make_signal("000001", no_pos="BUY", has_pos="HOLD"),   # unchanged
            "600519": _make_signal("600519", no_pos="SELL", has_pos="HOLD"),  # changed
            "300750": _make_signal("300750", no_pos="SELL", has_pos="SELL"),  # unchanged
        }
        diffs = self.tracker.compute_diff(current)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0].code, "600519")

    def test_new_code_not_in_tracker_is_a_change(self):
        self._seed(**{"000001": {"no_pos": "BUY", "has_pos": "HOLD"}})
        current = {
            "000001": _make_signal("000001", no_pos="BUY", has_pos="HOLD"),
            "600519": _make_signal("600519", no_pos="SELL", has_pos="HOLD"),
        }
        diffs = self.tracker.compute_diff(current)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0].code, "600519")
        self.assertIsNone(diffs[0].old_no_position_signal)  # new code

    def test_bulk_update_all(self):
        current = {
            "000001": _make_signal("000001", no_pos="BUY", has_pos="HOLD"),
            "600519": _make_signal("600519", no_pos="HOLD", has_pos="HOLD"),
        }
        self.tracker.update_all(current)
        r1 = self.tracker.get_last_signal("000001")
        r2 = self.tracker.get_last_signal("600519")
        self.assertEqual(r1["no_position_signal"], "BUY")
        self.assertEqual(r2["no_position_signal"], "HOLD")


class TestSignalTrackerDailyState(unittest.TestCase):
    """Test daily full-push state tracking."""

    def setUp(self):
        self.tracker = SignalTracker(db_path=":memory:")

    def tearDown(self):
        self.tracker.close()

    def test_full_push_not_sent_initially(self):
        self.assertFalse(self.tracker.is_full_push_sent_today("2026-05-12"))

    def test_mark_and_check_full_push(self):
        self.tracker.mark_full_push_sent("2026-05-12")
        self.assertTrue(self.tracker.is_full_push_sent_today("2026-05-12"))

    def test_different_dates_independent(self):
        self.tracker.mark_full_push_sent("2026-05-11")
        self.assertFalse(self.tracker.is_full_push_sent_today("2026-05-12"))
        self.assertTrue(self.tracker.is_full_push_sent_today("2026-05-11"))

    def test_mark_idempotent(self):
        self.tracker.mark_full_push_sent("2026-05-12")
        self.tracker.mark_full_push_sent("2026-05-12")  # no error
        self.assertTrue(self.tracker.is_full_push_sent_today("2026-05-12"))


if __name__ == "__main__":
    unittest.main()
