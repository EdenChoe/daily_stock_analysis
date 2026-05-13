"""Tests for pre-monitor analysis check functions.

Covers _check_missing_analysis_reports() and _run_pre_monitor_analysis()
which run before the monitor loop to ensure all monitored stocks have
baseline analysis reports in the DB.
"""
import pytest
from datetime import date
from unittest.mock import patch, MagicMock, call

# Import the functions under test (will exist after implementation)
# We use patch-based imports so tests can be written before implementation


class TestCheckMissingAnalysisReports:
    """Tests for _check_missing_analysis_reports()."""

    def _import_func(self):
        from main import _check_missing_analysis_reports
        return _check_missing_analysis_reports

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_all_stocks_have_reports(self, mock_market_for, mock_eff_date, mock_open):
        """All monitored stocks have recent reports → missing_codes=[]"""
        func = self._import_func()
        mock_open.return_value = {"cn"}
        mock_market_for.side_effect = lambda c: "cn"
        mock_eff_date.return_value = date(2026, 5, 12)

        mock_db = MagicMock()
        # Each stock has 1 record
        mock_db.get_analysis_history_paginated.return_value = (MagicMock(), 1)

        result = func(["600519", "000858"], mock_db)
        assert result == []

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_some_stocks_missing(self, mock_market_for, mock_eff_date, mock_open):
        """Some stocks lack reports → only missing ones returned"""
        func = self._import_func()
        mock_open.return_value = {"cn"}
        mock_market_for.side_effect = lambda c: "cn"
        mock_eff_date.return_value = date(2026, 5, 12)

        mock_db = MagicMock()
        # 600519 has report, 000858 does not
        mock_db.get_analysis_history_paginated.side_effect = [
            (MagicMock(), 1),   # 600519
            (MagicMock(), 0),   # 000858
        ]

        result = func(["600519", "000858"], mock_db)
        assert result == ["000858"]

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_all_stocks_missing(self, mock_market_for, mock_eff_date, mock_open):
        """All stocks lack reports → all returned"""
        func = self._import_func()
        mock_open.return_value = {"cn"}
        mock_market_for.side_effect = lambda c: "cn"
        mock_eff_date.return_value = date(2026, 5, 12)

        mock_db = MagicMock()
        mock_db.get_analysis_history_paginated.return_value = (MagicMock(), 0)

        result = func(["600519", "000858"], mock_db)
        assert result == ["600519", "000858"]

    @patch("src.core.trading_calendar.get_open_markets_today")
    def test_no_markets_open_today(self, mock_open):
        """No markets open today → return [] immediately (skip check)"""
        func = self._import_func()
        mock_open.return_value = set()

        mock_db = MagicMock()
        result = func(["600519", "000858"], mock_db)
        assert result == []
        # Should not query DB at all
        mock_db.get_analysis_history_paginated.assert_not_called()

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_db_error_treated_as_missing(self, mock_market_for, mock_eff_date, mock_open):
        """DB query raises exception → treated as missing (fail-open)"""
        func = self._import_func()
        mock_open.return_value = {"cn"}
        mock_market_for.side_effect = lambda c: "cn"
        mock_eff_date.return_value = date(2026, 5, 12)

        mock_db = MagicMock()
        mock_db.get_analysis_history_paginated.side_effect = RuntimeError("DB locked")

        result = func(["600519"], mock_db)
        assert result == ["600519"]

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_unknown_market_fail_open(self, mock_market_for, mock_eff_date, mock_open):
        """Stock with unknown market (None) is still checked (fail-open)"""
        func = self._import_func()
        mock_open.return_value = {"cn"}
        mock_market_for.side_effect = lambda c: None  # Unknown market
        mock_eff_date.return_value = date(2026, 5, 12)

        mock_db = MagicMock()
        mock_db.get_analysis_history_paginated.return_value = (MagicMock(), 0)

        result = func(["SOMECODE"], mock_db)
        # Unknown market should still be checked (fail-open)
        assert result == ["SOMECODE"]

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_closed_market_stock_skipped(self, mock_market_for, mock_eff_date, mock_open):
        """Stock whose market is closed today is skipped from the check"""
        func = self._import_func()
        mock_open.return_value = {"cn"}  # Only CN open
        mock_market_for.side_effect = lambda c: {"600519": "cn", "AAPL": "us"}.get(c, None)
        mock_eff_date.return_value = date(2026, 5, 12)

        mock_db = MagicMock()
        # 600519 (CN open) has report
        mock_db.get_analysis_history_paginated.return_value = (MagicMock(), 1)

        result = func(["600519", "AAPL"], mock_db)
        # AAPL (US, closed today) should not be checked, only 600519 checked
        assert result == []
        # DB should only be queried for 600519 (CN, open today)
        assert mock_db.get_analysis_history_paginated.call_count == 1

    @patch("src.core.trading_calendar.get_open_markets_today")
    @patch("src.core.trading_calendar.get_effective_trading_date")
    @patch("src.core.trading_calendar.get_market_for_stock")
    def test_no_monitored_markets_open(self, mock_market_for, mock_eff_date, mock_open):
        """All monitored stocks' markets closed, but other markets open → skip"""
        func = self._import_func()
        mock_open.return_value = {"hk"}  # HK open, but no HK stocks monitored
        mock_market_for.side_effect = {"600519": "cn", "AAPL": "us"}

        mock_db = MagicMock()
        result = func(["600519", "AAPL"], mock_db)
        # No monitored stock has an open market → skip check
        assert result == []
        mock_db.get_analysis_history_paginated.assert_not_called()


class TestRunPreMonitorAnalysis:
    """Tests for _run_pre_monitor_analysis()."""

    def _import_func(self):
        from main import _run_pre_monitor_analysis
        return _run_pre_monitor_analysis

    def test_pre_analysis_empty_codes(self):
        """Empty missing_codes → return immediately, no Pipeline created"""
        func = self._import_func()
        with patch("src.core.pipeline.StockAnalysisPipeline") as mock_pipeline_cls:
            func([], MagicMock())
            mock_pipeline_cls.assert_not_called()

    @patch("src.core.pipeline.StockAnalysisPipeline")
    def test_pre_analysis_success(self, mock_pipeline_cls):
        """Successful analysis → log success count"""
        func = self._import_func()

        mock_pipeline = MagicMock()
        mock_result = MagicMock()
        mock_result.code = "600519"
        mock_pipeline.run.return_value = [mock_result]
        mock_pipeline.failed_items = []
        mock_pipeline_cls.return_value = mock_pipeline

        mock_config = MagicMock()
        func(["600519"], mock_config)

        mock_pipeline_cls.assert_called_once()
        mock_pipeline.run.assert_called_once_with(
            stock_codes=["600519"],
            send_notification=False,
        )

    @patch("src.core.pipeline.StockAnalysisPipeline")
    def test_pre_analysis_failure_does_not_raise(self, mock_pipeline_cls):
        """Pipeline raises exception → log error, do NOT raise"""
        func = self._import_func()

        mock_pipeline = MagicMock()
        mock_pipeline.run.side_effect = RuntimeError("API timeout")
        mock_pipeline_cls.return_value = mock_pipeline

        mock_config = MagicMock()
        # Should NOT raise
        func(["600519"], mock_config)

    @patch("src.core.pipeline.StockAnalysisPipeline")
    def test_pre_analysis_send_notification_false(self, mock_pipeline_cls):
        """Verify send_notification=False is passed to pipeline.run()"""
        func = self._import_func()

        mock_pipeline = MagicMock()
        mock_pipeline.run.return_value = []
        mock_pipeline.failed_items = []
        mock_pipeline_cls.return_value = mock_pipeline

        mock_config = MagicMock()
        func(["600519"], mock_config)

        _, kwargs = mock_pipeline.run.call_args
        assert kwargs["send_notification"] is False

    @patch("src.core.pipeline.StockAnalysisPipeline")
    def test_pre_analysis_partial_failure(self, mock_pipeline_cls):
        """Some items fail → log warnings for each, still complete"""
        func = self._import_func()

        mock_pipeline = MagicMock()
        mock_success = MagicMock()
        mock_success.code = "600519"
        mock_pipeline.run.return_value = [mock_success]

        mock_fail = MagicMock()
        mock_fail.code = "000858"
        mock_fail.name = "五粮液"
        mock_fail.error_message = "data fetch failed"
        mock_pipeline.failed_items = [mock_fail]

        mock_pipeline_cls.return_value = mock_pipeline

        mock_config = MagicMock()
        func(["600519", "000858"], mock_config)

        # Pipeline was called
        mock_pipeline_cls.assert_called_once()