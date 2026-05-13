# -*- coding: utf-8 -*-
"""
Unit tests for AkShare news fallback in SearchService.

AkShare stock_news_em() is a dedicated fallback that activates only when
web search providers fail or return insufficient results. These tests
verify the _fetch_akshare_news() method and the Outcome C/A/B fallback
integration in search_stock_news().
"""

import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch, PropertyMock

# Mock newspaper before search_service import (optional dependency)
if "newspaper" not in sys.modules:
    mock_np = MagicMock()
    mock_np.Article = MagicMock()
    mock_np.Config = MagicMock()
    sys.modules["newspaper"] = mock_np

import pandas as pd
from src.search_service import SearchResponse, SearchResult, SearchService


def _result(title: str, published_date: str | None, source: str = "example.com",
            url: str = "", snippet: str = "snippet") -> SearchResult:
    return SearchResult(
        title=title,
        snippet=snippet,
        url=url or f"https://example.com/{title}",
        source=source,
        published_date=published_date,
    )


def _response(results, provider: str = "Mock", success: bool = True,
              error_message: str | None = None) -> SearchResponse:
    return SearchResponse(
        query="test",
        results=results,
        provider=provider,
        success=success,
        error_message=error_message,
    )


def _make_akshare_df(rows: list[dict]) -> pd.DataFrame:
    """Build a DataFrame mimicking ak.stock_news_em() output."""
    return pd.DataFrame(rows)


class TestFetchAkshareNews(unittest.TestCase):
    """Tests for the _fetch_akshare_news() method itself."""

    def _create_service(self, *, news_max_age_days: int = 3):
        return SearchService(
            bocha_keys=["dummy_key"],
            searxng_public_instances_enabled=False,
            news_max_age_days=news_max_age_days,
        )

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_akshare_returns_valid_news(self, mock_sleep, mock_get_config):
        """Mock stock_news_em returning DataFrame -> correct SearchResult conversion."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        today = datetime.now().date()
        rows = [{
            "关键词": "159262",
            "新闻标题": "港股通科技ETF涨超2%",
            "新闻内容": "场内ETF方面，恒生港股通科技主题指数强势上涨2.59%...",
            "发布时间": datetime(today.year, today.month, today.day, 10, 30),
            "文章来源": "界面新闻",
            "新闻链接": "https://finance.eastmoney.com/a/12345.html",
        }]
        mock_df = _make_akshare_df(rows)

        service = self._create_service()
        with patch.object(SearchService, "_filter_news_response", side_effect=lambda r, **kw: r):
            with patch("akshare.stock_news_em", return_value=mock_df):
                result = service._fetch_akshare_news("159262", "科技HK", max_results=5, search_days=3)

        self.assertIsNotNone(result)
        self.assertTrue(result.success)
        self.assertEqual(result.provider, "AkShare")
        self.assertEqual(len(result.results), 1)
        self.assertEqual(result.results[0].title, "港股通科技ETF涨超2%")
        self.assertEqual(result.results[0].source, "界面新闻")
        self.assertEqual(result.results[0].url, "https://finance.eastmoney.com/a/12345.html")
        mock_sleep.assert_called_once()

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_akshare_empty_df_returns_none(self, mock_sleep, mock_get_config):
        """Empty DataFrame -> returns None."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        service = self._create_service()
        with patch("akshare.stock_news_em", return_value=pd.DataFrame()):
            result = service._fetch_akshare_news("159262", "科技HK")

        self.assertIsNone(result)

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_akshare_exception_returns_none(self, mock_sleep, mock_get_config):
        """Exception from stock_news_em -> returns None, log warning."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        service = self._create_service()
        with patch("akshare.stock_news_em", side_effect=Exception("API timeout")):
            result = service._fetch_akshare_news("159262", "科技HK")

        self.assertIsNone(result)

    def test_akshare_import_error_returns_none(self):
        """akshare not installed -> returns None."""
        service = self._create_service()
        with patch.dict("sys.modules", {"akshare": None}):
            result = service._fetch_akshare_news("159262", "科技HK")

        self.assertIsNone(result)

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_akshare_old_news_filtered(self, mock_sleep, mock_get_config):
        """Dates outside freshness window -> filter returns None."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        old_date = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        rows = [{
            "关键词": "159262",
            "新闻标题": "旧新闻",
            "新闻内容": "旧内容",
            "发布时间": old_date,
            "文章来源": "新浪财经",
            "新闻链接": "https://example.com/old",
        }]
        mock_df = _make_akshare_df(rows)

        service = self._create_service()
        # Use real _filter_news_response (not mocked)
        with patch("akshare.stock_news_em", return_value=mock_df):
            result = service._fetch_akshare_news("159262", "科技HK", max_results=5, search_days=3)

        # All results should be filtered out due to old date
        self.assertIsNone(result)

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_akshare_rate_limit_sleep(self, mock_sleep, mock_get_config):
        """Verify sleep uses akshare_sleep_min/max from config."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=1.0, akshare_sleep_max=3.0,
        )
        with patch("akshare.stock_news_em", return_value=pd.DataFrame()):
            service = self._create_service()
            service._fetch_akshare_news("159262", "科技HK")

        mock_sleep.assert_called_once()
        call_arg = mock_sleep.call_args[0][0]
        self.assertGreaterEqual(call_arg, 1.0)
        self.assertLessEqual(call_arg, 3.0)


class TestOutcomeCAkshareFallback(unittest.TestCase):
    """Integration tests: Outcome C (all providers failed, AkShare saves)."""

    def _create_service_all_fail(self, *, news_max_age_days: int = 3):
        service = SearchService(
            bocha_keys=["dummy_key"],
            searxng_public_instances_enabled=False,
            news_max_age_days=news_max_age_days,
        )
        # Make provider always fail
        mock_search = MagicMock(return_value=_response([], provider="Bocha", success=False, error_message="API error"))
        service._providers[0].search = mock_search
        return service, mock_search

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_c_akshare_saves(self, mock_sleep, mock_get_config):
        """All providers fail -> AkShare fallback succeeds, provider='AkShare'."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        today = datetime.now().date()
        rows = [{
            "关键词": "159262",
            "新闻标题": "港股通科技ETF涨超2%",
            "新闻内容": "内容摘要...",
            "发布时间": today.isoformat(),
            "文章来源": "界面新闻",
            "新闻链接": "https://finance.eastmoney.com/a/12345.html",
        }]
        mock_df = _make_akshare_df(rows)

        service, mock_provider_search = self._create_service_all_fail()
        with patch("akshare.stock_news_em", return_value=mock_df):
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        self.assertTrue(result.success)
        self.assertEqual(result.provider, "AkShare")
        self.assertGreater(len(result.results), 0)

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_c_akshare_also_fails(self, mock_sleep, mock_get_config):
        """All providers + AkShare both fail -> success=False."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        service, _ = self._create_service_all_fail()
        with patch("akshare.stock_news_em", return_value=pd.DataFrame()):
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        self.assertFalse(result.success)
        self.assertEqual(result.provider, "None")


class TestOutcomeAAkshareAugment(unittest.TestCase):
    """Integration tests: Outcome A (insufficient Chinese results, AkShare augments)."""

    def _create_service_with_partial(self, *, news_max_age_days: int = 3, results=None):
        service = SearchService(
            bocha_keys=["dummy_key"],
            searxng_public_instances_enabled=False,
            news_max_age_days=news_max_age_days,
        )
        today = datetime.now().date()
        if results is None:
            results = [_result("中文新闻1", today.isoformat(), source="中文站点")]
        mock_search = MagicMock(return_value=_response(results))
        service._providers[0].search = mock_search
        return service, mock_search

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_a_akshare_augments(self, mock_sleep, mock_get_config):
        """Insufficient Chinese results -> AkShare supplements, provider='X+AkShare'."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        today = datetime.now().date()
        # Web search returns 2 Chinese results (less than max_results=5)
        web_results = [
            _result("中文新闻1", today.isoformat(), source="中文站点",
                    url="https://cn1.com/a1"),
            _result("中文新闻2", today.isoformat(), source="中文站点",
                    url="https://cn2.com/a2"),
        ]
        # AkShare returns 3 additional results
        ak_rows = [{
            "关键词": "159262",
            "新闻标题": "港股通科技ETF涨超2%",
            "新闻内容": "内容摘要...",
            "发布时间": today.isoformat(),
            "文章来源": "界面新闻",
            "新闻链接": "https://finance.eastmoney.com/a/ak1.html",
        }, {
            "关键词": "159262",
            "新闻标题": "芯片股走强",
            "新闻内容": "芯片板块大涨...",
            "发布时间": today.isoformat(),
            "文章来源": "东方财富",
            "新闻链接": "https://finance.eastmoney.com/a/ak2.html",
        }]
        mock_df = _make_akshare_df(ak_rows)

        service, mock_provider_search = self._create_service_with_partial(results=web_results)
        with patch("akshare.stock_news_em", return_value=mock_df):
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        self.assertTrue(result.success)
        self.assertIn("AkShare", result.provider)
        self.assertGreaterEqual(len(result.results), 3)  # 2 web + at least 1 AkShare

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_a_akshare_dedup(self, mock_sleep, mock_get_config):
        """URL dedup: AkShare doesn't duplicate existing web results."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        today = datetime.now().date()
        shared_url = "https://finance.eastmoney.com/a/shared.html"
        web_results = [
            _result("中文新闻1", today.isoformat(), source="中文站点",
                    url=shared_url),
        ]
        # AkShare returns same URL + different URL
        ak_rows = [{
            "关键词": "159262",
            "新闻标题": "相同新闻（URL重复）",
            "新闻内容": "相同内容...",
            "发布时间": today.isoformat(),
            "文章来源": "东方财富",
            "新闻链接": shared_url,
        }, {
            "关键词": "159262",
            "新闻标题": "新新闻",
            "新闻内容": "新内容...",
            "发布时间": today.isoformat(),
            "文章来源": "界面新闻",
            "新闻链接": "https://finance.eastmoney.com/a/new.html",
        }]
        mock_df = _make_akshare_df(ak_rows)

        service, _ = self._create_service_with_partial(results=web_results)
        with patch("akshare.stock_news_em", return_value=mock_df):
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        # Shared URL should not appear twice
        urls = [r.url for r in result.results]
        self.assertEqual(urls.count(shared_url), 1)
        self.assertIn("https://finance.eastmoney.com/a/new.html", urls)

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_a_sufficient_skips_akshare(self, mock_sleep, mock_get_config):
        """Sufficient Chinese results -> AkShare NOT called."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        today = datetime.now().date()
        # 5 Chinese results = sufficient for max_results=5
        web_results = [
            _result("中文新闻" + str(i), today.isoformat(), source="中文站点",
                    url=f"https://cn{i}.com/a{i}")
            for i in range(5)
        ]

        service, mock_provider_search = self._create_service_with_partial(results=web_results)
        with patch("akshare.stock_news_em") as mock_ak:
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        # AkShare should NOT be called
        mock_ak.assert_not_called()
        # Result should be pure web search
        self.assertNotIn("AkShare", result.provider)


class TestOutcomeBAkshareFallback(unittest.TestCase):
    """Integration tests: Outcome B (all results filtered out by date)."""

    def _create_service_filtered_out(self, *, news_max_age_days: int = 3):
        service = SearchService(
            bocha_keys=["dummy_key"],
            searxng_public_instances_enabled=False,
            news_max_age_days=news_max_age_days,
        )
        # Provider returns results with old dates that get filtered
        old_date = (datetime.now() - timedelta(days=30)).isoformat()
        mock_search = MagicMock(return_value=_response([
            _result("旧新闻", old_date),
        ]))
        service._providers[0].search = mock_search
        return service, mock_search

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_b_filtered_akshare_fallback(self, mock_sleep, mock_get_config):
        """All web results filtered by date -> AkShare fallback with fresh data."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        today = datetime.now().date()
        ak_rows = [{
            "关键词": "159262",
            "新闻标题": "新鲜新闻",
            "新闻内容": "最新内容...",
            "发布时间": today.isoformat(),
            "文章来源": "界面新闻",
            "新闻链接": "https://finance.eastmoney.com/a/fresh.html",
        }]
        mock_df = _make_akshare_df(ak_rows)

        service, _ = self._create_service_filtered_out()
        with patch("akshare.stock_news_em", return_value=mock_df):
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        self.assertTrue(result.success)
        self.assertEqual(result.provider, "AkShare")
        self.assertGreater(len(result.results), 0)

    @patch("src.search_service.get_config")
    @patch("src.search_service.time.sleep")
    def test_outcome_b_filtered_akshare_also_empty(self, mock_sleep, mock_get_config):
        """All web results filtered + AkShare also empty -> 'Filtered' empty success."""
        mock_get_config.return_value = SimpleNamespace(
            akshare_sleep_min=2.0, akshare_sleep_max=5.0,
        )
        service, _ = self._create_service_filtered_out()
        with patch("akshare.stock_news_em", return_value=pd.DataFrame()):
            result = service.search_stock_news("159262", "科技HK", max_results=5)

        # Should return the "Filtered" empty success response
        self.assertTrue(result.success)
        self.assertEqual(result.provider, "Filtered")
        self.assertEqual(len(result.results), 0)


if __name__ == "__main__":
    unittest.main()