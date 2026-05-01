# -*- coding: utf-8 -*-
"""Tests for ETF valuation service (P0)."""

import os
import sys
import unittest

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services.etf_valuation_service import (
    EtfValuationService,
    EtfValuationResult,
    PercentileWindow,
)


# ── Helpers ────────────────────────────────────────────────────

def _make_synthetic_data(
    n_stocks: int = 5,
    n_periods: int = 12,
    pe_values: tuple = (10.0, 20.0),
    seed: int = 42,
) -> tuple:
    """Create synthetic DataFrames for testing."""
    rng = np.random.default_rng(seed)
    stocks = [f'{600000 + i}.SH' for i in range(n_stocks)]

    # weights
    weight_rows = []
    base_date = 20240430
    for i in range(4):  # 4 quarterly snapshots
        d = str(base_date + i * 100)
        for j, s in enumerate(stocks):
            weight_rows.append({
                'ts_code': s,
                'trade_date': d,
                'weight': 100.0 / n_stocks,
                'w': 1.0 / n_stocks,
                'w_pct': 100.0 / n_stocks,
                'is_hk': False,
            })
    weights_df = pd.DataFrame(weight_rows)

    # daily_basic: one row per stock per period (quarter-end)
    basic_rows = []
    for i in range(n_periods):
        d = str(20220101 + i * 100)
        for s in stocks:
            basic_rows.append({
                'ts_code': s,
                'trade_date': d,
                'pe_ttm': float(rng.uniform(*pe_values)),
                'pb': float(rng.uniform(1.0, 3.0)),
                'ps_ttm': float(rng.uniform(0.5, 2.0)),
                'total_mv': float(rng.uniform(10000, 50000)),
                'close': float(rng.uniform(10, 50)),
            })
    daily_basic_df = pd.DataFrame(basic_rows)

    # income: one row per stock (latest annual)
    income_rows = []
    for s in stocks:
        income_rows.append({
            'ts_code': s,
            'end_date': '20241231',
            'n_income': float(rng.uniform(500, 5000)) * 10000,  # net profit in yuan
            'total_revenue': float(rng.uniform(5000, 50000)) * 10000,  # revenue in yuan
        })
    income_df = pd.DataFrame(income_rows)

    # balancesheet: one row per stock
    bal_rows = []
    for s in stocks:
        bal_rows.append({
            'ts_code': s,
            'end_date': '20241231',
            'total_hldr_eqy_exc_min_int': float(rng.uniform(20000, 100000)) * 10000,
        })
    balancesheet_df = pd.DataFrame(bal_rows)

    return weights_df, daily_basic_df, income_df, balancesheet_df


# ── Unit tests: aggregate calculation ──────────────────────────

@pytest.mark.unit
class TestEtfValuationAggregate(unittest.TestCase):

    def setUp(self):
        self.service = EtfValuationService(min_coverage=50.0)

    def test_pe_aggregate_basic(self):
        merged = pd.DataFrame({
            'ts_code': ['600000.SH', '600001.SH'],
            'total_mv': [100.0, 200.0],  # 万元
            'w_pct': [50.0, 50.0],
        })
        income_lookup = {
            '600000.SH': 100000,  # 元 net profit
            '600001.SH': 200000,  # 元
        }
        pe, n, cov, total, pos, neg = self.service._calc_pe_aggregate(merged, income_lookup)
        # MV = (100+200)*10000 = 3,000,000元; NP = 300000元; PE = 3000000/300000 = 10.0
        self.assertIsNotNone(pe)
        self.assertAlmostEqual(pe, 10.0, delta=0.1)
        self.assertEqual(n, 2)
        self.assertEqual(cov, 100.0)
        self.assertEqual(pos, 2)
        self.assertEqual(neg, 0)

    def test_pe_aggregate_with_negative_earnings(self):
        merged = pd.DataFrame({
            'ts_code': ['600000.SH', '600001.SH'],
            'total_mv': [100.0, 200.0],
            'w_pct': [50.0, 50.0],
        })
        income_lookup = {
            '600000.SH': 100000,
            '600001.SH': -50000,  # loss
        }
        pe, n, cov, total, pos, neg = self.service._calc_pe_aggregate(merged, income_lookup)
        # MV = 3000000; NP = 100000 + (-50000) = 50000; PE = 60
        self.assertIsNotNone(pe)
        self.assertAlmostEqual(pe, 60.0, delta=0.5)
        self.assertEqual(pos, 1)
        self.assertEqual(neg, 1)

    def test_pe_aggregate_all_negative_returns_nan(self):
        merged = pd.DataFrame({
            'ts_code': ['600000.SH', '600001.SH'],
            'total_mv': [100.0, 200.0],
            'w_pct': [50.0, 50.0],
        })
        income_lookup = {
            '600000.SH': -100000,
            '600001.SH': -50000,
        }
        pe, n, cov, total, pos, neg = self.service._calc_pe_aggregate(merged, income_lookup)
        # Total NP = -150000 <= 0 → PE is NaN
        self.assertIsNone(pe)

    def test_pe_aggregate_low_coverage_returns_nan(self):
        merged = pd.DataFrame({
            'ts_code': ['600000.SH', '600001.SH'],
            'total_mv': [100.0, 200.0],
            'w_pct': [50.0, 50.0],
        })
        income_lookup = {
            '600000.SH': 100000,
            # 600001 not in lookup
        }
        pe, n, cov, total, pos, neg = self.service._calc_pe_aggregate(merged, income_lookup, min_cov=80.0)
        # Only 50% coverage < 80% threshold
        self.assertIsNone(pe)

    def test_pb_aggregate_basic(self):
        merged = pd.DataFrame({
            'ts_code': ['600000.SH', '600001.SH'],
            'total_mv': [100.0, 200.0],
            'w_pct': [50.0, 50.0],
        })
        bv_lookup = {'600000.SH': 300000, '600001.SH': 600000}
        pb, n, cov, total = self.service._calc_pb_aggregate(merged, bv_lookup)
        # MV = 3000000; BV = 900000; PB = 3.33
        self.assertIsNotNone(pb)
        self.assertAlmostEqual(pb, 3.33, delta=0.1)

    def test_ps_aggregate_basic(self):
        merged = pd.DataFrame({
            'ts_code': ['600000.SH', '600001.SH'],
            'total_mv': [100.0, 200.0],
            'w_pct': [50.0, 50.0],
        })
        rev_lookup = {'600000.SH': 200000, '600001.SH': 400000}
        ps, n, cov, total = self.service._calc_ps_aggregate(merged, rev_lookup)
        # MV = 3000000; Revenue = 600000; PS = 5.0
        self.assertIsNotNone(ps)
        self.assertAlmostEqual(ps, 5.0, delta=0.1)

    def test_weighted_mean(self):
        df = pd.DataFrame({
            'ts_code': ['600000', '600001'],
            'roe': [10.0, 20.0],
            'w': [0.3, 0.7],
        })
        val, n = self.service._calc_weighted_mean(df, 'roe')
        # (10*0.3 + 20*0.7) / 1.0 = 17.0
        self.assertAlmostEqual(val, 17.0, delta=0.1)
        self.assertEqual(n, 2)


# ── Unit tests: percentiles and zones ──────────────────────────

@pytest.mark.unit
class TestEtfValuationPercentiles(unittest.TestCase):

    def test_percentile_basic(self):
        series = pd.Series([10.0, 12.0, 14.0, 16.0, 18.0, 20.0])
        result = EtfValuationService.calc_percentiles(series, 15.0)
        # 15 < [16, 18, 20] → 3 values are >= 15 → 3/6 = 50%
        self.assertEqual(result.percentile, 50.0)
        self.assertEqual(result.zone, '合理')
        self.assertEqual(result.n, 6)
        self.assertEqual(result.current, 15.0)

    def test_percentile_zone_low(self):
        series = pd.Series([10.0, 12.0, 14.0, 16.0, 18.0, 20.0])
        result = EtfValuationService.calc_percentiles(series, 10.5)
        self.assertEqual(result.zone, '低估')
        self.assertAlmostEqual(result.percentile, 16.7, delta=0.5)

    def test_percentile_zone_high(self):
        series = pd.Series([10.0, 12.0, 14.0, 16.0, 18.0, 20.0])
        result = EtfValuationService.calc_percentiles(series, 19.5)
        self.assertEqual(result.zone, '高估')

    def test_percentile_insufficient_data(self):
        series = pd.Series([10.0, 12.0, 14.0])  # only 3 points, need 5
        result = EtfValuationService.calc_percentiles(series, 12.0)
        self.assertIsNone(result.percentile)
        self.assertEqual(result.n, 3)

    def test_zone_boundaries(self):
        zones = [
            (10, '低估'),
            (25, '偏低'),
            (45, '合理'),
            (65, '偏高'),
            (85, '高估'),
        ]
        for pct, expected_zone in zones:
            with self.subTest(pct=pct):
                self.assertEqual(EtfValuationService._classify_zone(pct), expected_zone)


# ── Integration tests: full pipeline ───────────────────────────

@pytest.mark.integration
class TestEtfValuationIntegration(unittest.TestCase):

    def test_full_calculation_pipeline(self):
        """End-to-end test with synthetic data."""
        weights_df, daily_basic_df, income_df, balancesheet_df = _make_synthetic_data(
            n_stocks=5, n_periods=12
        )

        service = EtfValuationService(min_coverage=50.0)
        result = service.calculate(
            weights_df=weights_df,
            daily_basic_df=daily_basic_df,
            income_df=income_df,
            balancesheet_df=balancesheet_df,
        )

        self.assertIsInstance(result, EtfValuationResult)
        self.assertIsNotNone(result.latest_period)
        self.assertIsNotNone(result.current_pe)
        self.assertIsNotNone(result.current_pb)
        self.assertIsNotNone(result.current_ps)
        self.assertEqual(result.data_type, 'pure_A')
        self.assertEqual(result.n_a_stocks, 5)
        self.assertEqual(result.n_hk_stocks, 0)

        # Check percentiles exist
        for metric in ['PE_TTM', 'PB', 'PS']:
            self.assertIn(metric, result.percentiles)
            for win in ['1Y', '3Y', '5Y', 'ALL']:
                self.assertIn(win, result.percentiles[metric])

    def test_result_to_dict(self):
        weights_df, daily_basic_df, income_df, balancesheet_df = _make_synthetic_data()
        service = EtfValuationService()
        result = service.calculate(weights_df, daily_basic_df, income_df, balancesheet_df)
        result.index_code = '000300.SH'
        result.index_name = '沪深300'

        d = result.to_dict()
        self.assertEqual(d['index_code'], '000300.SH')
        self.assertEqual(d['index_name'], '沪深300')
        self.assertIn('current', d)
        self.assertIn('percentiles', d)
        self.assertIn('PE_TTM', d['current'])

    def test_result_to_markdown_summary(self):
        weights_df, daily_basic_df, income_df, balancesheet_df = _make_synthetic_data()
        service = EtfValuationService()
        result = service.calculate(weights_df, daily_basic_df, income_df, balancesheet_df)
        result.index_code = '000300.SH'
        result.index_name = '沪深300'

        md = result.to_markdown_summary()
        self.assertIn('指数估值分析', md)
        self.assertIn('沪深300', md)
        self.assertIn('分位点', md)

    def test_empty_data_returns_error_result(self):
        service = EtfValuationService()
        result = service.calculate(
            weights_df=pd.DataFrame(),
            daily_basic_df=pd.DataFrame(),
            income_df=pd.DataFrame(),
            balancesheet_df=pd.DataFrame(),
        )
        self.assertTrue(len(result.errors) > 0)

    def test_normalize_valuation_data(self):
        df_a = pd.DataFrame({
            'ts_code': ['600000.SH'],
            'trade_date': ['20241231'],
            'pe_ttm': ['15.0'],
            'pb': ['1.5'],
            'ps_ttm': ['0.8'],
            'total_mv': ['10000'],
        })
        normalized = EtfValuationService.normalize_valuation_data(df_a, pd.DataFrame())
        self.assertIn('period_date', normalized.columns)
        self.assertIn('pe_ttm', normalized.columns)
        self.assertEqual(normalized.iloc[0]['market'], 'A')

    def test_hk_supplement_lookups(self):
        """HK financial data correctly supplements lookups."""
        df_hk = pd.DataFrame({
            'ts_code': ['00700.HK'],
            'end_date': ['20241231'],
            'pe_ttm': ['20.0'],
            'pb_ttm': ['3.0'],
            'total_market_cap': ['5000000'],  # 万元
            'operate_income': ['100000'],     # 万元
        })

        service = EtfValuationService()
        np_lookup = {}
        bv_lookup = {}
        rev_lookup = {}
        service._supplement_hk_lookups(df_hk, np_lookup, bv_lookup, rev_lookup)

        # MV = 5000000 * 10000 = 5e10 元, PE = 20 → NP = 5e10/20 = 2.5e9
        self.assertIn('00700.HK', np_lookup)
        self.assertAlmostEqual(np_lookup['00700.HK'], 2.5e9, delta=1e6)
        # PB = 3 → BV = 5e10/3 = 1.666e10
        self.assertIn('00700.HK', bv_lookup)
        # Revenue = 100000 * 10000 = 1e9 元
        self.assertIn('00700.HK', rev_lookup)
        self.assertAlmostEqual(rev_lookup['00700.HK'], 1e9, delta=1e4)


if __name__ == '__main__':
    unittest.main()
