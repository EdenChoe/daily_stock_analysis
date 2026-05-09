#!/usr/bin/env python3
"""
ETF 估值流水线性能基准测试。

对指定 ETF（默认 510300 沪深300ETF）执行完整的估值计算流水线，
分解并输出各阶段耗时，用于识别性能瓶颈。

运行方式:
    cd <project_root>
    python debug/bench_valuation.py

输出示例:
    Phase 1 (weights):           0.6s | API:   1
    Phase 2 (daily_basic):      11.0s | API:  32
    Phase 3 (income_vip):        1.8s | API:   1
    Phase 4 (balancesheet_vip):  2.3s | API:   1
    Phase 5 (hk_fina):           0.0s
    Phase 6 (calculation):       4.5s
    TOTAL                        20.7s | API:  35

环境变量:
    TUSHARE_TOKEN       Tushare API token（必填）
    ETF_VALUATION_TIMEOUT_SECONDS  估值超时（默认 300s）
"""

import time
import logging
import os
import sys

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s - %(levelname)s - %(message)s",
    force=True,
)
for name in ["data_provider.base", "data_provider.tushare_fetcher"]:
    logging.getLogger(name).setLevel(logging.INFO)

os.environ["ETF_VALUATION_TIMEOUT_SECONDS"] = "300"

from src.config import get_config
from data_provider.tushare_fetcher import TushareFetcher
from src.services.etf_valuation_cache import EtfValuationCache
from src.services.etf_valuation_service import EtfValuationService
import pandas as pd

config = get_config()
tushare = TushareFetcher()

# ── 可配置参数 ────────────────────────────────────────────────
ETF_CODE = "510300"        # 目标 ETF 代码（510300=沪深300ETF）
MIN_COVERAGE = 50.0        # 指数权重覆盖率阈值（%）
MAX_WORKERS = 8            # daily_basic 并发线程数
# ──────────────────────────────────────────────────────────────


def main():
    if not tushare.is_available():
        print("No Tushare token")
        sys.exit(1)

    # 解析 ETF → 标的指数
    ts_code = f"{ETF_CODE}.SH"
    resolved = tushare.resolve_etf_index(ts_code)
    if not resolved:
        print(f"Cannot resolve {ETF_CODE}")
        sys.exit(1)
    idx_code, idx_name, etf_type = resolved
    print(f"ETF {ETF_CODE} -> Index: {idx_code} ({idx_name})")

    cache = EtfValuationCache()

    # ── Phase 1: 指数权重 ─────────────────────────────────────
    print("\n" + "=" * 60)
    print("Phase 1: Index Weights")
    print("=" * 60)
    t_p1 = time.time()
    weights_df = tushare.get_index_weights(idx_code)
    t_p1 = time.time() - t_p1
    n_stocks = weights_df["ts_code"].nunique()
    n_dates = weights_df["trade_date"].nunique()
    a_codes = [c for c in sorted(weights_df["ts_code"].unique()) if not c.endswith(".HK")]
    hk_codes = [c for c in sorted(weights_df["ts_code"].unique()) if c.endswith(".HK")]
    print(f"Weights: {len(weights_df)} rows, {n_stocks} stocks, {n_dates} dates")
    print(f"A-share: {len(a_codes)}, HK: {len(hk_codes)}")
    print(f">>> Phase 1: {t_p1:.1f}s")

    # 确定数据日期范围
    weight_dates = sorted(weights_df["trade_date"].unique())
    date_max = max(weight_dates)
    date_min = str(int(weight_dates[0][:4]) - 5) + weight_dates[0][4:]
    print(f"Date range: {date_min} ~ {date_max}")

    fetch_codes = a_codes + hk_codes

    # ── Phase 2: daily_basic（per-stock + 增量缓存）───────────
    print("\n" + "=" * 60)
    print("Phase 2: daily_basic (per-stock)")
    print("=" * 60)
    t_p2 = time.time()
    cached_dfs = []
    missing = []
    for code in fetch_codes:
        need_fetch, fs, fe = cache.daily_basic_missing_range(code, date_min, date_max)
        if need_fetch:
            missing.append((code, fs, fe))
        else:
            c = cache.load_stock_cache("daily_basic", code)
            if c and c.get("records"):
                df_c = pd.DataFrame(c["records"])
                df_c = df_c[(df_c["trade_date"] >= date_min) & (df_c["trade_date"] <= date_max)]
                if len(df_c) > 0:
                    cached_dfs.append(df_c)

    print(f"Cache hit: {len(cached_dfs)}/{len(fetch_codes)}, need fetch: {len(missing)}")

    n_api_db = 0
    if missing:
        batch_start = min(s for _, s, _ in missing)
        batch_end = max(e for _, _, e in missing)
        missing_codes = [c for c, _, _ in missing]
        n_api_db = len(missing_codes)
        tf0 = time.time()
        fetched = tushare.batch_get_stock_daily_basic(
            missing_codes, batch_start, batch_end, max_workers=MAX_WORKERS
        )
        tf1 = time.time() - tf0
        print(f"Fetched {len(fetched)} rows ({n_api_db} API calls) in {tf1:.1f}s")
        for code in missing_codes:
            subset = fetched[fetched["ts_code"] == code] if len(fetched) > 0 else pd.DataFrame()
            if len(subset) > 0:
                cache.merge_daily_basic_cache(code, subset)
        if len(fetched) > 0:
            cached_dfs.append(fetched)

    daily_basic_df = pd.concat(cached_dfs, ignore_index=True) if cached_dfs else pd.DataFrame()
    t_p2 = time.time() - t_p2
    print(f"daily_basic: {len(daily_basic_df)} total rows")
    print(f">>> Phase 2: {t_p2:.1f}s (API calls: {n_api_db})")

    # ── Phase 3: income_vip（全市场批量）───────────────────────
    print("\n" + "=" * 60)
    print("Phase 3: income_vip (bulk)")
    print("=" * 60)
    t_p3 = time.time()
    start_year = int(date_min[:4]) - 1
    end_year = int(date_max[:4])
    all_periods = [f"{y}1231" for y in range(start_year, end_year + 1)]
    print(f"Periods needed: {all_periods}")

    sample_code = a_codes[0] if a_codes else None
    n_api_inc = 0
    if sample_code:
        sample = cache.load_stock_cache("income", sample_code)
        cached_set = set()
        if sample and sample.get("records"):
            for r in sample["records"]:
                ed = r.get("end_date", "")
                if ed.endswith("1231"):
                    cached_set.add(ed)
        missing_periods = [p for p in all_periods if p not in cached_set]
        n_api_inc = len(missing_periods)

        if missing_periods:
            print(f"Fetching {len(missing_periods)} periods: {missing_periods}")
            tf0 = time.time()
            fetched = tushare.fetch_income_vip_for_periods(missing_periods)
            tf1 = time.time() - tf0
            print(f"income_vip: {len(fetched)} total rows in {tf1:.1f}s")
            if len(fetched) > 0:
                for code in a_codes:
                    subset = fetched[fetched["ts_code"] == code]
                    if len(subset) > 0:
                        cache.merge_finance_cache(code, "income", subset)
        else:
            print("All periods cached")

    # 从 per-stock 缓存加载
    cached_income = []
    for code in a_codes:
        entry = cache.load_stock_cache("income", code)
        if entry and entry.get("records"):
            df_c = pd.DataFrame(entry["records"])
            df_c = df_c[(df_c["end_date"] >= date_min) & (df_c["end_date"] <= date_max)]
            if len(df_c) > 0:
                cached_income.append(df_c)
    income_df = pd.concat(cached_income, ignore_index=True) if cached_income else pd.DataFrame()
    t_p3 = time.time() - t_p3
    print(f"income: {len(income_df)} rows")
    print(f">>> Phase 3: {t_p3:.1f}s (API calls: {n_api_inc})")

    # ── Phase 4: balancesheet_vip（全市场批量）─────────────────
    print("\n" + "=" * 60)
    print("Phase 4: balancesheet_vip (bulk)")
    print("=" * 60)
    t_p4 = time.time()
    n_api_bs = 0
    if sample_code:
        sample = cache.load_stock_cache("balancesheet", sample_code)
        cached_set = set()
        if sample and sample.get("records"):
            for r in sample["records"]:
                ed = r.get("end_date", "")
                if ed.endswith("1231"):
                    cached_set.add(ed)
        missing_periods_bs = [p for p in all_periods if p not in cached_set]
        n_api_bs = len(missing_periods_bs)

        if missing_periods_bs:
            print(f"Fetching {len(missing_periods_bs)} periods: {missing_periods_bs}")
            tf0 = time.time()
            fetched = tushare.fetch_balancesheet_vip_for_periods(missing_periods_bs)
            tf1 = time.time() - tf0
            print(f"balancesheet_vip: {len(fetched)} total rows in {tf1:.1f}s")
            if len(fetched) > 0:
                for code in a_codes:
                    subset = fetched[fetched["ts_code"] == code]
                    if len(subset) > 0:
                        cache.merge_finance_cache(code, "balancesheet", subset)
        else:
            print("All periods cached")

    cached_bs = []
    for code in a_codes:
        entry = cache.load_stock_cache("balancesheet", code)
        if entry and entry.get("records"):
            df_c = pd.DataFrame(entry["records"])
            df_c = df_c[(df_c["end_date"] >= date_min) & (df_c["end_date"] <= date_max)]
            if len(df_c) > 0:
                cached_bs.append(df_c)
    balancesheet_df = pd.concat(cached_bs, ignore_index=True) if cached_bs else pd.DataFrame()
    t_p4 = time.time() - t_p4
    print(f"balancesheet: {len(balancesheet_df)} rows")
    print(f">>> Phase 4: {t_p4:.1f}s (API calls: {n_api_bs})")

    # ── Phase 5: hk_fina_indicator ─────────────────────────────
    print("\n" + "=" * 60)
    print("Phase 5: hk_fina_indicator")
    print("=" * 60)
    t_p5 = time.time()
    hk_fina_df = pd.DataFrame()
    if hk_codes:
        hk_fina_df = tushare.batch_get_stock_hk_fina_indicator(hk_codes, max_workers=6)
    t_p5 = time.time() - t_p5
    print(f"hk_fina: {len(hk_fina_df)} rows, {len(hk_codes)} HK stocks")
    print(f">>> Phase 5: {t_p5:.1f}s")

    # ── Phase 6: 估值计算 ─────────────────────────────────────
    print("\n" + "=" * 60)
    print("Phase 6: Valuation Calculation")
    print("=" * 60)
    t_p6 = time.time()
    service = EtfValuationService(min_coverage=MIN_COVERAGE)
    result = service.calculate(
        weights_df=weights_df,
        daily_basic_df=daily_basic_df,
        income_df=income_df,
        balancesheet_df=balancesheet_df,
        hk_fina_df=hk_fina_df if len(hk_fina_df) > 0 else None,
        roe_df=None,
    )
    t_p6 = time.time() - t_p6
    print(f"PE={result.current_pe}, PB={result.current_pb}, PS={result.current_ps}")
    print(f"N A-stocks: {result.n_a_stocks}, N HK-stocks: {result.n_hk_stocks}")
    print(f"Errors: {result.errors}")
    print(f">>> Phase 6: {t_p6:.1f}s")

    # ── 汇总 ──────────────────────────────────────────────────
    total = t_p1 + t_p2 + t_p3 + t_p4 + t_p5 + t_p6
    total_api = n_api_db + n_api_inc + n_api_bs
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"  {'Phase':<30} {'Time':>7}  {'API':>5}")
    print(f"  {'─'*30} {'─'*7}  {'─'*5}")
    print(f"  {'1. Index Weights':<30} {t_p1:>6.1f}s")
    print(f"  {'2. daily_basic (per-stock)':<30} {t_p2:>6.1f}s  {n_api_db:>5}")
    print(f"  {'3. income_vip (bulk)':<30} {t_p3:>6.1f}s  {n_api_inc:>5}")
    print(f"  {'4. balancesheet_vip (bulk)':<30} {t_p4:>6.1f}s  {n_api_bs:>5}")
    print(f"  {'5. hk_fina_indicator':<30} {t_p5:>6.1f}s")
    print(f"  {'6. Calculation':<30} {t_p6:>6.1f}s")
    print(f"  {'─'*30} {'─'*7}  {'─'*5}")
    print(f"  {'TOTAL':<30} {total:>6.1f}s  {total_api:>5}")
    print(f"\n  Stocks: {n_stocks} constituents ({len(a_codes)} A + {len(hk_codes)} HK)")
    print(f"  Result: PE={result.current_pe}, PB={result.current_pb}, PS={result.current_ps}")


if __name__ == "__main__":
    main()
