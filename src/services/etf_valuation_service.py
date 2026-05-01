# -*- coding: utf-8 -*-
"""
ETF / Index valuation service (P0).

Pure business logic — receives already-fetched DataFrames,
calculates aggregate portfolio-level PE/PB/PS using the 整体法,
and computes multi-window historical percentiles.

Ported from ETF_Analysis/unified_valuation/calc_etf_valuation.py.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


MIN_COVERAGE = 50       # Minimum weight coverage % for valid calculation
MIN_DATA_POINTS = 5     # Minimum data points for percentile


@dataclass
class PercentileWindow:
    """Percentile stats for one time window."""
    current: Optional[float] = None
    min: Optional[float] = None
    max: Optional[float] = None
    p25: Optional[float] = None
    p50: Optional[float] = None
    p75: Optional[float] = None
    percentile: Optional[float] = None  # 0-100
    n: int = 0
    zone: Optional[str] = None  # 低估/偏低/合理/偏高/高估


@dataclass
class EtfValuationResult:
    """Complete ETF/index valuation result."""
    index_code: str = ""
    index_name: str = ""
    latest_period: str = ""
    data_type: str = "pure_A"  # pure_A / pure_HK / mixed
    current_pe: Optional[float] = None
    current_pb: Optional[float] = None
    current_ps: Optional[float] = None
    current_roe: Optional[float] = None
    percentiles: Dict[str, Dict[str, PercentileWindow]] = field(default_factory=dict)
    n_a_stocks: int = 0
    n_hk_stocks: int = 0
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        pct = {}
        for metric, windows in self.percentiles.items():
            pct[metric] = {}
            for win_name, w in windows.items():
                pct[metric][win_name] = {
                    'current': w.current,
                    'min': w.min,
                    'max': w.max,
                    'p25': w.p25,
                    'p50': w.p50,
                    'p75': w.p75,
                    'percentile': w.percentile,
                    'n': w.n,
                    'zone': w.zone,
                }
        return {
            'index_code': self.index_code,
            'index_name': self.index_name,
            'latest_period': self.latest_period,
            'data_type': self.data_type,
            'current': {
                'PE_TTM': self._safe(self.current_pe),
                'PB': self._safe(self.current_pb),
                'PS': self._safe(self.current_ps),
                'ROE': self._safe(self.current_roe),
            },
            'percentiles': pct,
            'n_a_stocks': self.n_a_stocks,
            'n_hk_stocks': self.n_hk_stocks,
            'errors': self.errors,
        }

    def to_markdown_summary(self) -> str:
        lines = []
        cur = self.to_dict()['current']
        lines.append("### 📊 指数估值分析")
        lines.append("")
        lines.append(f"| PE_TTM | PB | PS | ROE | 所属指数 |")
        lines.append("|--------|----|----|-----|---------|")
        pe_s = f"{cur['PE_TTM']:.1f}" if cur['PE_TTM'] else '--'
        pb_s = f"{cur['PB']:.2f}" if cur['PB'] else '--'
        ps_s = f"{cur['PS']:.1f}" if cur['PS'] else '--'
        roe_s = f"{cur['ROE']:.1f}%" if cur['ROE'] else '--'
        lines.append(f"| {pe_s} | {pb_s} | {ps_s} | {roe_s} | {self.index_name} |")

        pct = self.to_dict().get('percentiles', {})
        if pct:
            lines.extend(["", "**分位点:**", ""])
            lines.append(f"| 指标 | 1年 | 3年 | 5年 | 全历史 |")
            lines.append(f"|------|-----|-----|-----|--------|")
            for metric in ['PE_TTM', 'PB', 'PS']:
                if metric in pct and pct[metric]:
                    vals = []
                    for w in ['1Y', '3Y', '5Y', 'ALL']:
                        info = pct[metric].get(w, {})
                        if info.get('percentile') is not None:
                            zone = info.get('zone', '')
                            vals.append(f"{info['percentile']:.0f}%{zone}")
                        else:
                            vals.append('--')
                    lines.append(f"| {metric} | {vals[0]} | {vals[1]} | {vals[2]} | {vals[3]} |")
        lines.append("")
        return '\n'.join(lines)

    @staticmethod
    def _safe(v: Any) -> Optional[float]:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        return round(float(v), 2)


class EtfValuationService:
    """
    ETF/index valuation calculator using the aggregate method (整体法).

    PE = Σ(total_mv) / Σ(net_profit)
    PB = Σ(total_mv) / Σ(book_value)
    PS = Σ(total_mv) / Σ(revenue)
    """

    MIN_DATA_POINTS: int = 5

    def __init__(
        self,
        min_coverage: float = MIN_COVERAGE,
        min_data_points: int = 5,
    ) -> None:
        self.min_coverage = min_coverage
        self.min_data_points = min_data_points

    # ── Percentile calculation ──────────────────────────────────

    @classmethod
    def calc_percentiles(cls, series: pd.Series, current_val: float) -> PercentileWindow:
        clean = series.dropna()
        if len(clean) < cls.MIN_DATA_POINTS or pd.isna(current_val):
            return PercentileWindow(n=len(clean))

        pct = (clean < current_val).sum() / len(clean) * 100
        zone = cls._classify_zone(pct)

        return PercentileWindow(
            current=round(float(current_val), 2),
            min=round(float(clean.min()), 2),
            max=round(float(clean.max()), 2),
            p25=round(float(clean.quantile(0.25)), 2),
            p50=round(float(clean.quantile(0.50)), 2),
            p75=round(float(clean.quantile(0.75)), 2),
            percentile=round(pct, 1),
            n=len(clean),
            zone=zone,
        )

    @staticmethod
    def _classify_zone(pct: float) -> str:
        if pct < 20:
            return '低估'
        elif pct < 40:
            return '偏低'
        elif pct < 60:
            return '合理'
        elif pct < 80:
            return '偏高'
        return '高估'

    # ── 整体法 aggregate helpers ─────────────────────────────────

    @staticmethod
    def _calc_pe_aggregate(
        merged: pd.DataFrame,
        income_lookup: Dict[str, float],
        mv_col: str = 'total_mv',
        min_cov: float = MIN_COVERAGE,
    ) -> Tuple[Optional[float], int, float, int, int, int]:
        """PE = Σ(MV_yuan) / Σ(NP_from_income).

        daily_basic total_mv is in 万元, income n_income is in 元.
        Returns: (pe_val, n_participating, cov_w_pct, n_total, n_positive, n_negative)
        """
        with_mv = merged[merged[mv_col].notna() & (merged[mv_col] > 0)].copy()
        if len(with_mv) == 0:
            return None, 0, 0.0, 0, 0, 0

        total_mv_yuan = with_mv[mv_col].sum() * 10000

        np_values = []
        np_weights = []
        n_pos, n_neg = 0, 0
        for _, row in with_mv.iterrows():
            code = row['ts_code']
            if code in income_lookup:
                np_val = income_lookup[code]
                if pd.notna(np_val) and np_val != 0:
                    np_values.append(np_val)
                    np_weights.append(row['w_pct'])
                    if np_val > 0:
                        n_pos += 1
                    else:
                        n_neg += 1

        if not np_values:
            return None, 0, sum(np_weights), len(merged), 0, 0

        total_np = sum(np_values)
        cov_w = sum(np_weights)
        if total_np <= 0:
            return None, n_pos + n_neg, cov_w, len(merged), n_pos, n_neg

        if cov_w < min_cov:
            return None, n_pos + n_neg, cov_w, len(merged), n_pos, n_neg

        return total_mv_yuan / total_np, n_pos + n_neg, cov_w, len(merged), n_pos, n_neg

    @staticmethod
    def _calc_pb_aggregate(
        merged: pd.DataFrame,
        book_value_lookup: Dict[str, float],
        mv_col: str = 'total_mv',
        min_cov: float = MIN_COVERAGE,
    ) -> Tuple[Optional[float], int, float, int]:
        """PB = Σ(MV_yuan) / Σ(book_value_yuan)."""
        with_mv = merged[merged[mv_col].notna() & (merged[mv_col] > 0)].copy()
        if len(with_mv) == 0:
            return None, 0, 0.0, 0

        total_mv_yuan = with_mv[mv_col].sum() * 10000

        bv_values = []
        bv_weights = []
        for _, row in with_mv.iterrows():
            code = row['ts_code']
            if code in book_value_lookup:
                bv = book_value_lookup[code]
                if pd.notna(bv) and bv > 0:
                    bv_values.append(bv)
                    bv_weights.append(row['w_pct'])

        if not bv_values:
            return None, 0, sum(bv_weights), len(merged)

        total_bv = sum(bv_values)
        cov_w = sum(bv_weights)
        if cov_w < min_cov:
            return None, len(bv_values), cov_w, len(merged)

        return total_mv_yuan / total_bv, len(bv_values), cov_w, len(merged)

    @staticmethod
    def _calc_ps_aggregate(
        merged: pd.DataFrame,
        revenue_lookup: Dict[str, float],
        mv_col: str = 'total_mv',
        min_cov: float = MIN_COVERAGE,
    ) -> Tuple[Optional[float], int, float, int]:
        """PS = Σ(MV_yuan) / Σ(revenue_yuan)."""
        with_mv = merged[merged[mv_col].notna() & (merged[mv_col] > 0)].copy()
        if len(with_mv) == 0:
            return None, 0, 0.0, 0

        total_mv_yuan = with_mv[mv_col].sum() * 10000

        rev_values = []
        rev_weights = []
        for _, row in with_mv.iterrows():
            code = row['ts_code']
            if code in revenue_lookup:
                rev = revenue_lookup[code]
                if pd.notna(rev) and rev > 0:
                    rev_values.append(rev)
                    rev_weights.append(row['w_pct'])

        if not rev_values:
            return None, 0, sum(rev_weights), len(merged)

        total_rev = sum(rev_values)
        cov_w = sum(rev_weights)
        if cov_w < min_cov:
            return None, len(rev_values), cov_w, len(merged)

        return total_mv_yuan / total_rev, len(rev_values), cov_w, len(merged)

    @staticmethod
    def _calc_weighted_mean(
        df: pd.DataFrame, col: str, w_col: str = 'w'
    ) -> Tuple[Optional[float], int]:
        valid = df[df[col].notna()].copy()
        if len(valid) == 0:
            return None, 0
        return (valid[col] * valid[w_col]).sum() / valid[w_col].sum(), len(valid)

    # ── Data normalization ─────────────────────────────────────

    @staticmethod
    def normalize_valuation_data(
        daily_basic_df: pd.DataFrame,
        hk_fina_df: pd.DataFrame,
        roe_df: Optional[pd.DataFrame] = None,
    ) -> pd.DataFrame:
        """Normalize A-share and HK data to unified valuation schema."""
        dfs: List[pd.DataFrame] = []

        # A-share normalization
        if len(daily_basic_df) > 0:
            df_a = daily_basic_df.copy()
            for col in ['pe_ttm', 'pb', 'ps_ttm', 'total_mv']:
                if col in df_a.columns:
                    df_a[col] = pd.to_numeric(df_a[col], errors='coerce')
            df_a = df_a.rename(columns={'trade_date': 'period_date', 'ps_ttm': 'ps'})

            if roe_df is not None and len(roe_df) > 0 and 'roe' in roe_df.columns:
                roe_copy = roe_df.rename(columns={'end_date': 'period_date'})
                df_a = df_a.merge(
                    roe_copy[['ts_code', 'period_date', 'roe']],
                    on=['ts_code', 'period_date'],
                    how='left',
                )
            else:
                df_a['roe'] = np.nan
            df_a['market'] = 'A'
            dfs.append(df_a)

        # HK normalization
        if len(hk_fina_df) > 0:
            df_hk = hk_fina_df.copy()
            for col in ['pe_ttm', 'pb_ttm', 'total_market_cap', 'roe_yearly']:
                if col in df_hk.columns:
                    df_hk[col] = pd.to_numeric(df_hk[col], errors='coerce')

            if 'total_market_cap' in df_hk.columns and 'operate_income' in df_hk.columns:
                mv = pd.to_numeric(df_hk['total_market_cap'], errors='coerce')
                oi = pd.to_numeric(df_hk['operate_income'], errors='coerce')
                df_hk['ps'] = np.where(oi > 0, mv / oi, np.nan)
            else:
                df_hk['ps'] = np.nan

            df_hk = df_hk.rename(columns={
                'end_date': 'period_date',
                'pb_ttm': 'pb',
                'total_market_cap': 'total_mv',
                'roe_yearly': 'roe',
            })
            df_hk['market'] = 'HK'
            dfs.append(df_hk)

        if not dfs:
            return pd.DataFrame()

        result = pd.concat(dfs, ignore_index=True)
        needed = ['ts_code', 'period_date', 'pe_ttm', 'pb', 'ps', 'roe', 'total_mv', 'market']
        avail = [c for c in needed if c in result.columns]
        return result[avail]

    # ── Main calculation pipeline ──────────────────────────────

    def calculate(
        self,
        weights_df: pd.DataFrame,
        daily_basic_df: pd.DataFrame,
        income_df: pd.DataFrame,
        balancesheet_df: pd.DataFrame,
        hk_fina_df: Optional[pd.DataFrame] = None,
        roe_df: Optional[pd.DataFrame] = None,
    ) -> EtfValuationResult:
        """
        Run the full index valuation pipeline.

        Phases:
        1. Normalize data to unified schema
        2. Build lookup tables (ts_code → financial data in 元)
        3. Per-period aggregate calculation (整体法)
        4. Multi-window percentile calculation
        """
        errors: List[str] = []

        # Validate input
        if weights_df is None or len(weights_df) == 0 or 'trade_date' not in weights_df.columns:
            return EtfValuationResult(errors=['No weight data available'])

        # Rebuild weight map
        weight_map: Dict[str, pd.DataFrame] = {}
        for d in sorted(weights_df['trade_date'].unique()):
            wd = weights_df[weights_df['trade_date'] == d]
            weight_map[d] = wd[['ts_code', 'w', 'w_pct']].copy()

        dates = sorted(weight_map.keys())
        if not dates:
            return EtfValuationResult(errors=['No weight data available'])

        a_stocks = sorted(weights_df[~weights_df['is_hk']]['ts_code'].unique())
        hk_stocks = sorted(weights_df[weights_df['is_hk']]['ts_code'].unique())
        hk_fina_df = hk_fina_df if hk_fina_df is not None else pd.DataFrame()

        # Phase 1: normalize
        df_val_unified = self.normalize_valuation_data(daily_basic_df, hk_fina_df, roe_df)

        # Phase 2: build lookup tables
        net_profit_lookup = self._build_np_lookup(income_df)
        book_value_lookup = self._build_bv_lookup(balancesheet_df)
        revenue_lookup = self._build_rev_lookup(income_df)

        # Supplement HK lookups from hk_fina_indicator
        self._supplement_hk_lookups(hk_fina_df, net_profit_lookup, book_value_lookup, revenue_lookup)

        periods = sorted(df_val_unified['period_date'].unique())
        if len(periods) == 0:
            return EtfValuationResult(
                n_a_stocks=len(a_stocks),
                n_hk_stocks=len(hk_stocks),
                errors=['No period data available'],
            )

        # Phase 3: per-period aggregate
        records = []
        for period in periods:
            val_p = df_val_unified[df_val_unified['period_date'] == period]
            weights_row, wd = self._get_latest_weights(period, weight_map)
            if weights_row is None:
                continue

            merged = val_p.merge(weights_row[['ts_code', 'w', 'w_pct']], on='ts_code', how='inner')
            if len(merged) == 0:
                continue

            pe_val, pe_n, pe_w, pe_m, pe_pos, pe_neg = self._calc_pe_aggregate(merged, net_profit_lookup, min_cov=self.min_coverage)
            pb_val, pb_n, pb_w, pb_m = self._calc_pb_aggregate(merged, book_value_lookup, min_cov=self.min_coverage)
            ps_val, ps_n, ps_w, ps_m = self._calc_ps_aggregate(merged, revenue_lookup, min_cov=self.min_coverage)
            roe_val, roe_n = self._calc_weighted_mean(merged, 'roe')

            records.append({
                'period_date': period,
                'weight_date': wd,
                'pe': pe_val, 'pb': pb_val, 'ps': ps_val, 'roe': roe_val,
                'pe_n': pe_n, 'pb_n': pb_n, 'ps_n': ps_n, 'roe_n': roe_n,
                'pe_pos': pe_pos, 'pe_neg': pe_neg,
                'cov_w_pct': pe_w,
                'n_stocks_weight': len(weights_row),
                'n_stocks_data': len(val_p),
            })

        df_val = pd.DataFrame(records)

        # Phase 4: percentiles
        result = self._compute_percentiles(df_val, a_stocks, hk_stocks)
        result.errors = errors
        return result

    # ── Internal helpers ───────────────────────────────────────

    def _build_np_lookup(self, income_df: pd.DataFrame) -> Dict[str, float]:
        lookup: Dict[str, float] = {}
        if len(income_df) == 0 or 'n_income' not in income_df.columns:
            return lookup
        for _, row in income_df.iterrows():
            if pd.notna(row.get('n_income')):
                lookup[row['ts_code']] = row['n_income']
        return lookup

    def _build_bv_lookup(self, balancesheet_df: pd.DataFrame) -> Dict[str, float]:
        lookup: Dict[str, float] = {}
        if len(balancesheet_df) == 0 or 'total_hldr_eqy_exc_min_int' not in balancesheet_df.columns:
            return lookup
        for _, row in balancesheet_df.iterrows():
            if pd.notna(row.get('total_hldr_eqy_exc_min_int')):
                lookup[row['ts_code']] = row['total_hldr_eqy_exc_min_int']
        return lookup

    def _build_rev_lookup(self, income_df: pd.DataFrame) -> Dict[str, float]:
        lookup: Dict[str, float] = {}
        if len(income_df) == 0 or 'total_revenue' not in income_df.columns:
            return lookup
        for _, row in income_df.iterrows():
            if pd.notna(row.get('total_revenue')):
                lookup[row['ts_code']] = row['total_revenue']
        return lookup

    def _supplement_hk_lookups(
        self,
        hk_fina_df: pd.DataFrame,
        net_profit_lookup: Dict[str, float],
        book_value_lookup: Dict[str, float],
        revenue_lookup: Dict[str, float],
    ) -> None:
        if len(hk_fina_df) == 0:
            return
        for col in ['pe_ttm', 'pb_ttm', 'total_market_cap', 'operate_income']:
            if col in hk_fina_df.columns:
                hk_fina_df[col] = pd.to_numeric(hk_fina_df[col], errors='coerce')

        for code in hk_fina_df['ts_code'].unique():
            hk_data = hk_fina_df[hk_fina_df['ts_code'] == code].sort_values('end_date', ascending=False)
            latest = hk_data.iloc[0]
            mv = latest.get('total_market_cap')
            if pd.isna(mv) or mv <= 0:
                continue
            mv_yuan = mv * 10000
            pe = latest.get('pe_ttm')
            if pd.notna(pe) and pe != 0:
                net_profit_lookup[code] = mv_yuan / pe
            pb = latest.get('pb_ttm')
            if pd.notna(pb) and pb > 0:
                book_value_lookup[code] = mv_yuan / pb
            oi = latest.get('operate_income')
            if pd.notna(oi) and oi > 0:
                revenue_lookup[code] = oi * 10000

    @staticmethod
    def _get_latest_weights(
        date_str: str, weight_map: Dict[str, pd.DataFrame]
    ) -> Tuple[Optional[pd.DataFrame], str]:
        """Find the weight snapshot <= date_str (fallback to earliest)."""
        dates = sorted(weight_map.keys())
        for d in reversed(dates):
            if d <= date_str:
                return weight_map[d], d
        return weight_map[dates[0]], dates[0]

    def _compute_percentiles(
        self,
        df_val: pd.DataFrame,
        a_stocks: List[str],
        hk_stocks: List[str],
    ) -> EtfValuationResult:
        valid_pe = df_val[df_val['pe'].notna()].sort_values('period_date', ascending=False)
        if len(valid_pe) == 0:
            return EtfValuationResult(
                n_a_stocks=len(a_stocks),
                n_hk_stocks=len(hk_stocks),
                errors=['No valid PE records'],
            )

        cur_end = valid_pe.iloc[0]['period_date']
        cur_pe = valid_pe.iloc[0]['pe']
        cur_pb = valid_pe.iloc[0]['pb'] if pd.notna(valid_pe.iloc[0]['pb']) else None
        cur_ps = valid_pe.iloc[0]['ps'] if pd.notna(valid_pe.iloc[0]['ps']) else None
        cur_roe = valid_pe.iloc[0]['roe'] if pd.notna(valid_pe.iloc[0]['roe']) else None

        data_type = (
            'mixed' if (len(a_stocks) > 0 and len(hk_stocks) > 0)
            else 'pure_HK' if len(hk_stocks) > 0
            else 'pure_A'
        )

        result = EtfValuationResult(
            latest_period=cur_end,
            data_type=data_type,
            current_pe=cur_pe,
            current_pb=cur_pb,
            current_ps=cur_ps,
            current_roe=cur_roe,
            n_a_stocks=len(a_stocks),
            n_hk_stocks=len(hk_stocks),
            percentiles={},
        )

        windows = [('1Y', 1), ('3Y', 3), ('5Y', 5), ('ALL', None)]
        for metric_name, cur_val, col in [
            ('PE_TTM', cur_pe, 'pe'),
            ('PB', cur_pb, 'pb'),
            ('PS', cur_ps, 'ps'),
        ]:
            if cur_val is None or (isinstance(cur_val, float) and np.isnan(cur_val)):
                result.percentiles[metric_name] = {}
                continue

            result.percentiles[metric_name] = {}
            for win_name, win_years in windows:
                if win_years is None:
                    series = df_val[col].dropna()
                else:
                    start_year = int(cur_end[:4]) - win_years
                    start_date = f"{start_year}{cur_end[4:]}"
                    series = df_val[
                        (df_val['period_date'] >= start_date) &
                        (df_val['period_date'] <= cur_end)
                    ][col]

                result.percentiles[metric_name][win_name] = self.calc_percentiles(
                    series, cur_val
                )

        return result
