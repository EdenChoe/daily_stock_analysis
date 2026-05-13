# -*- coding: utf-8 -*-
"""
Tests for INDEX_PROXY_MAP — isolated proxy mechanism for ETF volume enrichment.

This proxy step is independent of the three-level fallback chain.
It activates only when:
1. All three fallback levels (Tushare → AkShare → YFinance) failed
2. The original index_code has a mapping in INDEX_PROXY_MAP

Key isolation principle: ETFs that succeed at any fallback level are never
affected by the proxy step.
"""

import logging
import pytest
import pandas as pd
from datetime import date, timedelta
from unittest.mock import MagicMock, patch, PropertyMock

from data_provider.base import DataFetcherManager, INDEX_PROXY_MAP, _is_etf_code


# ── Helper: build a minimal ETF daily DataFrame ──

def _make_etf_df(days=10, code="159262"):
    """Build a minimal ETF OHLCV DataFrame for testing."""
    rows = []
    base = date(2026, 5, 1)
    for i in range(days):
        d = base + timedelta(days=i)
        rows.append({
            'date': d,
            'open': 0.90,
            'high': 0.95,
            'low': 0.88,
            'close': 0.92,
            'volume': 5_000_000,       # ETF own volume (small)
            'amount': 4_600_000,
            'pct_chg': 0.5,
            'code': code,
        })
    return pd.DataFrame(rows)


def _make_index_df(days=10, index_code="HSTECH.HI"):
    """Build a minimal index daily DataFrame (proxy data)."""
    rows = []
    base = date(2026, 5, 1)
    for i in range(days):
        d = base + timedelta(days=i)
        rows.append({
            'date': pd.Timestamp(d),
            'open': 5000,
            'high': 5100,
            'low': 4900,
            'close': 5050,
            'volume': 1_800_000_000,    # Index volume (large)
            'amount': 9_000_000_000,
            'code': index_code,
        })
    return pd.DataFrame(rows)


# ── Test INDEX_PROXY_MAP constant ──

class TestIndexProxyMap:

    def test_hssciti_mapped_to_hstech(self):
        """HSSCITI.HI must map to HSTECH.HI."""
        assert "HSSCITI.HI" in INDEX_PROXY_MAP
        proxy_code, proxy_name = INDEX_PROXY_MAP["HSSCITI.HI"]
        assert proxy_code == "HSTECH.HI"
        assert "代理" in proxy_name or "恒生科技" in proxy_name

    def test_proxy_map_is_small_and_explicit(self):
        """Proxy map should be small — only indices with no data source."""
        # Currently only HSSCITI.HI
        assert len(INDEX_PROXY_MAP) >= 1

    def test_common_indices_not_in_proxy_map(self):
        """Common indices with working data sources should NOT be in proxy map."""
        # These indices work via Tushare or AkShare, no proxy needed
        assert "000016.SH" not in INDEX_PROXY_MAP      # 上证50
        assert "000300.SH" not in INDEX_PROXY_MAP      # 沪深300
        assert "HSTECH.HI" not in INDEX_PROXY_MAP      # 恒生科技 (works via AkShare)
        assert "HSCI.HI" not in INDEX_PROXY_MAP        # 恒生指数 (works via AkShare)


# ── Test _try_index_proxy method ──

class TestTryIndexProxy:

    def _make_manager(self):
        """Create DataFetcherManager with mocked fetchers."""
        manager = DataFetcherManager.__new__(DataFetcherManager)
        manager._fetchers = []
        return manager

    def test_no_proxy_mapping_returns_none(self):
        """Indices without proxy mapping → return None immediately."""
        manager = self._make_manager()
        result = manager._try_index_proxy(
            "000016.SH", "2026-05-01", "2026-05-10",
            "上证50ETF", "510050",
        )
        assert result is None

    def test_proxy_akshare_success(self):
        """HSSCITI → HSTECH via AkShare proxy succeeds."""
        manager = self._make_manager()

        # Mock Tushare (returns empty for HSTECH — as in real data)
        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.get_index_daily_data.return_value = pd.DataFrame()  # empty
        # Has resolve_etf_index to be identified as TushareFetcher
        mock_tushare.resolve_etf_index = MagicMock(return_value=("HSTECH.HI", "恒生科技", "指数基金"))

        # Mock AkShare (returns data for HSTECH)
        mock_akshare = MagicMock()
        mock_akshare.is_available.return_value = True
        mock_akshare.get_index_daily_data.return_value = _make_index_df(index_code="HSTECH.HI")
        mock_akshare.name = "AkshareFetcher"

        # Mock YFinance (not used)
        mock_yfinance = MagicMock()
        mock_yfinance.is_available.return_value = True
        mock_yfinance.name = "YfinanceFetcher"

        manager._fetchers = [mock_tushare, mock_akshare, mock_yfinance]

        result = manager._try_index_proxy(
            "HSSCITI.HI", "2026-05-01", "2026-05-10",
            "港股通科技ETF", "159262",
        )

        assert result is not None
        proxy_df, proxy_name = result
        assert len(proxy_df) == 10
        assert "代理" in proxy_name or "恒生科技" in proxy_name

    def test_proxy_all_sources_fail_returns_none(self):
        """HSSCITI → HSTECH, but all 3 sources return empty → return None."""
        manager = self._make_manager()

        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.get_index_daily_data.return_value = pd.DataFrame()
        mock_tushare.resolve_etf_index = MagicMock()

        mock_akshare = MagicMock()
        mock_akshare.is_available.return_value = True
        mock_akshare.get_index_daily_data.return_value = None
        mock_akshare.name = "AkshareFetcher"

        mock_yfinance = MagicMock()
        mock_yfinance.is_available.return_value = False
        mock_yfinance.name = "YfinanceFetcher"

        manager._fetchers = [mock_tushare, mock_akshare, mock_yfinance]

        result = manager._try_index_proxy(
            "HSSCITI.HI", "2026-05-01", "2026-05-10",
            "港股通科技ETF", "159262",
        )

        assert result is None

    def test_proxy_tushare_direct_success(self):
        """Proxy succeeds via Tushare directly (e.g. if Tushare adds HSTECH data)."""
        manager = self._make_manager()

        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.get_index_daily_data.return_value = _make_index_df(index_code="HSTECH.HI")
        mock_tushare.resolve_etf_index = MagicMock()

        manager._fetchers = [mock_tushare]

        result = manager._try_index_proxy(
            "HSSCITI.HI", "2026-05-01", "2026-05-10",
            "港股通科技ETF", "159262",
        )

        assert result is not None
        proxy_df, proxy_name = result
        assert len(proxy_df) == 10


# ── Test enrich_etf_volume_with_index integration ──

class TestEnrichEtfVolumeProxyIntegration:

    def _make_manager(self, tushare_resolve=None, tushare_index_df=None,
                      akshare_index_df=None, yfinance_index_df=None,
                      proxy_tushare_df=None, proxy_akshare_df=None):
        """Create DataFetcherManager with controlled mock behaviors."""
        manager = DataFetcherManager.__new__(DataFetcherManager)
        manager._fetchers = []

        # TushareFetcher mock
        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        if tushare_resolve:
            mock_tushare.resolve_etf_index.return_value = tushare_resolve
        mock_tushare.get_index_daily_data.return_value = tushare_index_df

        # AkshareFetcher mock
        mock_akshare = MagicMock()
        mock_akshare.is_available.return_value = True
        mock_akshare.get_index_daily_data.return_value = akshare_index_df
        mock_akshare.name = "AkshareFetcher"

        # YfinanceFetcher mock
        mock_yfinance = MagicMock()
        mock_yfinance.is_available.return_value = False  # skip by default
        mock_yfinance.name = "YfinanceFetcher"

        # For proxy: Tushare may return different data for proxy_code
        # We need to make get_index_daily_data return different data
        # based on the index_code parameter
        def tushare_index_side_effect(index_code, start_date, end_date):
            if index_code == "HSSCITI.HI":
                return tushare_index_df if tushare_index_df is not None else pd.DataFrame()
            if index_code == "HSTECH.HI":
                return proxy_tushare_df if proxy_tushare_df is not None else pd.DataFrame()
            return pd.DataFrame()

        mock_tushare.get_index_daily_data.side_effect = tushare_index_side_effect

        def akshare_index_side_effect(index_code, start_date, end_date, stock_name="", code=""):
            if index_code == "HSSCITI.HI":
                return akshare_index_df
            if index_code == "HSTECH.HI":
                return proxy_akshare_df
            return None

        mock_akshare.get_index_daily_data.side_effect = akshare_index_side_effect

        manager._fetchers = [mock_tushare, mock_akshare, mock_yfinance]
        return manager

    def test_proxy_activates_for_hssciti(self):
        """159262 (HSSCITI.HI) — all 3 fallbacks fail, proxy HSTECH succeeds."""
        manager = self._make_manager(
            tushare_resolve=("HSSCITI.HI", "恒生港股通科技主题指数", "纯境内"),
            tushare_index_df=None,     # Tushare returns empty for HSSCITI
            akshare_index_df=None,     # AkShare returns None for HSSCITI
            proxy_akshare_df=_make_index_df(index_code="HSTECH.HI"),
        )

        df = _make_etf_df(code="159262")
        result = manager.enrich_etf_volume_with_index(df, "159262", "港股通科技ETF")

        # Should NOT be volume_unreliable
        assert not result.attrs.get('volume_unreliable', False)
        # Should have volume_proxy marker
        assert result.attrs.get('volume_proxy', False) is True
        assert "恒生科技" in result.attrs.get('volume_proxy_source', '')
        assert result.attrs.get('volume_proxy_original_index') == 'HSSCITI.HI'
        # Volume should be replaced with proxy (index) data
        # Original ETF volume was ~5M, proxy volume is ~1.8B
        assert result['volume'].mean() > 100_000_000

    def test_normal_etf_not_affected_by_proxy(self):
        """510050 (上证50ETF → 000016.SH) — Tushare succeeds, proxy never triggered."""
        manager = DataFetcherManager.__new__(DataFetcherManager)
        manager._fetchers = []

        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.resolve_etf_index.return_value = ("000016.SH", "上证50", "指数基金")
        # Tushare returns data for 000016.SH directly
        mock_tushare.get_index_daily_data.return_value = _make_index_df(index_code="000016.SH")

        manager._fetchers = [mock_tushare]

        df = _make_etf_df(code="510050")
        result = manager.enrich_etf_volume_with_index(df, "510050", "上证50ETF")

        # No proxy markers
        assert 'volume_proxy' not in result.attrs
        assert 'volume_proxy_source' not in result.attrs
        # No volume_unreliable
        assert not result.attrs.get('volume_unreliable', False)
        # Volume replaced via normal path
        assert result['volume'].mean() > 100_000_000

    def test_hstech_etf_not_affected_by_proxy(self):
        """HSTECH ETF — AkShare succeeds for HSTECH.HI, proxy never triggered."""
        manager = DataFetcherManager.__new__(DataFetcherManager)
        manager._fetchers = []

        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.resolve_etf_index.return_value = ("HSTECH.HI", "恒生科技", "指数基金")
        # Tushare returns empty for HSTECH.HI (as in real data)
        mock_tushare.get_index_daily_data.return_value = pd.DataFrame()

        mock_akshare = MagicMock()
        mock_akshare.is_available.return_value = True
        # AkShare returns data for HSTECH.HI directly
        mock_akshare.get_index_daily_data.return_value = _make_index_df(index_code="HSTECH.HI")
        mock_akshare.name = "AkshareFetcher"

        manager._fetchers = [mock_tushare, mock_akshare]

        df = _make_etf_df(code="513180")
        result = manager.enrich_etf_volume_with_index(df, "513180", "恒生科技ETF")

        # No proxy markers — AkShare fallback worked directly
        assert 'volume_proxy' not in result.attrs
        assert not result.attrs.get('volume_unreliable', False)

    def test_proxy_also_fails_still_marks_unreliable(self):
        """HSSCITI → all fallbacks fail + proxy HSTECH also fails → volume_unreliable."""
        manager = self._make_manager(
            tushare_resolve=("HSSCITI.HI", "恒生港股通科技主题指数", "纯境内"),
            tushare_index_df=None,
            akshare_index_df=None,
            proxy_akshare_df=None,   # proxy also fails
        )

        df = _make_etf_df(code="159262")
        result = manager.enrich_etf_volume_with_index(df, "159262", "港股通科技ETF")

        # Should be volume_unreliable
        assert result.attrs.get('volume_unreliable', False) is True
        assert 'HSSCITI' in result.attrs.get('volume_unreliable_reason', '')

    def test_non_etf_skipped(self):
        """Non-ETF stock codes are not processed at all."""
        manager = self._make_manager(
            tushare_resolve=None,
        )

        df = _make_etf_df(code="600519")  # 贵州茅台, not ETF
        result = manager.enrich_etf_volume_with_index(df, "600519", "贵州茅台")

        # Original volume unchanged
        assert result['volume'].mean() == 5_000_000
        assert 'volume_proxy' not in result.attrs
        assert not result.attrs.get('volume_unreliable', False)


# ── Regression: existing ETF volume enrichment unchanged ──

class TestRegressionExistingEtfVolume:

    def test_akshare_fallback_still_works(self):
        """AkShare fallback for 980092.SZ still works — no proxy involved."""
        manager = DataFetcherManager.__new__(DataFetcherManager)
        manager._fetchers = []

        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.resolve_etf_index.return_value = ("980092.SZ", "国证自由现金流", "指数基金")
        mock_tushare.get_index_daily_data.return_value = pd.DataFrame()  # Tushare empty

        mock_akshare = MagicMock()
        mock_akshare.is_available.return_value = True
        mock_akshare.get_index_daily_data.return_value = _make_index_df(index_code="980092.SZ")
        mock_akshare.name = "AkshareFetcher"

        manager._fetchers = [mock_tushare, mock_akshare]

        df = _make_etf_df(code="159825")  # 自由现金流ETF
        result = manager.enrich_etf_volume_with_index(df, "159825", "自由现金流ETF")

        # Normal AkShare fallback succeeded, no proxy
        assert 'volume_proxy' not in result.attrs
        assert not result.attrs.get('volume_unreliable', False)
        assert result['volume'].mean() > 100_000_000

    def test_tushare_direct_still_works(self):
        """Tushare direct for 000016.SH still works — no proxy involved."""
        manager = DataFetcherManager.__new__(DataFetcherManager)
        manager._fetchers = []

        mock_tushare = MagicMock()
        mock_tushare.is_available.return_value = True
        mock_tushare.resolve_etf_index.return_value = ("000016.SH", "上证50", "指数基金")
        mock_tushare.get_index_daily_data.return_value = _make_index_df(index_code="000016.SH")

        manager._fetchers = [mock_tushare]

        df = _make_etf_df(code="510050")
        result = manager.enrich_etf_volume_with_index(df, "510050", "上证50ETF")

        # Tushare direct succeeded, no proxy
        assert 'volume_proxy' not in result.attrs
        assert not result.attrs.get('volume_unreliable', False)
        assert result['volume'].mean() > 100_000_000