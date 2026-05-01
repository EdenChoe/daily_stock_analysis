# -*- coding: utf-8 -*-
"""Tests for ETF valuation stock-level JSON cache."""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.etf_valuation_cache import (
    CACHE_MAX_AGE_DAYS,
    EtfValuationCache,
)


# ── Helpers ────────────────────────────────────────────────────

def _make_daily_basic_df(n_rows: int = 3, seed: int = 42):
    import numpy as np
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n_rows):
        d = str(20241201 + i)
        rows.append({
            'trade_date': d,
            'ts_code': '600000.SH',
            'pe_ttm': float(rng.uniform(10, 20)),
            'pb': float(rng.uniform(1, 3)),
            'ps_ttm': float(rng.uniform(0.5, 2)),
            'total_mv': float(rng.uniform(10000, 50000)),
            'close': float(rng.uniform(10, 50)),
        })
    return pd.DataFrame(rows)


# ── Unit tests ─────────────────────────────────────────────────

@pytest.mark.unit
class TestEtfValuationCache(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cache_dir = Path(self.tmpdir.name) / "etf_valuation_cache"
        self.cache = EtfValuationCache(cache_dir=self.cache_dir)

    def tearDown(self):
        self.tmpdir.cleanup()

    # ── Save / Load ──────────────────────────────────────────

    def test_save_and_load_dict_records(self):
        records = [
            {'trade_date': '20241201', 'pe_ttm': 15.0, 'pb': 1.5},
            {'trade_date': '20241202', 'pe_ttm': 16.0, 'pb': 1.6},
        ]
        self.cache.save_stock_cache('daily_basic', '600000.SH', records)

        loaded = self.cache.load_stock_cache('daily_basic', '600000.SH')
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded['ts_code'], '600000.SH')
        self.assertEqual(loaded['api_name'], 'daily_basic')
        self.assertEqual(len(loaded['records']), 2)
        self.assertEqual(loaded['records'][0]['pe_ttm'], 15.0)

    def test_save_and_load_dataframe(self):
        df = _make_daily_basic_df(5)
        self.cache.save_stock_cache('daily_basic', '600001.SH', df)

        loaded = self.cache.load_stock_cache('daily_basic', '600001.SH')
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded['records']), 5)

    def test_save_with_extra_meta(self):
        self.cache.save_stock_cache(
            'income', '600000.SH',
            [{'n_income': 1000}],
            extra_meta={'fiscal_year': '2024', 'note': 'test'},
        )
        loaded = self.cache.load_stock_cache('income', '600000.SH')
        self.assertIn('fiscal_year', loaded)
        self.assertEqual(loaded['fiscal_year'], '2024')
        self.assertEqual(loaded['note'], 'test')

    def test_load_missing_cache_returns_none(self):
        loaded = self.cache.load_stock_cache('daily_basic', 'nonexistent.SH')
        self.assertIsNone(loaded)

    def test_load_corrupted_cache_returns_none(self):
        path = self.cache._stock_cache_path('daily_basic', '600000.SH')
        path.write_text('not valid json{{{', encoding='utf-8')
        loaded = self.cache.load_stock_cache('daily_basic', '600000.SH')
        self.assertIsNone(loaded)

    # ── Freshness ────────────────────────────────────────────

    def test_is_cache_fresh_true(self):
        self.cache.save_stock_cache('daily_basic', '600000.SH',
                                     [{'trade_date': '20241201'}])
        self.assertTrue(self.cache.is_cache_fresh('daily_basic', '600000.SH'))

    def test_is_cache_fresh_missing(self):
        self.assertFalse(self.cache.is_cache_fresh('daily_basic', 'nonexistent.SH'))

    def test_is_cache_fresh_stale(self):
        # Write a cache with an old fetch_date
        old_date = (datetime.now() - timedelta(days=CACHE_MAX_AGE_DAYS + 2)).strftime('%Y%m%d')
        cache_data = {
            'ts_code': '600000.SH',
            'fetch_date': old_date,
            'api_name': 'daily_basic',
            'records': [],
        }
        path = self.cache._stock_cache_path('daily_basic', '600000.SH')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(cache_data, f)
        self.assertFalse(self.cache.is_cache_fresh('daily_basic', '600000.SH'))

    # ── Merge ────────────────────────────────────────────────

    def test_merge_no_existing_cache(self):
        new_df = _make_daily_basic_df(3)
        result = self.cache.merge_daily_basic_cache('600000.SH', new_df)
        self.assertEqual(len(result), 3)
        # Verify cache was saved
        loaded = self.cache.load_stock_cache('daily_basic', '600000.SH')
        self.assertEqual(len(loaded['records']), 3)

    def test_merge_with_existing_cache_dedup(self):
        # First insert
        df1 = pd.DataFrame([
            {'trade_date': '20241201', 'ts_code': '600000.SH', 'pe_ttm': 10.0, 'close': 20.0},
            {'trade_date': '20241202', 'ts_code': '600000.SH', 'pe_ttm': 11.0, 'close': 21.0},
        ])
        self.cache.merge_daily_basic_cache('600000.SH', df1)

        # Second insert with overlapping date
        df2 = pd.DataFrame([
            {'trade_date': '20241202', 'ts_code': '600000.SH', 'pe_ttm': 12.0, 'close': 22.0},
            {'trade_date': '20241203', 'ts_code': '600000.SH', 'pe_ttm': 13.0, 'close': 23.0},
        ])
        result = self.cache.merge_daily_basic_cache('600000.SH', df2)

        self.assertEqual(len(result), 3)
        # 20241202 should have the new value (keep='last')
        row = result[result['trade_date'] == '20241202'].iloc[0]
        self.assertEqual(row['pe_ttm'], 12.0)
        self.assertEqual(row['close'], 22.0)

    def test_merge_empty_new_df(self):
        df1 = _make_daily_basic_df(2)
        self.cache.merge_daily_basic_cache('600000.SH', df1)

        result = self.cache.merge_daily_basic_cache('600000.SH', pd.DataFrame())
        self.assertEqual(len(result), 2)  # unchanged

    # ── Missing Range ────────────────────────────────────────

    def test_missing_range_no_cache(self):
        need, start, end = self.cache.daily_basic_missing_range(
            '600000.SH', '20240101', '20241231'
        )
        self.assertTrue(need)
        self.assertEqual(start, '20240101')
        self.assertEqual(end, '20241231')

    def test_missing_range_fully_covered(self):
        self.cache.save_stock_cache('daily_basic', '600000.SH', [
            {'trade_date': '20240101', 'pe_ttm': 10.0},
            {'trade_date': '20240630', 'pe_ttm': 12.0},
            {'trade_date': '20241231', 'pe_ttm': 14.0},
        ])
        need, start, end = self.cache.daily_basic_missing_range(
            '600000.SH', '20240101', '20241231'
        )
        self.assertFalse(need)
        self.assertIsNone(start)
        self.assertIsNone(end)

    def test_missing_range_partial_coverage_before(self):
        self.cache.save_stock_cache('daily_basic', '600000.SH', [
            {'trade_date': '20240701', 'pe_ttm': 10.0},
            {'trade_date': '20241231', 'pe_ttm': 12.0},
        ])
        need, start, end = self.cache.daily_basic_missing_range(
            '600000.SH', '20240101', '20241231'
        )
        self.assertTrue(need)
        # Cache min is 20240701 > requested min 20240101, so fetch from 20240101
        self.assertEqual(start, '20240101')
        self.assertEqual(end, '20241231')

    def test_missing_range_partial_coverage_after(self):
        self.cache.save_stock_cache('daily_basic', '600000.SH', [
            {'trade_date': '20240101', 'pe_ttm': 10.0},
            {'trade_date': '20240630', 'pe_ttm': 12.0},
        ])
        need, start, end = self.cache.daily_basic_missing_range(
            '600000.SH', '20240101', '20241231'
        )
        self.assertTrue(need)
        # Cache max is 20240630 < requested max 20241231, so fetch from 20240630
        self.assertEqual(start, '20240630')
        self.assertEqual(end, '20241231')

    # ── Directory structure ──────────────────────────────────

    def test_cache_directory_created(self):
        self.assertTrue(self.cache_dir.exists())
        self.assertTrue(self.cache_dir.is_dir())

    def test_stock_cache_path_format(self):
        path = self.cache._stock_cache_path('daily_basic', '600000.SH')
        self.assertIn('daily_basic', str(path))
        self.assertIn('600000_SH', str(path))
        self.assertTrue(path.parent.exists())  # subdirectory created

    def test_multiple_api_names_isolated(self):
        self.cache.save_stock_cache('daily_basic', '600000.SH',
                                     [{'trade_date': '20241201'}])
        self.cache.save_stock_cache('income', '600000.SH',
                                     [{'n_income': 5000}])

        basic = self.cache.load_stock_cache('daily_basic', '600000.SH')
        income = self.cache.load_stock_cache('income', '600000.SH')

        self.assertEqual(basic['api_name'], 'daily_basic')
        self.assertEqual(income['api_name'], 'income')
        # Same stock, different api → different files
        self.assertNotEqual(
            self.cache._stock_cache_path('daily_basic', '600000.SH'),
            self.cache._stock_cache_path('income', '600000.SH'),
        )


if __name__ == '__main__':
    unittest.main()
