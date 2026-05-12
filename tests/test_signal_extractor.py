# -*- coding: utf-8 -*-
"""Unit tests for src/monitor/signal_extractor.py — TDD Phase 1."""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.monitor.signal_extractor import SignalExtractor, MonitorSignal
from src.analyzer import AnalysisResult


def _make_result(**overrides) -> AnalysisResult:
    defaults = {
        "code": "600519",
        "name": "贵州茅台",
        "sentiment_score": 70,
        "trend_prediction": "看多",
        "operation_advice": "持有",
        "decision_type": "hold",
        "confidence_level": "中",
    }
    defaults.update(overrides)
    return AnalysisResult(**defaults)


class TestSignalExtractorBasics(unittest.TestCase):
    """Test basic signal extraction from operation_advice text."""

    def setUp(self):
        self.extractor = SignalExtractor()

    def test_extract_buy_from_buy_advice(self):
        result = _make_result(operation_advice="买入", decision_type="buy")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "BUY")

    def test_extract_add_position_as_buy(self):
        result = _make_result(operation_advice="加仓", decision_type="buy")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "BUY")

    def test_extract_hold_from_hold_advice(self):
        result = _make_result(operation_advice="持有", decision_type="hold")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "HOLD")

    def test_extract_wait_as_hold(self):
        result = _make_result(operation_advice="观望", decision_type="hold")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "HOLD")

    def test_extract_sell_from_sell_advice(self):
        result = _make_result(operation_advice="卖出", decision_type="sell")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "SELL")

    def test_extract_reduce_as_sell(self):
        result = _make_result(operation_advice="减仓", decision_type="sell")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "SELL")

    def test_extract_from_empty_advice_defaults_to_hold(self):
        result = _make_result(operation_advice="")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "HOLD")

    def test_extract_from_none_advice_defaults_to_hold(self):
        result = _make_result(operation_advice=None)
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "HOLD")

    def test_extract_unknown_advice_defaults_to_hold(self):
        result = _make_result(operation_advice="乱七八糟")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "HOLD")


class TestSignalExtractorPositionAdvice(unittest.TestCase):
    """Test position-specific advice (empty vs holding)."""

    def setUp(self):
        self.extractor = SignalExtractor()

    def test_uses_position_advice_when_available(self):
        result = _make_result(
            operation_advice="持有",
            dashboard={
                "core_conclusion": {
                    "position_advice": {
                        "no_position": "买入",
                        "has_position": "减仓",
                    }
                }
            },
        )
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "BUY")
        self.assertEqual(signal.has_position_signal, "SELL")

    def test_falls_back_to_operation_advice_when_no_position_advice(self):
        result = _make_result(operation_advice="持有")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "HOLD")
        self.assertEqual(signal.has_position_signal, "HOLD")

    def test_no_position_available_but_has_position_uses_fallback(self):
        result = _make_result(
            operation_advice="持有",
            dashboard={
                "core_conclusion": {
                    "position_advice": {
                        "no_position": "买入",
                    }
                }
            },
        )
        signal = self.extractor.extract(result)
        self.assertEqual(signal.no_position_signal, "BUY")
        self.assertEqual(signal.has_position_signal, "HOLD")


class TestSignalExtractorMetadata(unittest.TestCase):
    """Test that metadata fields are carried through correctly."""

    def setUp(self):
        self.extractor = SignalExtractor()

    def test_code_and_name_preserved(self):
        result = _make_result(code="000001", name="平安银行")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.code, "000001")
        self.assertEqual(signal.name, "平安银行")

    def test_confidence_preserved(self):
        result = _make_result(confidence_level="高")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.confidence, "高")

    def test_default_confidence_when_empty(self):
        result = _make_result(confidence_level="")
        signal = self.extractor.extract(result)
        self.assertEqual(signal.confidence, "中")

    def test_current_price_preserved(self):
        result = _make_result(current_price=1680.50, change_pct=1.5)
        signal = self.extractor.extract(result)
        self.assertEqual(signal.current_price, 1680.50)
        self.assertEqual(signal.change_pct, 1.5)


class TestSignalExtractorSniperPoints(unittest.TestCase):
    """Test structured sniper points are carried through."""

    def setUp(self):
        self.extractor = SignalExtractor()

    def test_sniper_points_preserved_when_available(self):
        result = _make_result(ideal_buy=18.50, stop_loss=17.80, take_profit=20.00)
        signal = self.extractor.extract(result)
        self.assertEqual(signal.ideal_buy, 18.50)
        self.assertEqual(signal.stop_loss, 17.80)
        self.assertEqual(signal.take_profit, 20.00)
        self.assertIsNone(signal.secondary_buy)

    def test_sniper_points_none_when_missing(self):
        result = _make_result()
        signal = self.extractor.extract(result)
        self.assertIsNone(signal.ideal_buy)
        self.assertIsNone(signal.stop_loss)
        self.assertIsNone(signal.take_profit)


if __name__ == "__main__":
    unittest.main()
