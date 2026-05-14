# -*- coding: utf-8 -*-
"""Strategy backtest service.

Orchestrates per-strategy backtest runs for individual stocks,
saves results to DB, recomputes summaries, and provides per-strategy
summary queries for LLM tool consumption.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.config import get_config
from src.core.backtest_engine import BacktestEngine
from src.core.strategy_backtest_engine import StrategyBacktestEngine, STRATEGY_DISPLAY_NAMES
from src.core.strategy_signal import get_all_strategy_ids
from src.repositories.backtest_repo import BacktestRepository
from src.repositories.stock_repo import StockRepository
from src.storage import BacktestResult, BacktestSummary, DatabaseManager

logger = logging.getLogger(__name__)


class StrategyBacktestService:
    """Service layer for strategy-level backtesting."""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()
        self.repo = BacktestRepository(self.db)
        self.stock_repo = StockRepository(self.db)

    def run_for_stock(
        self,
        code: str,
        *,
        force: bool = False,
        eval_window_days: Optional[int] = None,
        strategy_ids: Optional[List[str]] = None,
        timeout_seconds: float = 120.0,
        fundamental_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Run strategy backtest for all strategies on one stock.

        Returns summary dict with per-strategy metrics.
        """
        config = get_config()
        if eval_window_days is None:
            eval_window_days = getattr(config, "strategy_backtest_eval_window_days", 30)
        engine_version = getattr(config, "backtest_engine_version", "v1")
        neutral_band_pct = float(getattr(config, "backtest_neutral_band_pct", 2.0))

        if strategy_ids is None:
            strategy_ids = get_all_strategy_ids()

        start_ts = time.time()
        engine = StrategyBacktestEngine(
            eval_window_days=eval_window_days,
            engine_version=engine_version,
            neutral_band_pct=neutral_band_pct,
        )

        # Fetch OHLCV data
        df = self._fetch_ohlcv(code)
        if df is None or df.empty or len(df) < 120:
            logger.warning("[StrategyBacktest] %s: insufficient OHLCV data (%d bars)", code, len(df) if df is not None else 0)
            return {"error": "insufficient_data", "bars": len(df) if df is not None else 0}

        all_results: List[BacktestResult] = []
        per_strategy: Dict[str, Dict[str, Any]] = {}

        for sid in strategy_ids:
            elapsed = time.time() - start_ts
            if elapsed > timeout_seconds:
                logger.warning("[StrategyBacktest] %s: timeout after %.1fs, remaining strategies skipped", code, elapsed)
                break

            try:
                results = engine.backtest_single_strategy(code, sid, df, fundamental_context=fundamental_context)
                all_results.extend(results)
                per_strategy[sid] = {
                    "signals": len(results),
                    "mode": self._get_mode(sid),
                }
                logger.info("[StrategyBacktest] %s %s: %d buy signals saved", code, sid, len(results))
            except Exception:
                logger.warning("[StrategyBacktest] %s %s: failed", code, sid, exc_info=True)
                per_strategy[sid] = {"error": True, "mode": self._get_mode(sid)}

        # Save results
        saved = 0
        if all_results:
            saved = self.repo.save_results_batch(all_results, replace_existing=force)

        # Recompute summaries per strategy
        for sid in strategy_ids:
            self._recompute_strategy_summary(code, sid, eval_window_days, engine_version)

        elapsed = time.time() - start_ts
        return {
            "code": code,
            "strategies_run": len(per_strategy),
            "total_signals": len(all_results),
            "saved": saved,
            "elapsed_s": round(elapsed, 2),
            "per_strategy": per_strategy,
        }

    def get_strategy_summary(
        self,
        code: str,
        strategy_id: str,
        *,
        eval_window_days: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """Get per-stock, per-strategy summary with computed fields."""
        config = get_config()
        engine_version = getattr(config, "backtest_engine_version", "v1")
        if eval_window_days is None:
            eval_window_days = getattr(config, "strategy_backtest_eval_window_days", 30)

        summary = self.repo.get_summary(
            scope="strategy",
            code=f"{code}:{strategy_id}",
            eval_window_days=eval_window_days,
            engine_version=engine_version,
        )
        if summary is None:
            return None

        result = self._summary_to_dict(summary)
        # Computed fields
        result["max_drawdown_pct"] = self._compute_max_drawdown_for_strategy(code, strategy_id, eval_window_days, engine_version)
        result["sharpe_ratio"] = self._compute_sharpe_for_strategy(code, strategy_id, eval_window_days, engine_version)
        result["mode"] = self._get_mode(strategy_id)
        return result

    def get_all_summaries_for_skill(
        self,
        strategy_id: str,
        *,
        eval_window_days: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Get strategy-scoped summaries for a specific skill across all stocks.

        Returns list of per-stock summary dicts, each containing code,
        win_rate_pct, avg_return_pct, total_evaluations, etc.
        """
        config = get_config()
        engine_version = getattr(config, "backtest_engine_version", "v1")
        if eval_window_days is None:
            eval_window_days = getattr(config, "strategy_backtest_eval_window_days", 30)

        with self.db.get_session() as session:
            from src.storage import BacktestSummary
            from sqlalchemy import select

            rows = session.execute(
                select(BacktestSummary).where(
                    BacktestSummary.scope == "strategy",
                    BacktestSummary.code.like(f"%:{strategy_id}"),
                    BacktestSummary.eval_window_days == eval_window_days,
                    BacktestSummary.engine_version == engine_version,
                )
            ).scalars().all()

        results: List[Dict[str, Any]] = []
        for s in rows:
            # code is "{stock_code}:{strategy_id}" — extract stock code
            code_part = s.code.rsplit(":", 1)[0] if ":" in s.code else s.code
            results.append({
                "code": code_part,
                "strategy_id": strategy_id,
                "win_rate_pct": s.win_rate_pct,
                "avg_return_pct": s.avg_simulated_return_pct or s.avg_stock_return_pct,
                "total_evaluations": s.total_evaluations or 0,
                "completed_count": s.completed_count or 0,
                "max_drawdown_pct": self._compute_max_drawdown_for_strategy(
                    code_part, strategy_id, eval_window_days, engine_version
                ),
            })

        return results

    def get_all_summaries(
        self,
        code: str,
        *,
        eval_window_days: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Get all strategy summaries for one stock.

        Returns list of per-strategy dicts designed for LLM tool output.
        """
        config = get_config()
        engine_version = getattr(config, "backtest_engine_version", "v1")
        if eval_window_days is None:
            eval_window_days = getattr(config, "strategy_backtest_eval_window_days", 30)

        results: List[Dict[str, Any]] = []
        for sid in get_all_strategy_ids():
            # Look up strategy-specific summary
            summary = self.repo.get_summary(
                scope="strategy",
                code=f"{code}:{sid}",
                eval_window_days=eval_window_days,
                engine_version=engine_version,
            )

            entry = {
                "id": sid,
                "name": STRATEGY_DISPLAY_NAMES.get(sid, sid),
                "mode": self._get_mode(sid),
            }

            if summary is not None:
                entry["win_rate_pct"] = summary.win_rate_pct
                entry["avg_return_pct"] = summary.avg_simulated_return_pct or summary.avg_stock_return_pct
                entry["total_evaluations"] = summary.total_evaluations
                entry["completed_count"] = summary.completed_count
                entry["direction_accuracy_pct"] = summary.direction_accuracy_pct
                entry["neutral_rate_pct"] = summary.neutral_rate_pct
                entry["stop_loss_trigger_rate"] = summary.stop_loss_trigger_rate
                entry["take_profit_trigger_rate"] = summary.take_profit_trigger_rate

                # Compute max_drawdown from individual results
                entry["max_drawdown_pct"] = self._compute_max_drawdown_for_strategy(code, sid, eval_window_days, engine_version)

                # Compute sharpe ratio
                entry["sharpe_ratio"] = self._compute_sharpe_for_strategy(code, sid, eval_window_days, engine_version)
            else:
                entry["win_rate_pct"] = None
                entry["avg_return_pct"] = None
                entry["total_evaluations"] = 0
                entry["completed_count"] = 0
                entry["max_drawdown_pct"] = None
                entry["sharpe_ratio"] = None

            if entry["mode"] == "partial":
                entry["note"] = "部分量化回测，未覆盖全部策略规则"
            else:
                entry["note"] = None

            results.append(entry)

        return results

    def _fetch_ohlcv(self, code: str) -> Optional[pd.DataFrame]:
        """Fetch full OHLCV history for a stock from the DB, enriched for ETFs."""
        with self.db.get_session() as session:
            from src.storage import StockDaily
            from sqlalchemy import select, desc

            rows = session.execute(
                select(StockDaily)
                .where(StockDaily.code == code)
                .order_by(StockDaily.date)
            ).scalars().all()

            if not rows:
                return None

            data = []
            for r in rows:
                data.append({
                    "date": r.date,
                    "open": float(r.open) if r.open is not None else None,
                    "high": float(r.high) if r.high is not None else None,
                    "low": float(r.low) if r.low is not None else None,
                    "close": float(r.close) if r.close is not None else None,
                    "volume": float(r.volume) if r.volume is not None else 0,
                    "amount": float(r.amount) if r.amount is not None else 0,
                })
            df = pd.DataFrame(data)

            # Enrich ETF volume with underlying index data
            from data_provider import DataFetcherManager
            if not hasattr(self, '_fetcher_mgr'):
                self._fetcher_mgr = DataFetcherManager()
            df = self._fetcher_mgr.enrich_etf_volume_with_index(df, code)

            return df

    def _recompute_strategy_summary(
        self,
        code: str,
        strategy_id: str,
        eval_window_days: int,
        engine_version: str,
    ) -> None:
        """Recompute and save summary for one strategy on one stock."""
        with self.db.get_session() as session:
            from src.storage import BacktestResult
            from sqlalchemy import select

            rows = session.execute(
                select(BacktestResult).where(
                    BacktestResult.code == code,
                    BacktestResult.strategy_id == strategy_id,
                    BacktestResult.eval_window_days == eval_window_days,
                    BacktestResult.engine_version == engine_version,
                )
            ).scalars().all()

        if not rows:
            return

        summary_dict = BacktestEngine.compute_summary(
            results=rows,
            scope="strategy",
            code=f"{code}:{strategy_id}",
            eval_window_days=eval_window_days,
            engine_version=engine_version,
        )

        # compute_summary returns advice_breakdown/diagnostics as dicts,
        # but BacktestSummary expects *_json Text columns — serialize them.
        import json
        if "advice_breakdown" in summary_dict:
            summary_dict["advice_breakdown_json"] = json.dumps(summary_dict.pop("advice_breakdown"))
        if "diagnostics" in summary_dict:
            summary_dict["diagnostics_json"] = json.dumps(summary_dict.pop("diagnostics"))

        summary = BacktestSummary(**summary_dict)
        self.repo.upsert_summary(summary)

    def _compute_max_drawdown_for_strategy(
        self, code: str, strategy_id: str, eval_window_days: int, engine_version: str
    ) -> Optional[float]:
        """Compute max drawdown from simulated returns for a strategy.

        Chains independent holding-period returns (each over eval_window_days)
        into a signal-level equity curve (as if each signal were traded
        sequentially) and computes peak-to-trough drawdown.

        Known limitation: multiple signals may overlap in calendar time; this
        sequential-chaining approximation is standard for strategy-level
        ranking and remains an acceptable simplification.
        """
        with self.db.get_session() as session:
            from src.storage import BacktestResult
            from sqlalchemy import select

            rows = session.execute(
                select(BacktestResult.simulated_return_pct)
                .where(
                    BacktestResult.code == code,
                    BacktestResult.strategy_id == strategy_id,
                    BacktestResult.eval_window_days == eval_window_days,
                    BacktestResult.engine_version == engine_version,
                    BacktestResult.simulated_return_pct.isnot(None),
                    BacktestResult.eval_status == "completed",
                )
            ).scalars().all()

        if not rows:
            return None

        returns = [float(r) for r in rows if r is not None]
        if len(returns) < 2:
            return None

        # Simple max drawdown approximation from cumulative returns
        cumulative = [1.0]
        for r in returns:
            cumulative.append(cumulative[-1] * (1 + r / 100))

        peak = cumulative[0]
        max_dd = 0.0
        for val in cumulative:
            if val > peak:
                peak = val
            dd = (peak - val) / peak * 100
            if dd > max_dd:
                max_dd = dd

        return round(max_dd, 2)

    def _compute_sharpe_for_strategy(
        self, code: str, strategy_id: str, eval_window_days: int, engine_version: str, risk_free_rate: float = 0.02
    ) -> Optional[float]:
        """Compute annualized Sharpe ratio from simulated holding-period returns.

        ``simulated_return_pct`` represents a return over ``eval_window_days``
        trading days (not a daily return), so we must adjust:
        - the risk-free rate to match the holding period (r_f * H / 252), and
        - the annualization factor to sqrt(252 / H) instead of sqrt(252).

        Known limitation: signals may overlap in calendar time. The Sharpe
        ratio treats them as independent observations, which is an accepted
        approximation for strategy-level ranking.
        """
        with self.db.get_session() as session:
            from src.storage import BacktestResult
            from sqlalchemy import select

            rows = session.execute(
                select(BacktestResult.simulated_return_pct)
                .where(
                    BacktestResult.code == code,
                    BacktestResult.strategy_id == strategy_id,
                    BacktestResult.eval_window_days == eval_window_days,
                    BacktestResult.engine_version == engine_version,
                    BacktestResult.simulated_return_pct.isnot(None),
                    BacktestResult.eval_status == "completed",
                )
            ).scalars().all()

        returns = [float(r) for r in rows if r is not None]
        if len(returns) < 3:
            return None

        ret_array = np.array(returns) / 100
        hp_risk_free = risk_free_rate * eval_window_days / 252
        excess = ret_array - hp_risk_free
        if excess.std() == 0:
            return None

        sharpe = np.sqrt(252 / eval_window_days) * excess.mean() / excess.std()
        return round(sharpe, 2)

    def _summary_to_dict(self, summary: BacktestSummary) -> Dict[str, Any]:
        return {
            "scope": summary.scope,
            "code": summary.code,
            "eval_window_days": summary.eval_window_days,
            "engine_version": summary.engine_version,
            "total_evaluations": summary.total_evaluations or 0,
            "completed_count": summary.completed_count or 0,
            "win_rate_pct": summary.win_rate_pct,
            "avg_return_pct": summary.avg_simulated_return_pct or summary.avg_stock_return_pct,
            "neutral_rate_pct": summary.neutral_rate_pct,
            "direction_accuracy_pct": summary.direction_accuracy_pct,
            "stop_loss_trigger_rate": summary.stop_loss_trigger_rate,
            "take_profit_trigger_rate": summary.take_profit_trigger_rate,
            "computed_at": summary.computed_at.isoformat() if summary.computed_at else None,
        }

    @staticmethod
    def _get_mode(strategy_id: str) -> str:
        from src.core.strategy_signal import get_extractor
        ext = get_extractor(strategy_id)
        return ext.mode if ext else "unknown"
