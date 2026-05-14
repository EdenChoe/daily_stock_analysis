# -*- coding: utf-8 -*-
"""Strategy-level backtest engine.

Applies strategy signal rules to historical OHLCV bars, then evaluates each
generated buy signal against forward price bars using the existing
``BacktestEngine.evaluate_single``.

Signal cooldown deduplication:
After a buy signal, subsequent buy signals within ``signal_cooldown_days``
trading days are suppressed. This prevents overlapping position entries,
which would inflate signal count and correlate returns. The default cooldown
equals ``eval_window_days`` (30 trading days by default), modeling the
assumption that you hold for the entire evaluation window. Set to 0 to
restore the old behavior of evaluating every signal independently.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional

import pandas as pd

from src.core.backtest_engine import BacktestEngine, EvaluationConfig
from src.core.strategy_signal import (
    SignalResult,
    get_extractor,
    get_all_strategy_ids,
    STRATEGY_DISPLAY_NAMES,
)
from src.core.indicators import compute_all_indicators
from src.storage import BacktestResult

logger = logging.getLogger(__name__)

# Map signal_type to synthetic operation_advice for BacktestEngine
_SIGNAL_TO_ADVICE = {
    "buy": "买入",
    "sell": "卖出",
    "no_signal": "观望",
}


class StrategyBacktestEngine:
    """Run per-strategy signal backtests on a stock's OHLCV history."""

    def __init__(self, eval_window_days: int = 30, engine_version: str = "v1", neutral_band_pct: float = 2.0, signal_cooldown_days: Optional[int] = None):
        self.eval_window_days = eval_window_days
        self.signal_cooldown_days = signal_cooldown_days if signal_cooldown_days is not None else eval_window_days
        self.engine_version = engine_version
        self.config = EvaluationConfig(
            eval_window_days=eval_window_days,
            neutral_band_pct=neutral_band_pct,
            engine_version=engine_version,
        )

    def backtest_single_strategy(
        self,
        code: str,
        strategy_id: str,
        df: pd.DataFrame,
        fundamental_context: Optional[Dict[str, Any]] = None,
    ) -> List[BacktestResult]:
        """Backtest one strategy on one stock's OHLCV data.

        Args:
            code: stock code (e.g., "600519")
            strategy_id: e.g., "bull_trend"
            df: OHLCV DataFrame with 'date', 'open', 'high', 'low', 'close', 'volume'
            fundamental_context: optional fundamental/valuation data for strategies that need it

        Returns:
            List of BacktestResult instances (one per signal).
        """
        extractor = get_extractor(strategy_id)
        if extractor is None:
            logger.warning("[StrategyBacktest] Unknown strategy: %s", strategy_id)
            return []

        # Enrich DataFrame with all indicators
        df = compute_all_indicators(df)

        # Extract signals (context-aware strategies use fundamental_context)
        signals = extractor.extract_signals(df, context=fundamental_context)
        buy_signals = [s for s in signals if s.signal_type == "buy"]

        # ── Signal cooldown deduplication ──
        # After a buy signal, skip subsequent buy signals for signal_cooldown_days
        # trading days. This prevents correlated returns from overlapping positions.
        if self.signal_cooldown_days > 0 and buy_signals:
            filtered = [buy_signals[0]]
            for sig in buy_signals[1:]:
                last_date = filtered[-1].signal_date
                gap = (sig.signal_date - last_date).days
                trading_days_gap = gap * 5 / 7
                if trading_days_gap >= self.signal_cooldown_days:
                    filtered.append(sig)
            if len(filtered) < len(buy_signals):
                logger.info(
                    "[StrategyBacktest] %s %s: %d buy signals after cooldown dedup (cooldown=%d trading days)",
                    code, strategy_id, len(filtered), self.signal_cooldown_days,
                )
            buy_signals = filtered

        logger.info(
            "[StrategyBacktest] %s %s: %d signals (%d buy) mode=%s",
            code, strategy_id, len(signals), len(buy_signals), extractor.mode,
        )

        # ── DEBUG: Print strategy signal details ──
        self._print_strategy_signals(code, strategy_id, signals, buy_signals, df)

        results: List[BacktestResult] = []

        for sig in buy_signals:
            evaluation = self._evaluate_signal(code, sig, df)
            if evaluation is None:
                continue

            result = BacktestResult(
                analysis_history_id=None,  # strategy backtest: no link to analysis_history
                code=code,
                analysis_date=sig.signal_date,
                eval_window_days=self.eval_window_days,
                engine_version=self.engine_version,
                strategy_id=strategy_id,
                eval_status=evaluation.get("eval_status", "error"),
                evaluated_at=None,
                operation_advice=_SIGNAL_TO_ADVICE.get(sig.signal_type, sig.signal_type),
                position_recommendation=evaluation.get("position_recommendation"),
                start_price=evaluation.get("start_price"),
                end_close=evaluation.get("end_close"),
                max_high=evaluation.get("max_high"),
                min_low=evaluation.get("min_low"),
                stock_return_pct=evaluation.get("stock_return_pct"),
                direction_expected=evaluation.get("direction_expected"),
                direction_correct=evaluation.get("direction_correct"),
                outcome=evaluation.get("outcome"),
                stop_loss=evaluation.get("stop_loss"),
                take_profit=evaluation.get("take_profit"),
                hit_stop_loss=evaluation.get("hit_stop_loss"),
                hit_take_profit=evaluation.get("hit_take_profit"),
                first_hit=evaluation.get("first_hit"),
                first_hit_date=evaluation.get("first_hit_date"),
                first_hit_trading_days=evaluation.get("first_hit_trading_days"),
                simulated_entry_price=evaluation.get("simulated_entry_price"),
                simulated_exit_price=evaluation.get("simulated_exit_price"),
                simulated_exit_reason=evaluation.get("simulated_exit_reason"),
                simulated_return_pct=evaluation.get("simulated_return_pct"),
            )
            results.append(result)

        # ── DEBUG: Print backtest summary for this strategy ──
        self._print_strategy_backtest_summary(code, strategy_id, results)

        return results

    def _evaluate_signal(
        self,
        code: str,
        sig: SignalResult,
        df: pd.DataFrame,
    ) -> Optional[Dict[str, Any]]:
        """Evaluate one buy signal against forward bars."""
        # Find index of signal date
        date_col = df["date"]
        mask = date_col == sig.signal_date
        if not mask.any():
            return None
        idx = int(date_col[mask].index[0])

        # Compute ATR-based stop_loss / take_profit
        stop_loss, take_profit = self._compute_targets(sig, df, idx)

        # Forward bars (next N trading days)
        forward_bars = df.iloc[idx + 1:idx + 1 + self.eval_window_days]
        if len(forward_bars) < self.eval_window_days:
            return {
                "analysis_date": sig.signal_date,
                "operation_advice": "买入",
                "position_recommendation": "long",
                "direction_expected": "up",
                "eval_status": "insufficient_data",
                "eval_window_days": self.eval_window_days,
            }

        # Map to DailyBarLike-compatible objects
        class _Bar:
            def __init__(self, row):
                self.date = row["date"]
                self.high = float(row["high"]) if row["high"] is not None else None
                self.low = float(row["low"]) if row["low"] is not None else None
                self.close = float(row["close"]) if row["close"] is not None else None

        bar_list = [_Bar(row) for _, row in forward_bars.iterrows()]

        # Use BacktestEngine.evaluate_single
        return BacktestEngine.evaluate_single(
            operation_advice="买入",
            analysis_date=sig.signal_date,
            start_price=sig.entry_price,
            forward_bars=bar_list,
            stop_loss=stop_loss,
            take_profit=take_profit,
            config=self.config,
        )

    @staticmethod
    def _compute_targets(
        sig: SignalResult,
        df: pd.DataFrame,
        idx: int,
    ) -> tuple[Optional[float], Optional[float]]:
        """Compute stop-loss and take-profit from ATR at signal date.

        Uses ATR14 from the enriched DataFrame:
        - stop_loss  = entry_price - 2 * ATR
        - take_profit = entry_price + 3 * ATR  (1.5:1 reward/risk)

        Returns (None, None) if ATR is unavailable.
        """
        atr_col = "ATR" if "ATR" in df.columns else None
        if atr_col is None:
            return None, None

        atr_val = df[atr_col].iloc[idx]
        if atr_val is None or (isinstance(atr_val, float) and atr_val != atr_val) or atr_val <= 0:
            return None, None

        atr_val = float(atr_val)
        stop_loss = sig.entry_price - 2 * atr_val
        take_profit = sig.entry_price + 3 * atr_val
        return stop_loss, take_profit

    @staticmethod
    def _print_strategy_signals(
        code: str,
        strategy_id: str,
        signals: List[SignalResult],
        buy_signals: List[SignalResult],
        df: pd.DataFrame,
    ) -> None:
        """Print all signals generated by one strategy for verification."""
        display_name = STRATEGY_DISPLAY_NAMES.get(strategy_id, strategy_id)
        print(f"\n--- 策略信号: [{strategy_id}] {display_name} | {code} ---")
        print(f"  模式: {get_extractor(strategy_id).mode if get_extractor(strategy_id) else 'unknown'}")
        print(f"  信号总数: {len(signals)}  |  买入: {len(buy_signals)}")

        # Show first 5 buy signals in detail
        for i, sig in enumerate(buy_signals[:5]):
            meta_str = ""
            if sig.metadata:
                meta_parts = []
                for k, v in sig.metadata.items():
                    if isinstance(v, float):
                        meta_parts.append(f"{k}={v:.2f}")
                    else:
                        meta_parts.append(f"{k}={v}")
                meta_str = " | " + ", ".join(meta_parts[:6])
            print(f"  [{i+1}] {sig.signal_date}  价格={sig.entry_price:.4f}  置信度={sig.confidence:.2%}{meta_str}")

        if len(buy_signals) > 5:
            print(f"  ... 还有 {len(buy_signals) - 5} 个买入信号未显示")

        # For etf_valuation strategy, show the composite percentile details
        if strategy_id == "etf_valuation" and buy_signals:
            first = buy_signals[0]
            if "composite_pct" in first.metadata:
                m = first.metadata
                print(f"\n  【估值策略内部计算】")
                print(f"  PE分位(ALL): {m.get('pe_pct', 'N/A')}  PB分位(ALL): {m.get('pb_pct', 'N/A')}  PS分位(ALL): {m.get('ps_pct', 'N/A')}")
                print(f"  综合分位(PE+PB+PS均值): {m['composite_pct']:.1f}%")
                print(f"  价格分位(历史价格百分位): {m.get('price_pct', 'N/A')}")
                print(f"  混合分位(0.6*综合 + 0.4*价格): {m.get('blended', 'N/A'):.1f}%")
                print(f"  信号判定: 混合分位 < 20% → 买入")

    @staticmethod
    def _print_strategy_backtest_summary(
        code: str,
        strategy_id: str,
        results: List[BacktestResult],
    ) -> None:
        """Print backtest evaluation summary for one strategy."""
        if not results:
            print(f"  → 回测结果: 无可评估信号\n")
            return

        total = len(results)
        completed = [r for r in results if r.eval_status == "completed"]
        insufficient = [r for r in results if r.eval_status == "insufficient_data"]
        wins = [r for r in completed if r.outcome == "win"]
        losses = [r for r in completed if r.outcome == "loss"]
        neutrals = [r for r in completed if r.outcome == "neutral"]

        win_rate = len(wins) / (len(wins) + len(losses)) * 100 if (len(wins) + len(losses)) > 0 else 0
        avg_ret = sum(r.simulated_return_pct for r in completed if r.simulated_return_pct is not None) / len(completed) if completed else 0

        # Max drawdown approximation
        cum = [1.0]
        for r in completed:
            if r.simulated_return_pct is not None:
                cum.append(cum[-1] * (1 + r.simulated_return_pct / 100))
        peak = cum[0]
        max_dd = 0.0
        for v in cum:
            if v > peak:
                peak = v
            dd = (peak - v) / peak * 100
            if dd > max_dd:
                max_dd = dd

        display_name = STRATEGY_DISPLAY_NAMES.get(strategy_id, strategy_id)
        print(f"\n  → [{strategy_id}] {display_name} 回测摘要:")
        print(f"     总信号: {total}  |  完成: {len(completed)}  |  数据不足: {len(insufficient)}")
        print(f"     胜率: {win_rate:.1f}%  ({len(wins)}W / {len(losses)}L / {len(neutrals)}N)")
        print(f"     平均收益: {avg_ret:+.2f}%  |  最大回撤: {max_dd:.1f}%")

        # Show first 3 individual evaluations
        for i, r in enumerate(completed[:3]):
            hit_info = ""
            if r.first_hit:
                hit_info = f" | 触发={r.first_hit}({r.first_hit_trading_days}d)"
            print(f"     [{i+1}] {r.analysis_date}  收益={r.simulated_return_pct:+.2f}%  结果={r.outcome}{hit_info}")
        if len(completed) > 3:
            print(f"     ... 还有 {len(completed) - 3} 个已完成评估")
        print()

    def backtest_all_strategies(
        self,
        code: str,
        df: pd.DataFrame,
        strategy_ids: Optional[List[str]] = None,
    ) -> Dict[str, List[BacktestResult]]:
        """Backtest all strategies for one stock.

        Returns:
            {strategy_id: [BacktestResult, ...]}
        """
        if strategy_ids is None:
            strategy_ids = get_all_strategy_ids()

        results: Dict[str, List[BacktestResult]] = {}
        for sid in strategy_ids:
            try:
                results[sid] = self.backtest_single_strategy(code, sid, df)
            except Exception:
                logger.warning("[StrategyBacktest] %s %s failed", code, sid, exc_info=True)
                results[sid] = []

        return results


__all__ = ["StrategyBacktestEngine", "STRATEGY_DISPLAY_NAMES"]
