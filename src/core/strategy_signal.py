# -*- coding: utf-8 -*-
"""Strategy signal extractors.

Each extractor converts OHLCV + indicator DataFrame into a list of
SignalResult objects (buy / sell / no_signal per day), so that the
backtest engine can evaluate them against forward price bars.

Strategies are classified as:
- ``full``: signal rules are fully deterministic and automatable
- ``partial``: only a subset of rules can be automated; results carry a caveat
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Protocol, Optional

import numpy as np
import pandas as pd

from src.core.indicators import (
    compute_ma,
    compute_macd,
    compute_rsi,
    compute_volume_ratio,
    compute_bollinger,
    compute_atr,
    detect_ma_alignment,
    detect_ma_cross,
    detect_macd_divergence,
    fibonacci_retracement,
    detect_support_resistance,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Signal data class
# ---------------------------------------------------------------------------

@dataclass
class SignalResult:
    """A single strategy-generated signal on a given date."""
    strategy_id: str
    signal_date: date
    signal_type: str          # "buy" / "sell" / "no_signal"
    entry_price: float
    confidence: float = 0.5   # 0-1, heuristic confidence
    metadata: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------

class SignalExtractor(Protocol):
    @property
    def mode(self) -> str: ...

    @property
    def strategy_id(self) -> str: ...

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]: ...


# ---------------------------------------------------------------------------
# Base class with common helpers
# ---------------------------------------------------------------------------

class BaseSignalExtractor(ABC):
    """Shared pre-processing: ensure all indicators exist on the DataFrame."""

    @abstractmethod
    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]: ...

    @property
    @abstractmethod
    def mode(self) -> str: ...

    @property
    @abstractmethod
    def strategy_id(self) -> str: ...

    @staticmethod
    def _prepare(df: pd.DataFrame) -> pd.DataFrame:
        """Ensure MA, MACD, RSI, VOL_RATIO exist."""
        df = df.sort_values("date").reset_index(drop=True)
        df = compute_ma(df)
        if "MACD_DIF" not in df.columns:
            df = compute_macd(df)
        if "RSI_6" not in df.columns:
            df = compute_rsi(df)
        if "VOL_RATIO" not in df.columns:
            df = compute_volume_ratio(df)
        return df


# ===================================================================
# 1. Bull Trend
# ===================================================================

class BullTrendExtractor(BaseSignalExtractor):
    """MA5 >= MA10 >= MA20, MA20 slope up, pullback to MA5/MA10."""

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "bull_trend"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(21, len(df)):
            ma5 = df["MA5"].iloc[i]
            ma10 = df["MA10"].iloc[i]
            ma20 = df["MA20"].iloc[i]
            ma20_prev = df["MA20"].iloc[i - 5] if i >= 5 else ma20
            close = float(df["close"].iloc[i])

            # Bullish alignment
            if ma5 >= ma10 >= ma20:
                # MA20 slope up
                ma20_up = ma20 > ma20_prev if ma20_prev > 0 else True
                # Pullback to MA5 (within 2%) or MA10 (within 3%)
                bias_ma5 = abs(close - ma5) / ma5 if ma5 > 0 else 999
                bias_ma10 = abs(close - ma10) / ma10 if ma10 > 0 else 999
                pullback = bias_ma5 <= 0.02 or bias_ma10 <= 0.03

                if ma20_up and pullback:
                    signals.append(SignalResult(
                        strategy_id="bull_trend",
                        signal_date=df["date"].iloc[i],
                        signal_type="buy",
                        entry_price=close,
                        confidence=0.75 if bias_ma5 <= 0.01 else 0.6,
                        metadata={"ma_alignment": "bull", "bias_ma5": round(bias_ma5 * 100, 2)},
                    ))
                elif ma5 < ma20:
                    signals.append(SignalResult(
                        strategy_id="bull_trend",
                        signal_date=df["date"].iloc[i],
                        signal_type="sell",
                        entry_price=close,
                        confidence=0.7,
                        metadata={"reason": "trend_broken"},
                    ))
        return signals


# ===================================================================
# 2. MA Golden Cross
# ===================================================================

class MaGoldenCrossExtractor(BaseSignalExtractor):
    """MA5 crosses above MA10 within last 3 days + MACD golden cross + volume."""

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "ma_golden_cross"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(30, len(df)):
            f_cross = df["MA5"].iloc[i] - df["MA10"].iloc[i]
            f_cross_prev = df["MA5"].iloc[i - 1] - df["MA10"].iloc[i - 1]

            # Golden cross: MA5 crossed above MA10
            golden = f_cross > 0 and f_cross_prev <= 0

            # MACD golden cross (DIF > DEA now, DIF <= DEA prev)
            macd_golden = (
                df["MACD_DIF"].iloc[i] > df["MACD_DEA"].iloc[i]
                and df["MACD_DIF"].iloc[i - 1] <= df["MACD_DEA"].iloc[i - 1]
            )

            # Volume check: current vol > 5-day avg vol
            vol_ratio = df["VOL_RATIO"].iloc[i]
            vol_ok = vol_ratio > 1.2

            if golden and macd_golden and vol_ok:
                close = float(df["close"].iloc[i])
                bias = abs(close - df["MA5"].iloc[i]) / df["MA5"].iloc[i] if df["MA5"].iloc[i] > 0 else 999
                if bias < 0.05:
                    signals.append(SignalResult(
                        strategy_id="ma_golden_cross",
                        signal_date=df["date"].iloc[i],
                        signal_type="buy",
                        entry_price=close,
                        confidence=0.8 if df["MACD_DIF"].iloc[i] > 0 else 0.6,
                        metadata={"macd_above_zero": df["MACD_DIF"].iloc[i] > 0, "vol_ratio": round(vol_ratio, 2)},
                    ))
        return signals


# ===================================================================
# 3. Volume Breakout
# ===================================================================

class VolumeBreakoutExtractor(BaseSignalExtractor):
    """Price breaks 20-day high + volume > 2x 5-day avg + vol_ratio > 2.0 + strong close."""

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "volume_breakout"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(25, len(df)):
            high_20 = df["high"].iloc[i - 20:i].max()
            close = float(df["close"].iloc[i])
            high = float(df["high"].iloc[i])
            low = float(df["low"].iloc[i])
            vol_ratio = df["VOL_RATIO"].iloc[i]

            # Volume: > 2x 5-day avg and vol_ratio > 2.0
            vol_5d_avg = df["volume"].iloc[i - 6:i - 1].mean()
            vol_heavy = df["volume"].iloc[i] > 2 * vol_5d_avg if vol_5d_avg > 0 else False

            # Breakout: close near/breaking 20-day high
            breakout = close >= high_20 * 0.99

            # Strong close: in upper 30% of daily range
            day_range = high - low
            upper_pct = (close - low) / day_range if day_range > 0 else 0
            strong_close = upper_pct >= 0.7

            if breakout and vol_heavy and vol_ratio > 2.0 and strong_close:
                signals.append(SignalResult(
                    strategy_id="volume_breakout",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=0.8,
                    metadata={"resistance": round(high_20, 2), "vol_ratio": round(vol_ratio, 2)},
                ))
        return signals


# ===================================================================
# 4. Shrink Pullback
# ===================================================================

class ShrinkPullbackExtractor(BaseSignalExtractor):
    """Uptrend + price near MA5/MA10 + volume < 70% of 5-day avg."""

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "shrink_pullback"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(21, len(df)):
            ma5, ma10, ma20 = df["MA5"].iloc[i], df["MA10"].iloc[i], df["MA20"].iloc[i]
            close = float(df["close"].iloc[i])

            # Uptrend
            if not (ma5 > ma10 > ma20):
                continue

            # Pullback to MA5 (1%) or MA10 (2%)
            bias_ma5 = abs(close - ma5) / ma5 if ma5 > 0 else 999
            bias_ma10 = abs(close - ma10) / ma10 if ma10 > 0 else 999
            pullback = bias_ma5 <= 0.01 or bias_ma10 <= 0.02

            # Volume < 70% of 5-day avg
            vol_ratio = df["VOL_RATIO"].iloc[i]
            volume_shrink = vol_ratio < 0.7

            if pullback and volume_shrink:
                signals.append(SignalResult(
                    strategy_id="shrink_pullback",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=0.75 if bias_ma5 <= 0.01 else 0.65,
                    metadata={"bias_ma5_pct": round(bias_ma5 * 100, 2), "vol_ratio": round(vol_ratio, 2)},
                ))
        return signals


# ===================================================================
# 5. Bottom Volume
# ===================================================================

class BottomVolumeExtractor(BaseSignalExtractor):
    """Down > 15% from 20d high + BEAR trend + volume > 3x + vol_ratio > 3.0 + bullish candle."""

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "bottom_volume"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(25, len(df)):
            close = float(df["close"].iloc[i])
            high_20 = df["high"].iloc[i - 20:i].max()
            decline_pct = (high_20 - close) / high_20 if high_20 > 0 else 0

            # BEAR trend
            alignment = detect_ma_alignment(df.iloc[:i + 1])
            is_bear = alignment in ("bear", "weak_bear")

            # Volume surge
            vol_5d_avg = df["volume"].iloc[i - 6:i - 1].mean()
            vol_surge = df["volume"].iloc[i] > 3 * vol_5d_avg if vol_5d_avg > 0 else False
            vol_ratio = df["VOL_RATIO"].iloc[i]

            # Bullish candle
            opn = float(df["open"].iloc[i])
            bullish_candle = close > opn

            if decline_pct > 0.15 and is_bear and vol_surge and vol_ratio > 3.0 and bullish_candle:
                signals.append(SignalResult(
                    strategy_id="bottom_volume",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=0.7,
                    metadata={"decline_from_high_pct": round(decline_pct * 100, 2), "vol_ratio": round(vol_ratio, 2)},
                ))
        return signals


# ===================================================================
# 6. Box Oscillation (partial)
# ===================================================================

class BoxOscillationExtractor(BaseSignalExtractor):
    """Heuristic: detect box range from 60d high/low clustering, price near bottom."""

    @property
    def mode(self) -> str:
        return "partial"

    @property
    def strategy_id(self) -> str:
        return "box_oscillation"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        if "BB_UPPER" not in df.columns:
            df = compute_bollinger(df)
        signals: List[SignalResult] = []

        window = 60
        for i in range(window, len(df)):
            support, resistance = detect_support_resistance(df.iloc[:i], window)
            if support is None or resistance is None:
                continue

            close = float(df["close"].iloc[i])
            box_range = resistance - support
            if box_range <= 0:
                continue

            # Price within 5% of box bottom
            dist_to_bottom = (close - support) / box_range if box_range > 0 else 999
            dist_to_top = (resistance - close) / box_range if box_range > 0 else 999

            if dist_to_bottom <= 0.05:
                signals.append(SignalResult(
                    strategy_id="box_oscillation",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=0.6,
                    metadata={"box_support": round(support, 2), "box_resistance": round(resistance, 2)},
                ))
            elif dist_to_top <= 0.05:
                signals.append(SignalResult(
                    strategy_id="box_oscillation",
                    signal_date=df["date"].iloc[i],
                    signal_type="sell",
                    entry_price=close,
                    confidence=0.6,
                    metadata={"reason": "near_resistance", "box_resistance": round(resistance, 2)},
                ))
        return signals


# ===================================================================
# 7. Chan Theory (partial)
# ===================================================================

class ChanTheoryExtractor(BaseSignalExtractor):
    """Simplified: detect MACD bottom divergence as proxy for 缠论一买."""

    @property
    def mode(self) -> str:
        return "partial"

    @property
    def strategy_id(self) -> str:
        return "chan_theory"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(50, len(df)):
            sub_df = df.iloc[:i + 1]
            divergence = detect_macd_divergence(sub_df, lookback=30)

            if divergence == "bullish":
                close = float(df["close"].iloc[i])
                signals.append(SignalResult(
                    strategy_id="chan_theory",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=0.55,
                    metadata={"divergence": "bullish", "note": "simplified: MACD divergence only, not full chan structure"},
                ))
            elif divergence == "bearish":
                close = float(df["close"].iloc[i])
                signals.append(SignalResult(
                    strategy_id="chan_theory",
                    signal_date=df["date"].iloc[i],
                    signal_type="sell",
                    entry_price=close,
                    confidence=0.55,
                    metadata={"divergence": "bearish"},
                ))
        return signals


# ===================================================================
# 8. Emotion Cycle (partial)
# ===================================================================

class EmotionCycleExtractor(BaseSignalExtractor):
    """Simplified: detect volume shrinking to < 50% of 60-day avg (cold emotion bottom)."""

    @property
    def mode(self) -> str:
        return "partial"

    @property
    def strategy_id(self) -> str:
        return "emotion_cycle"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(65, len(df)):
            vol_60d_avg = df["volume"].iloc[i - 60:i].mean()
            vol_20d_avg = df["volume"].iloc[i - 20:i].mean()
            current_vol = df["volume"].iloc[i]

            # Volume shrinking: current < 50% of 60d avg
            vol_shrink = current_vol < 0.5 * vol_60d_avg if vol_60d_avg > 0 else False

            # 20d volume at low: 20d avg < 60d avg * 0.7
            low_activity = vol_20d_avg < vol_60d_avg * 0.7 if vol_60d_avg > 0 else False

            if vol_shrink and low_activity:
                close = float(df["close"].iloc[i])
                ma20 = df["MA20"].iloc[i]
                # Price at/below MA20 without panic
                near_ma20 = close <= ma20 * 1.05 if ma20 > 0 else True

                if near_ma20:
                    signals.append(SignalResult(
                        strategy_id="emotion_cycle",
                        signal_date=df["date"].iloc[i],
                        signal_type="buy",
                        entry_price=close,
                        confidence=0.5,
                        metadata={"vol_vs_60d_pct": round(current_vol / vol_60d_avg * 100, 1) if vol_60d_avg > 0 else 0, "note": "partial: no news sentiment or turnover rate"},
                    ))

            # Overheated top: volume spike
            if current_vol > 2 * vol_20d_avg and vol_20d_avg > 0:
                close = float(df["close"].iloc[i])
                ma5 = df["MA5"].iloc[i]
                bias_ma5 = abs(close - ma5) / ma5 if ma5 > 0 else 0
                if bias_ma5 > 0.08:
                    signals.append(SignalResult(
                        strategy_id="emotion_cycle",
                        signal_date=df["date"].iloc[i],
                        signal_type="sell",
                        entry_price=close,
                        confidence=0.5,
                        metadata={"reason": "overheated", "note": "partial"},
                    ))
        return signals


# ===================================================================
# 9. Wave Theory (partial)
# ===================================================================

class WaveTheoryExtractor(BaseSignalExtractor):
    """Simplified: detect Fibonacci retracement level (38.2%-61.8%) from recent swing."""

    @property
    def mode(self) -> str:
        return "partial"

    @property
    def strategy_id(self) -> str:
        return "wave_theory"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        window = 120
        for i in range(window, len(df)):
            sub = df.iloc[i - window:i]
            swing_low = float(sub["low"].min())
            swing_high = float(sub["high"].max())

            fib = fibonacci_retracement(swing_low, swing_high)
            close = float(df["close"].iloc[i])

            # Check if price is in 38.2%-61.8% retracement zone
            fib_382 = fib["level_382"]
            fib_618 = fib["level_618"]
            tolerance = (fib_382 - fib_618) * 0.1  # 10% tolerance

            in_fib_zone = (fib_618 - tolerance) <= close <= (fib_382 + tolerance)

            # Check: is this a pullback (was going up recently)?
            recent_ma5 = df["MA5"].iloc[i]
            recent_ma20 = df["MA20"].iloc[i]
            pullback = recent_ma5 < recent_ma20  # short-term pullback in uptrend

            if in_fib_zone and pullback:
                signals.append(SignalResult(
                    strategy_id="wave_theory",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=0.5,
                    metadata={"fib_382": round(fib_382, 2), "fib_618": round(fib_618, 2), "note": "partial: fibonacci detection only, not full wave counting"},
                ))
        return signals


# ===================================================================
# 10. One Yang Three Yin (full)
# ===================================================================

class OneYangThreeYinExtractor(BaseSignalExtractor):
    """5-day pattern: big yang + 3 shrinking yin + yang close above day1 close."""

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "one_yang_three_yin"

    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict[str, Any]] = None) -> List[SignalResult]:
        df = self._prepare(df)
        signals: List[SignalResult] = []

        for i in range(25, len(df)):
            if i < 4:
                continue
            # Day 1 (5 bars ago): big yang
            d1 = df.iloc[i - 4]
            d1_open = float(d1["open"])
            d1_close = float(d1["close"])
            d1_body = abs(d1_close - d1_open)
            d1_is_yang = d1_close > d1_open and d1_body > d1_close * 0.02

            if not d1_is_yang:
                continue

            # Days 2-4 (3 bars ago, 2 bars ago, 1 bar ago): three yin
            d2 = df.iloc[i - 3]
            d3 = df.iloc[i - 2]
            d4 = df.iloc[i - 1]
            all_yin = (
                float(d2["close"]) <= float(d2["open"])
                and float(d3["close"]) <= float(d3["open"])
                and float(d4["close"]) <= float(d4["open"])
            )
            if not all_yin:
                continue

            # Lows don't breach Day 1 open
            lows_hold = (
                float(d2["low"]) >= d1_open
                and float(d3["low"]) >= d1_open
                and float(d4["low"]) >= d1_open
            )
            if not lows_hold:
                continue

            # Volume shrinking (vol ratio < 0.8 for each)
            vol_shrink = (
                df["VOL_RATIO"].iloc[i - 3] < 0.8
                and df["VOL_RATIO"].iloc[i - 2] < 0.8
                and df["VOL_RATIO"].iloc[i - 1] < 0.8
            )
            # Only require at least 2 of 3 days to shrink
            shrink_count = sum(1 for idx in [i - 3, i - 2, i - 1] if df["VOL_RATIO"].iloc[idx] < 0.8)
            if shrink_count < 2:
                continue

            # All three closes within Day 1 body range
            within_body = (
                d1_open <= float(d2["close"]) <= d1_close
                and d1_open <= float(d3["close"]) <= d1_close
                and d1_open <= float(d4["close"]) <= d1_close
            )
            if not within_body:
                continue

            # Day 5 (current): yang, close above Day 1 close
            d5 = df.iloc[i]
            d5_is_yang = float(d5["close"]) > float(d5["open"])
            d5_above_d1 = float(d5["close"]) > d1_close

            if d5_is_yang and d5_above_d1:
                # Check bullish MA alignment
                ma5, ma10, ma20 = df["MA5"].iloc[i], df["MA10"].iloc[i], df["MA20"].iloc[i]
                bullish_ma = ma5 > ma10 > ma20

                signals.append(SignalResult(
                    strategy_id="one_yang_three_yin",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=float(d5["close"]),
                    confidence=0.8 if bullish_ma else 0.6,
                    metadata={"bullish_ma": bullish_ma},
                ))
        return signals


# ===================================================================
# 11. ETF Valuation (PE/PB/PS percentile)
# ===================================================================

class EtfValuationExtractor(BaseSignalExtractor):
    """PE/PB/PS 历史百分位驱动策略，仅 ETF 有效。

    使用 ALL 窗口的 PE/PB/PS 历史分位，综合判断低估/高估：
    - 综合分位 < 20% -> buy
    - 综合分位 > 80% -> sell
    - 20%~80% -> hold
    """

    @property
    def mode(self) -> str:
        return "full"

    @property
    def strategy_id(self) -> str:
        return "etf_valuation"

    def extract_signals(
        self,
        df: pd.DataFrame,
        context: Optional[Dict[str, Any]] = None,
    ) -> List[SignalResult]:
        df = self._prepare(df)
        valuation = self._extract_valuation(context)
        if valuation is None:
            logger.debug("[EtfValuation] %s: no valuation data in context, skipping", self.strategy_id)
            return []

        current = valuation.get("current", {})
        percentiles = valuation.get("percentiles", {})
        logger.debug(
            "[EtfValuation] %s: index=%s, current_pe=%s, percentiles=%s",
            self.strategy_id,
            valuation.get("index_name", "?"),
            current.get("PE_TTM"),
            {k: v.get("ALL", {}).get("percentile") for k, v in percentiles.items()},
        )

        # Use current ALL-window percentiles to determine valuation regime.
        # Since OHLCV data alone cannot reconstruct historical PE/PB/PS values,
        # we compute a single composite percentile and use price levels to
        # identify historically cheap/expensive zones for backtesting.
        composite_pct = self._compute_composite_percentile(percentiles)
        if composite_pct is None:
            logger.debug("[EtfValuation] %s: no valid percentile data", self.strategy_id)
            return []

        # Use historical price range as proxy for valuation level:
        # low prices ~ low valuation, high prices ~ high valuation
        hist_close = df["close"].dropna()
        price_min = float(hist_close.min())
        price_max = float(hist_close.max())
        if price_max == price_min:
            return []

        signals: List[SignalResult] = []
        for i in range(21, len(df)):
            close = float(df["close"].iloc[i])
            # Price percentile within historical range
            price_pct = (close - price_min) / (price_max - price_min) * 100

            # Blend: 60% current valuation percentile + 40% price percentile
            blended = 0.6 * composite_pct + 0.4 * price_pct

            if blended < 20:
                confidence = 0.5 + (20 - blended) / 20 * 0.4
                signals.append(SignalResult(
                    strategy_id="etf_valuation",
                    signal_date=df["date"].iloc[i],
                    signal_type="buy",
                    entry_price=close,
                    confidence=round(min(confidence, 0.9), 2),
                    metadata={"composite_percentile": round(composite_pct, 1), "blended": round(blended, 1)},
                ))
            elif blended > 80:
                confidence = 0.5 + (blended - 80) / 20 * 0.4
                signals.append(SignalResult(
                    strategy_id="etf_valuation",
                    signal_date=df["date"].iloc[i],
                    signal_type="sell",
                    entry_price=close,
                    confidence=round(min(confidence, 0.9), 2),
                    metadata={"composite_percentile": round(composite_pct, 1), "blended": round(blended, 1)},
                ))

        return signals

    @staticmethod
    def _compute_composite_percentile(percentiles: Dict[str, Any]) -> Optional[float]:
        """Compute composite percentile from PE/PB/PS ALL-window data."""
        pct_values = []
        for key in ("PE_TTM", "PB", "PS"):
            all_window = percentiles.get(key, {}).get("ALL", {})
            pct = all_window.get("percentile")
            if pct is not None:
                pct_values.append(float(pct))
        if not pct_values:
            return None
        return sum(pct_values) / len(pct_values)

    @staticmethod
    def _extract_valuation(context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """从 fundamental_context 中提取 ETF 估值数据。

        context 即为 pipeline 传入的 fundamental_context dict，结构为:
            { "etf_valuation": { "status": "ok", "valuation": { ... } }, ... }
        """
        if not context:
            return None
        etf_val = context.get("etf_valuation")
        if not isinstance(etf_val, dict):
            return None
        val = etf_val.get("valuation")
        if not isinstance(val, dict):
            return None
        return val


# ===================================================================
# Registry
# ===================================================================

# Map strategy_id -> extractor class
# NOTE: which strategies are actually executed is controlled by AGENT_SKILLS in .env;
# this dict defines all available extractors the system can instantiate.
SIGNAL_EXTRACTORS: Dict[str, type[BaseSignalExtractor]] = {
    "bull_trend": BullTrendExtractor,
    "ma_golden_cross": MaGoldenCrossExtractor,
    "volume_breakout": VolumeBreakoutExtractor,
    "shrink_pullback": ShrinkPullbackExtractor,
    "bottom_volume": BottomVolumeExtractor,
    "box_oscillation": BoxOscillationExtractor,
    "chan_theory": ChanTheoryExtractor,
    "emotion_cycle": EmotionCycleExtractor,
    "wave_theory": WaveTheoryExtractor,
    "one_yang_three_yin": OneYangThreeYinExtractor,
    "etf_valuation": EtfValuationExtractor,
}

STRATEGY_DISPLAY_NAMES: Dict[str, str] = {
    "bull_trend": "默认多头趋势",
    "ma_golden_cross": "均线金叉",
    "volume_breakout": "放量突破",
    "shrink_pullback": "缩量回踩",
    "bottom_volume": "底部放量",
    "box_oscillation": "箱体震荡",
    "chan_theory": "缠论",
    "emotion_cycle": "情绪周期",
    "wave_theory": "波浪理论",
    "one_yang_three_yin": "一阳夹三阴",
    "etf_valuation": "估值分位",
}


def get_extractor(strategy_id: str) -> Optional[BaseSignalExtractor]:
    """Return an instance of the signal extractor for a given strategy."""
    cls = SIGNAL_EXTRACTORS.get(strategy_id)
    if cls is None:
        return None
    return cls()


def get_all_strategy_ids() -> List[str]:
    """Return all supported strategy IDs."""
    return list(SIGNAL_EXTRACTORS.keys())
