# -*- coding: utf-8 -*-
"""
ETF / Index valuation service (P0).

Pure business logic — receives already-fetched DataFrames,
calculates aggregate portfolio-level PE/PB/PS using the 整体法,
and computes multi-window historical percentiles.

PE uses TTM (trailing 12 months) with quarterly de-cumulation of
Chinese GAAP cumulative income reports. PB and PS use annual (1231)
data — BV is point-in-time, and revenue is less quarterly-sensitive.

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
    index_category: str = ""       # e.g. "上证50", "科创50"
    primary_indicator: str = ""    # e.g. "PB", "PE_TTM", "PS"
    indicator_reason: str = ""     # Why this primary indicator is most relevant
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
            'index_category': self.index_category,
            'primary_indicator': self.primary_indicator,
            'indicator_reason': self.indicator_reason,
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
        primary = self.primary_indicator
        lines = []
        cur = self.to_dict()['current']
        pct = self.to_dict().get('percentiles', {})

        metric_order = [primary] if primary else []
        for m in ['PE_TTM', 'PB', 'PS', 'ROE']:
            if m != primary:
                metric_order.append(m)

        def _fmt_cur(m: str) -> str:
            v = cur.get(m)
            if v is None:
                return '--'
            if m == 'PE_TTM':
                return f'{v:.1f}'
            if m == 'PB':
                return f'{v:.2f}'
            if m == 'PS':
                return f'{v:.1f}'
            if m == 'ROE':
                return f'{v:.1f}%'
            return str(v)

        lines.append("### 📊 指数估值分析")
        lines.append("")
        if self.index_name:
            label = f"**{self.index_name}**"
            if self.index_category:
                label += f"（{self.index_category}）"
            lines.append(label)
            lines.append("")

        windows = ['3Y', '5Y', 'ALL']
        has_any_pct = any(
            m in pct and any(pct[m].get(w, {}).get('percentile') is not None for w in windows)
            for m in ['PE_TTM', 'PB', 'PS']
        )

        if has_any_pct:
            hdr = "| 指标 | 当前值 | 3年分位 | 5年分位 | 全历史分位 | 历史区间(低→高) |"
            sep = "|------|--------|---------|---------|-----------|----------------|"
            lines.extend([hdr, sep])
            for metric in metric_order:
                if metric == 'ROE':
                    continue
                cur_s = _fmt_cur(metric)
                mp = pct.get(metric, {})
                vals = []
                his_lo = '--'
                his_hi = '--'
                for w in windows:
                    info = mp.get(w, {}) or {}
                    p_val = info.get('percentile')
                    if p_val is not None:
                        zone = info.get('zone', '')
                        vals.append(f"{p_val:.0f}%（{zone}）")
                        if w == 'ALL':
                            lo = info.get('min')
                            hi = info.get('max')
                            if lo is not None and hi is not None:
                                his_lo = f'{lo:.2f}'
                                his_hi = f'{hi:.2f}'
                    else:
                        vals.append('--')
                while len(vals) < 3:
                    vals.append('--')
                label = f"★ **{metric}**" if metric == primary else f"  {metric}"
                his = f"{his_lo} → {his_hi}" if his_lo != '--' else '--'
                lines.append(f"| {label} | {cur_s} | {vals[0]} | {vals[1]} | {vals[2]} | {his} |")

            # ROE row (no percentiles, just current)
            if 'ROE' in metric_order:
                cur_s = _fmt_cur('ROE')
                label = f"★ **ROE**" if primary == 'ROE' else "  ROE"
                lines.append(f"| {label} | {cur_s} | — | — | — | — |")
        else:
            lines.extend([
                "| 指标 | 当前值 |",
                "|------|--------|",
            ])
            for metric in metric_order:
                cur_s = _fmt_cur(metric)
                label = f"★ **{metric}**" if metric == primary else metric
                lines.append(f"| {label} | {cur_s} |")

        lines.append("")
        if self.indicator_reason:
            lines.append(f"> **{self.index_category or self.index_name}** 以 **{primary}** 为主要估值指标：{self.indicator_reason}")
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
        """PE = Σ(MV_yuan) / Σ(NP_from_income). Vectorized."""
        with_mv = merged[merged[mv_col].notna() & (merged[mv_col] > 0)]
        if len(with_mv) == 0:
            return None, 0, 0.0, 0, 0, 0

        total_mv_yuan = with_mv[mv_col].sum() * 10000

        np_series = with_mv['ts_code'].map(income_lookup)
        valid = np_series.notna() & (np_series != 0)
        if not valid.any():
            return None, 0, with_mv['w_pct'].sum(), len(merged), 0, 0

        n_pos = (np_series[valid] > 0).sum()
        n_neg = (np_series[valid] < 0).sum()
        total_np = np_series[valid].sum()
        cov_w = with_mv.loc[valid, 'w_pct'].sum()

        if total_np <= 0 or cov_w < min_cov:
            return None, int(valid.sum()), cov_w, len(merged), int(n_pos), int(n_neg)

        return total_mv_yuan / total_np, int(valid.sum()), cov_w, len(merged), int(n_pos), int(n_neg)

    @staticmethod
    def _calc_pb_aggregate(
        merged: pd.DataFrame,
        book_value_lookup: Dict[str, float],
        mv_col: str = 'total_mv',
        min_cov: float = MIN_COVERAGE,
    ) -> Tuple[Optional[float], int, float, int]:
        """PB = Σ(MV_yuan) / Σ(book_value_yuan). Vectorized."""
        with_mv = merged[merged[mv_col].notna() & (merged[mv_col] > 0)]
        if len(with_mv) == 0:
            return None, 0, 0.0, 0

        total_mv_yuan = with_mv[mv_col].sum() * 10000

        bv_series = with_mv['ts_code'].map(book_value_lookup)
        valid = bv_series.notna() & (bv_series > 0)
        if not valid.any():
            return None, 0, with_mv['w_pct'].sum(), len(merged)

        total_bv = bv_series[valid].sum()
        cov_w = with_mv.loc[valid, 'w_pct'].sum()
        if cov_w < min_cov:
            return None, int(valid.sum()), cov_w, len(merged)

        return total_mv_yuan / total_bv, int(valid.sum()), cov_w, len(merged)

    @staticmethod
    def _calc_ps_aggregate(
        merged: pd.DataFrame,
        revenue_lookup: Dict[str, float],
        mv_col: str = 'total_mv',
        min_cov: float = MIN_COVERAGE,
    ) -> Tuple[Optional[float], int, float, int]:
        """PS = Σ(MV_yuan) / Σ(revenue_yuan). Vectorized."""
        with_mv = merged[merged[mv_col].notna() & (merged[mv_col] > 0)]
        if len(with_mv) == 0:
            return None, 0, 0.0, 0

        total_mv_yuan = with_mv[mv_col].sum() * 10000

        rev_series = with_mv['ts_code'].map(revenue_lookup)
        valid = rev_series.notna() & (rev_series > 0)
        if not valid.any():
            return None, 0, with_mv['w_pct'].sum(), len(merged)

        total_rev = rev_series[valid].sum()
        cov_w = with_mv.loc[valid, 'w_pct'].sum()
        if cov_w < min_cov:
            return None, int(valid.sum()), cov_w, len(merged)

        return total_mv_yuan / total_rev, int(valid.sum()), cov_w, len(merged)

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
            # hk_fina_indicator returns total_market_cap in 元,
            # convert to 万元 to match A-share daily_basic total_mv unit
            df_hk['total_mv'] = df_hk['total_mv'] / 10000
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
        cached_records: Optional[List[Dict[str, Any]]] = None,
        index_code: str = "",
    ) -> EtfValuationResult:
        """
        Run the full index valuation pipeline.

        Phases:
        1. Normalize data to unified schema
        2. Build lookup tables (ts_code → financial data in 元)
        3. Per-period aggregate calculation (整体法) — iterates over ALL
           daily_basic trading dates (~1200) with forward-filled weights,
           not just weight snapshot dates (~5). Historical records are cached
           to avoid re-computation.
        4. Multi-window percentile calculation

        Args:
            cached_records: Previously computed records from persistent cache.
                Only dates after the latest cached date will be computed.
            index_code: Index code for cache persistence (e.g., '000001.SH').
        """
        import logging
        _log = logging.getLogger(__name__)
        errors: List[str] = []

        # Validate input
        if weights_df is None or len(weights_df) == 0 or 'trade_date' not in weights_df.columns:
            return EtfValuationResult(errors=['No weight data available'])

        # Rebuild weight map (sorted for forward-fill)
        weight_map: Dict[str, pd.DataFrame] = {}
        for d in sorted(weights_df['trade_date'].unique()):
            wd = weights_df[weights_df['trade_date'] == d]
            weight_map[d] = wd[['ts_code', 'w', 'w_pct']].copy()
        weight_dates = sorted(weight_map.keys())

        if not weight_dates:
            return EtfValuationResult(errors=['No weight data available'])

        a_stocks = sorted(weights_df[~weights_df['is_hk']]['ts_code'].unique())
        hk_stocks = sorted(weights_df[weights_df['is_hk']]['ts_code'].unique())
        hk_fina_df = hk_fina_df if hk_fina_df is not None else pd.DataFrame()

        # Phase 1: normalize
        df_val_unified = self.normalize_valuation_data(daily_basic_df, hk_fina_df, roe_df)

        # Pre-build HK lookups (static — HK financial data doesn't have
        # the same period structure as A-share annual reports)
        hk_np: Dict[str, float] = {}
        hk_bv: Dict[str, float] = {}
        hk_rev: Dict[str, float] = {}
        self._supplement_hk_lookups(hk_fina_df, hk_np, hk_bv, hk_rev)

        periods = sorted(df_val_unified['period_date'].unique())
        if len(periods) == 0:
            return EtfValuationResult(
                n_a_stocks=len(a_stocks),
                n_hk_stocks=len(hk_stocks),
                errors=['No period data available'],
            )

        # Pre-index income/balancesheet by end_date for fast period-matched lookup
        inc_by_period: Dict[str, pd.DataFrame] = {}
        if len(income_df) > 0:
            for ed in sorted(income_df['end_date'].unique()):
                inc_by_period[ed] = income_df[income_df['end_date'] == ed]
        bs_by_period: Dict[str, pd.DataFrame] = {}
        if len(balancesheet_df) > 0:
            for ed in sorted(balancesheet_df['end_date'].unique()):
                bs_by_period[ed] = balancesheet_df[balancesheet_df['end_date'] == ed]

        # ── Phase 2: determine which dates need computation ──────
        # Historical records are cached; only compute dates after latest cached.
        if cached_records:
            latest_cached = max(r.get('period_date', '') for r in cached_records if r.get('period_date'))
            periods_to_compute = [p for p in periods if p > latest_cached]
            records = [r for r in cached_records if r.get('period_date', '') <= latest_cached]
            if periods_to_compute:
                _log.info(f"[ETF估值] 增量计算: {len(periods_to_compute)} 个新日期 (缓存 {len(records)} 条)")
            else:
                _log.info(f"[ETF估值] 全量缓存命中: {len(records)} 条记录，无需计算")
        else:
            periods_to_compute = periods
            records = []
            _log.info(f"[ETF估值] 首次计算: {len(periods_to_compute)} 个日期")

        # Pre-build bisect index for fast weight-date lookup
        from bisect import bisect_right
        import numpy as np

        # Phase 3: per-period aggregate (daily_basic-driven with forward-filled weights)
        for period in periods_to_compute:
            # Find nearest weight_date <= period (forward-fill weights)
            idx = bisect_right(weight_dates, period) - 1
            if idx < 0:
                continue  # period predates all weight snapshots
            wd = weight_dates[idx]
            weights_row = weight_map[wd]

            val_p = df_val_unified[df_val_unified['period_date'] == period]
            merged = val_p.merge(weights_row[['ts_code', 'w', 'w_pct']], on='ts_code', how='inner')
            if len(merged) == 0:
                continue

            # --- TTM NP lookup for PE (quarterly de-cumulated) ---
            ttm_np_lookup = self._build_ttm_np_lookup(inc_by_period, wd)
            for k, v in hk_np.items():
                ttm_np_lookup.setdefault(k, v)

            # --- Annual lookups for PB and PS (1231 only) ---
            ann_candidates = [p for p in inc_by_period.keys() if p <= wd and p.endswith('1231')]
            ann_period = max(ann_candidates) if ann_candidates else period
            ann_inc_df = inc_by_period.get(ann_period, pd.DataFrame())
            bs_period_df = bs_by_period.get(ann_period, pd.DataFrame())

            bv_lookup = self._build_bv_lookup(bs_period_df)
            rev_lookup = self._build_rev_lookup(ann_inc_df)
            for k, v in hk_bv.items():
                bv_lookup.setdefault(k, v)
            for k, v in hk_rev.items():
                rev_lookup.setdefault(k, v)

            pe_val, pe_n, pe_w, pe_m, pe_pos, pe_neg = self._calc_pe_aggregate(merged, ttm_np_lookup, min_cov=self.min_coverage)
            pb_val, pb_n, pb_w, pb_m = self._calc_pb_aggregate(merged, bv_lookup, min_cov=self.min_coverage)
            ps_val, ps_n, ps_w, ps_m = self._calc_ps_aggregate(merged, rev_lookup, min_cov=self.min_coverage)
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

        # Persist updated records to cache
        if index_code and len(records) > 0:
            from src.services.etf_valuation_cache import IndexValuationRecordCache
            rec_cache = IndexValuationRecordCache()
            rec_cache.save_records(index_code, records)

        df_val = pd.DataFrame(records)

        # Phase 4: percentiles
        result = self._compute_percentiles(df_val, a_stocks, hk_stocks)
        result.errors = result.errors + errors
        return result

    # ── Internal helpers ───────────────────────────────────────

    def _build_np_lookup(self, income_df: pd.DataFrame) -> Dict[str, float]:
        """Build net profit lookup using latest ANNUAL report (Dec 31).

        Legacy helper — PE now uses _build_ttm_np_lookup (TTM with quarterly
        de-cumulation) instead. This method is kept for reference and for
        callers that specifically need annual-only NP (e.g. alternative metrics).

        IMPORTANT: dedup must happen PER STOCK, not on the combined DataFrame.
        Doing drop_duplicates(subset=['end_date']) on the full DataFrame removes
        other stocks' rows for the same date.
        """
        lookup: Dict[str, float] = {}
        if len(income_df) == 0 or 'n_income' not in income_df.columns:
            return lookup

        df = income_df.copy()
        annual = df[df['end_date'].str.endswith('1231', na=False)]
        if annual.empty:
            return lookup

        for code in annual['ts_code'].unique():
            code_rows = annual[annual['ts_code'] == code].sort_values('end_date', ascending=False)
            code_rows = code_rows.drop_duplicates(subset=['end_date'], keep='first')
            if code_rows.empty:
                continue
            latest = code_rows.iloc[0]
            if pd.notna(latest.get('n_income')):
                lookup[code] = latest['n_income']
        return lookup

    def _build_bv_lookup(self, balancesheet_df: pd.DataFrame) -> Dict[str, float]:
        """Build book value lookup using latest ANNUAL report (Dec 31).

        Same per-stock dedup logic as _build_np_lookup.
        """
        lookup: Dict[str, float] = {}
        if len(balancesheet_df) == 0 or 'total_hldr_eqy_exc_min_int' not in balancesheet_df.columns:
            return lookup

        df = balancesheet_df.copy()
        annual = df[df['end_date'].str.endswith('1231', na=False)]
        if annual.empty:
            return lookup

        for code in annual['ts_code'].unique():
            code_rows = annual[annual['ts_code'] == code].sort_values('end_date', ascending=False)
            code_rows = code_rows.drop_duplicates(subset=['end_date'], keep='first')
            if code_rows.empty:
                continue
            latest = code_rows.iloc[0]
            if pd.notna(latest.get('total_hldr_eqy_exc_min_int')):
                lookup[code] = latest['total_hldr_eqy_exc_min_int']
        return lookup

    def _build_rev_lookup(self, income_df: pd.DataFrame) -> Dict[str, float]:
        """Build revenue lookup using latest ANNUAL report (Dec 31).

        Same per-stock dedup logic as _build_np_lookup.
        """
        lookup: Dict[str, float] = {}
        if len(income_df) == 0 or 'total_revenue' not in income_df.columns:
            return lookup

        df = income_df.copy()
        annual = df[df['end_date'].str.endswith('1231', na=False)]
        if annual.empty:
            return lookup

        for code in annual['ts_code'].unique():
            code_rows = annual[annual['ts_code'] == code].sort_values('end_date', ascending=False)
            code_rows = code_rows.drop_duplicates(subset=['end_date'], keep='first')
            if code_rows.empty:
                continue
            latest = code_rows.iloc[0]
            if pd.notna(latest.get('total_revenue')):
                lookup[code] = latest['total_revenue']
        return lookup

    @staticmethod
    def _build_ttm_np_lookup(
        inc_by_period: Dict[str, pd.DataFrame],
        weight_date: str,
    ) -> Dict[str, float]:
        """Build TTM (trailing 12 months) net profit lookup.

        Chinese GAAP reports income cumulatively within each fiscal year:
          Q1 (0331) = Jan–Mar, Q2 (0630) = Jan–Jun, Q3 (0930) = Jan–Sep,
          Q4 (1231) = Jan–Dec.

        To get single-quarter NP: cumulative(end) − cumulative(prev) within
        the same fiscal year.  Q1 is already single-quarter (fiscal reset).

        TTM = sum of last 4 single-quarter NPs ≤ weight_date.
        Requires up to 5 quarterly periods (Q−4 through Q) for de-cumulation.
        """
        lookup: Dict[str, float] = {}
        if not inc_by_period:
            return lookup

        all_qs = sorted(inc_by_period.keys())
        # Latest quarter ≤ weight_date
        candidates = [q for q in all_qs if q <= weight_date]
        if not candidates:
            return lookup
        latest_q = max(candidates)

        q_idx = all_qs.index(latest_q)
        start_idx = max(0, q_idx - 4)  # at most 5 periods (Q-4..Q)
        quarters = all_qs[start_idx:q_idx + 1]
        if len(quarters) < 2:
            return lookup

        # Collect income slices for the needed quarters
        slices = []
        for q in quarters:
            df_q = inc_by_period.get(q)
            if df_q is not None and len(df_q) > 0:
                sl = df_q[['ts_code', 'n_income']].copy()
                sl['_q'] = q
                slices.append(sl)

        if not slices:
            return lookup

        combined = pd.concat(slices, ignore_index=True)

        # Pivot: rows = stock, cols = quarter, values = cumulative n_income
        pivot = combined.pivot_table(
            index='ts_code', columns='_q', values='n_income', aggfunc='first'
        )

        # De-cumulate: single-quarter = cumulative(end) − cumulative(prev)
        # within the SAME fiscal year.  Q1 (first of fiscal year) stays as-is.
        cols = sorted(pivot.columns.tolist())
        sq = pivot.copy()
        for i in range(1, len(cols)):
            cur = cols[i]
            prev = cols[i - 1]
            if cur[:4] == prev[:4]:       # same fiscal year
                sq[cur] = pivot[cur] - pivot[prev]
            # else: new fiscal year → Q1, already single-quarter

        # TTM = sum of last 4 single-quarter columns
        ttm_cols = cols[-4:] if len(cols) >= 4 else cols
        ttm = sq[ttm_cols].sum(axis=1)

        for code, val in ttm.dropna().items():
            if val > 0:
                lookup[code] = float(val)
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
            # hk_fina_indicator returns values in 元 (not 万元 unlike daily_basic)
            pe = latest.get('pe_ttm')
            if pd.notna(pe) and pe != 0:
                net_profit_lookup[code] = mv / pe
            pb = latest.get('pb_ttm')
            if pd.notna(pb) and pb > 0:
                book_value_lookup[code] = mv / pb
            oi = latest.get('operate_income')
            if pd.notna(oi) and oi > 0:
                revenue_lookup[code] = oi  # operate_income is in 元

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

        windows = [('3Y', 3), ('5Y', 5), ('ALL', None)]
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

        # Debug: log sample sizes for all windows and metrics
        import logging
        _log = logging.getLogger(__name__)
        for metric_name, windows in result.percentiles.items():
            for win_name, pdata in windows.items():
                if pdata is not None:
                    n_val = pdata.n
                    status = 'OK' if n_val >= 5 else 'SPARSE'
                    _log.debug(
                        '[估值n值] %s %s | n=%d | status=%s | cur_val=%.4f',
                        metric_name, win_name, n_val, status,
                        getattr(result, f'current_{metric_name.lower().replace("_ttm", "")}') or 0
                    )

        # Insufficient data check: if PE_TTM 5Y has < 5 data points the
        # percentile is statistically meaningless — invalidate all valuation.
        pe_5y = result.percentiles.get('PE_TTM', {}).get('5Y')
        if pe_5y is not None and pe_5y.n < 5:
            result.current_pe = None
            result.current_pb = None
            result.current_ps = None
            result.current_roe = None
            result.percentiles = {}
            result.errors.append(
                f'PE_TTM 5Y sample too small (n={pe_5y.n}), '
                f'valuation data suppressed as unreliable'
            )

        return result
