# -*- coding: utf-8 -*-
"""Debug script: ETF valuation + strategy backtest, end-to-end.

Usage:
  python debug/debug_valuation.py              # default: 588790
  python debug/debug_valuation.py 159262       # custom ETF code
  python debug/debug_valuation.py 159262 --force-refetch  # skip stock cache

This bypasses the full main.py pipeline (no LLM, no agent) and runs
only the valuation calculation + strategy backtest logic for fast iteration.
"""

import argparse
import logging
import sys
import time
from pathlib import Path

import pandas as pd

# Ensure src is on path
sys.path.insert(0, str(Path(__file__).parent.parent))  # project root

logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("debug_valuation")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("code", nargs="?", default="588790", help="ETF code, default 588790")
    parser.add_argument("--force-refetch", action="store_true", help="Skip stock cache for daily_basic")
    parser.add_argument("--eval-window", type=int, default=30, help="Backtest eval window days")
    args = parser.parse_args()

    code = args.code
    print(f"\n{'='*80}")
    print(f"  DEBUG: ETF Valuation + Strategy Backtest for {code}")
    print(f"{'='*80}\n")

    # ── Step 0: Init DB + fetcher ──
    from src.config import get_config
    config = get_config()

    from src.storage import get_db
    db = get_db()

    from data_provider import DataFetcherManager
    fetcher = DataFetcherManager()

    # ── Step 1: Ensure OHLCV history in DB ──
    logger.info("="*60)
    logger.info("Step 1: Fetch OHLCV history (720 days)")
    logger.info("="*60)
    from datetime import date, timedelta

    target_date = date.today()
    start_date = target_date - timedelta(days=720 * 2)

    existing = db.get_data_range(code, start_date, target_date)
    if existing and len(existing) >= 600:
        logger.info(f"  DB has {len(existing)} bars, sufficient")
    else:
        logger.info(f"  DB has {len(existing) if existing else 0} bars, fetching fresh data...")
        try:
            df_hist, source = fetcher.get_daily_data(code, days=720)
            if df_hist is not None and not df_hist.empty:
                db.save_daily_data(df_hist, code, source)
                logger.info(f"  Saved {len(df_hist)} bars from {source}")
        except Exception as e:
            logger.warning(f"  Fetch failed: {e}")

    # Re-read from DB
    with db.get_session() as session:
        from src.storage import StockDaily
        from sqlalchemy import select
        rows = session.execute(
            select(StockDaily).where(StockDaily.code == code).order_by(StockDaily.date)
        ).scalars().all()

    if not rows:
        logger.error("No OHLCV data in DB, aborting")
        return

    ohlcv_data = []
    for r in rows:
        ohlcv_data.append({
            'date': r.date,
            'open': float(r.open) if r.open else None,
            'high': float(r.high) if r.high else None,
            'low': float(r.low) if r.low else None,
            'close': float(r.close) if r.close else None,
            'volume': float(r.volume) if r.volume else 0,
            'amount': float(r.amount) if r.amount else 0,
        })
    df_ohlcv = pd.DataFrame(ohlcv_data)
    logger.info(f"  Loaded {len(df_ohlcv)} bars: {df_ohlcv['date'].min()} ~ {df_ohlcv['date'].max()}")

    # ── Step 2: ETF Valuation ──
    logger.info("\n" + "="*60)
    logger.info("Step 2: ETF Valuation Calculation")
    logger.info("="*60)

    from data_provider.base import normalize_stock_code, _is_etf_code
    from src.services.etf_valuation_service import EtfValuationService

    etf_valuation = None
    if _is_etf_code(code):
        # Resolve ETF → index
        tushare_fetcher = None
        for f in fetcher._fetchers:
            if hasattr(f, 'resolve_etf_index') and f.is_available():
                tushare_fetcher = f
                break

        if tushare_fetcher:
            ts_code = tushare_fetcher._convert_stock_code(code)
            resolved = tushare_fetcher.resolve_etf_index(ts_code)
            if resolved:
                index_code, index_name, etf_type = resolved
                logger.info(f"  ETF {code} → Index {index_code} ({index_name})")

                # Fetch index weights
                weights_df = tushare_fetcher.get_index_weights(index_code)
                is_portfolio_fallback = False
                if weights_df is None or len(weights_df) == 0:
                    logger.info(f"  index_weight empty, trying fund_portfolio fallback...")
                    weights_df = tushare_fetcher.get_etf_portfolio_weights(ts_code)
                    is_portfolio_fallback = True

                if weights_df is not None and len(weights_df) > 0:
                    logger.info(f"  Weights: {len(weights_df)} rows, {weights_df['trade_date'].nunique()} dates, {weights_df['ts_code'].nunique()} stocks")

                    # Fetch constituent data
                    from src.services.etf_valuation_cache import EtfValuationCache
                    cache = EtfValuationCache()

                    weight_dates = sorted(weights_df['trade_date'].unique())
                    date_max = max(weight_dates)
                    date_min = str(int(weight_dates[0][:4]) - 5) + weight_dates[0][4:]

                    all_stocks = sorted(weights_df['ts_code'].unique())
                    a_codes = [c for c in all_stocks if not c.endswith('.HK')]
                    hk_codes = [c for c in all_stocks if c.endswith('.HK')]
                    fetch_codes = a_codes + hk_codes

                    logger.info(f"  Constituents: {len(all_stocks)} total, {len(a_codes)} A-share, {len(hk_codes)} HK")

                    # daily_basic
                    max_workers = getattr(config, 'etf_valuation_max_workers', 8)
                    cached_dfs = []
                    missing = []
                    for sc in fetch_codes:
                        need, fs, fe = cache.daily_basic_missing_range(sc, date_min, date_max)
                        if need:
                            missing.append((sc, fs, fe))
                        else:
                            c = cache.load_stock_cache('daily_basic', sc)
                            if c and c.get('records'):
                                d = pd.DataFrame(c['records'])
                                d = d[(d['trade_date'] >= date_min) & (d['trade_date'] <= date_max)]
                                if len(d) > 0:
                                    cached_dfs.append(d)

                    logger.info(f"  daily_basic cache hit: {len(cached_dfs)}/{len(fetch_codes)}, need fetch: {len(missing)}")

                    if missing:
                        batch_start = min(s for _, s, _ in missing)
                        batch_end = max(e for _, _, e in missing)
                        missing_codes = [c for c, _, _ in missing]
                        logger.info(f"  Fetching daily_basic for {len(missing_codes)} stocks: {batch_start} ~ {batch_end}")
                        fetched = tushare_fetcher.batch_get_stock_daily_basic(missing_codes, batch_start, batch_end, max_workers=max_workers)
                        for sc in missing_codes:
                            subset = fetched[fetched['ts_code'] == sc] if len(fetched) > 0 else pd.DataFrame()
                            if len(subset) > 0:
                                cache.merge_daily_basic_cache(sc, subset)
                        if len(fetched) > 0:
                            cached_dfs.append(fetched)

                    daily_basic_df = pd.concat(cached_dfs, ignore_index=True) if cached_dfs else pd.DataFrame()
                    logger.info(f"  daily_basic: {len(daily_basic_df)} rows")

                    # income via VIP (全市场批量)
                    income_df = pd.DataFrame()
                    if a_codes:
                        start_year = int(date_min[:4]) - 1
                        end_year = int(date_max[:4])
                        periods = [f'{y}1231' for y in range(start_year, end_year + 1)]
                        logger.info(f"  Fetching income_vip for {len(periods)} periods → {len(a_codes)} stocks")
                        all_income = tushare_fetcher.fetch_income_vip_for_periods(periods)
                        income_df = all_income[all_income['ts_code'].isin(a_codes)] if len(all_income) > 0 else pd.DataFrame()
                        logger.info(f"  income: {len(income_df)} rows (from {len(all_income)} total)")

                    # balancesheet via VIP (全市场批量)
                    balancesheet_df = pd.DataFrame()
                    if a_codes:
                        start_year = int(date_min[:4]) - 1
                        end_year = int(date_max[:4])
                        periods = [f'{y}1231' for y in range(start_year, end_year + 1)]
                        logger.info(f"  Fetching balancesheet_vip for {len(periods)} periods → {len(a_codes)} stocks")
                        all_bs = tushare_fetcher.fetch_balancesheet_vip_for_periods(periods)
                        balancesheet_df = all_bs[all_bs['ts_code'].isin(a_codes)] if len(all_bs) > 0 else pd.DataFrame()
                        logger.info(f"  balancesheet: {len(balancesheet_df)} rows (from {len(all_bs)} total)")

                    # hk_fina_indicator
                    hk_fina_df = pd.DataFrame()
                    if hk_codes:
                        logger.info(f"  Fetching hk_fina_indicator for {len(hk_codes)} HK stocks...")
                        hk_fina_df = tushare_fetcher.batch_get_stock_hk_fina_indicator(hk_codes, max_workers=min(max_workers, 6))
                        logger.info(f"  hk_fina: {len(hk_fina_df)} rows")

                    # Calculate
                    service = EtfValuationService(
                        min_coverage=float(getattr(config, 'etf_valuation_coverage_threshold', 50.0)),
                    )
                    start = time.time()
                    result = service.calculate(
                        weights_df=weights_df,
                        daily_basic_df=daily_basic_df,
                        income_df=income_df,
                        balancesheet_df=balancesheet_df,
                        hk_fina_df=hk_fina_df if len(hk_fina_df) > 0 else None,
                        roe_df=None,
                    )
                    result.index_code = index_code
                    result.index_name = index_name
                    elapsed = time.time() - start

                    etf_valuation = {
                        'status': 'ok',
                        'valuation': result.to_dict(),
                    }

                    logger.info(f"  Valuation done: PE={result.current_pe}, PB={result.current_pb}, PS={result.current_ps}, elapsed={elapsed:.1f}s")
                else:
                    logger.warning("  No weight data available")
            else:
                logger.warning(f"  Cannot resolve ETF {code} to index")
        else:
            logger.warning("  No Tushare fetcher available")
    else:
        logger.info(f"  {code} is not an ETF, skipping valuation")

    # ── Step 3: Strategy Backtest ──
    logger.info("\n" + "="*60)
    logger.info("Step 3: Strategy Backtest")
    logger.info("="*60)

    from src.core.strategy_backtest_engine import StrategyBacktestEngine
    from src.core.strategy_signal import get_all_strategy_ids, STRATEGY_DISPLAY_NAMES

    fundamental_context = None
    if etf_valuation:
        fundamental_context = {'etf_valuation': etf_valuation}

    engine = StrategyBacktestEngine(
        eval_window_days=args.eval_window,
        engine_version="v1",
        neutral_band_pct=2.0,
    )

    results = engine.backtest_all_strategies(code, df_ohlcv)

    # Summary
    print(f"\n{'='*80}")
    print(f"  BACKTEST SUMMARY: {code}")
    print(f"{'='*80}")
    print(f"{'Strategy':<18} {'Mode':<8} {'Signals':>8} {'Buy':>6} {'Completed':>10} {'WinRate':>8} {'AvgRet':>8} {'MaxDD':>8}")
    print(f"{'-'*80}")

    for sid in get_all_strategy_ids():
        res = results.get(sid, [])
        buy = [r for r in res if r.operation_advice == "买入"]
        completed = [r for r in res if r.eval_status == "completed"]
        wins = [r for r in completed if r.outcome == "win"]
        losses = [r for r in completed if r.outcome == "loss"]

        wr = f"{len(wins)/(len(wins)+len(losses))*100:.1f}%" if (len(wins)+len(losses)) > 0 else "N/A"
        avg_rets = [r.simulated_return_pct for r in completed if r.simulated_return_pct is not None]
        avg_ret = f"{sum(avg_rets)/len(avg_rets):+.2f}%" if avg_rets else "N/A"

        # Max drawdown
        cum = [1.0]
        for r in completed:
            ret = r.simulated_return_pct
            if ret is not None:
                cum.append(cum[-1] * (1 + ret/100))
        peak = cum[0]
        max_dd = 0.0
        for v in cum:
            if v > peak: peak = v
            dd = (peak - v) / peak * 100
            if dd > max_dd: max_dd = dd
        max_dd_s = f"{max_dd:.1f}%" if max_dd > 0 else "N/A"

        mode = "full" if sid in ["bull_trend", "ma_golden_cross", "volume_breakout", "shrink_pullback", "bottom_volume", "one_yang_three_yin", "etf_valuation"] else "partial"
        dname = STRATEGY_DISPLAY_NAMES.get(sid, sid)

        print(f"{dname:<16} {mode:<8} {len(res):>8} {len(buy):>6} {len(completed):>10} {wr:>8} {avg_ret:>8} {max_dd_s:>8}")

    # ── Step 4: Write Debug Report ──
    print(f"\n{'='*80}")
    print("  Step 4: Writing Debug Report")
    print(f"="*80)

    from src.core.debug_report import DebugReportBuilder
    builder = DebugReportBuilder()

    if etf_valuation:
        builder.add_valuation(code, code, etf_valuation)

    for sid in get_all_strategy_ids():
        res = results.get(sid, [])
        signals_data = []
        for r in res:
            signals_data.append({
                'signal_date': str(r.analysis_date),
                'signal_type': 'buy' if r.operation_advice == "买入" else 'hold',
                'entry_price': r.start_price,
                'confidence': 0.0,
                'metadata': {},
            })

        backtest_data = []
        for r in res:
            backtest_data.append({
                'analysis_date': str(r.analysis_date),
                'eval_status': r.eval_status,
                'outcome': r.outcome,
                'simulated_return_pct': r.simulated_return_pct,
                'first_hit': r.first_hit,
                'first_hit_trading_days': r.first_hit_trading_days,
            })

        # Get summary from DB
        from src.services.strategy_backtest_service import StrategyBacktestService
        svc = StrategyBacktestService()
        summary = svc.get_strategy_summary(code, sid, eval_window_days=args.eval_window)

        builder.add_strategy_result(
            code=code,
            strategy_id=sid,
            display_name=STRATEGY_DISPLAY_NAMES.get(sid, sid),
            mode="full" if sid in ["bull_trend", "ma_golden_cross", "volume_breakout", "shrink_pullback", "bottom_volume", "one_yang_three_yin", "etf_valuation"] else "partial",
            signals=signals_data,
            backtest_results=backtest_data,
            summary=summary,
        )

    report_path = builder.write()
    print(f"  Report: {report_path}")


if __name__ == "__main__":
    main()
