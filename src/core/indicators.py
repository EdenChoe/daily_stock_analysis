# -*- coding: utf-8 -*-
"""Standalone technical indicator functions.

Pure functions that operate on pandas DataFrames with OHLCV columns.
Each function returns an augmented DataFrame (or a scalar for detection functions).
Designed to be reused by both the strategy backtest engine and the trend analyzer.
"""

from __future__ import annotations

from typing import Tuple

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# MA (Moving Average)
# ---------------------------------------------------------------------------

def compute_ma(df: pd.DataFrame, windows: list[int] | None = None) -> pd.DataFrame:
    """Compute simple moving averages. Adds columns MA5, MA10, MA20, MA60."""
    if df.empty:
        return df
    df = df.copy()
    for w in windows or [5, 10, 20, 60]:
        col = f"MA{w}"
        if col not in df.columns:
            min_periods = max(1, w // 2)
            df[col] = df["close"].rolling(window=w, min_periods=min_periods).mean()
    return df


# ---------------------------------------------------------------------------
# MACD
# ---------------------------------------------------------------------------

def compute_macd(
    df: pd.DataFrame,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> pd.DataFrame:
    """Compute MACD (12/26/9 by default). Adds MACD_DIF, MACD_DEA, MACD_BAR."""
    if df.empty or len(df) < slow:
        return df
    df = df.copy()
    ema_fast = df["close"].ewm(span=fast, adjust=False).mean()
    ema_slow = df["close"].ewm(span=slow, adjust=False).mean()
    df["MACD_DIF"] = ema_fast - ema_slow
    df["MACD_DEA"] = df["MACD_DIF"].ewm(span=signal, adjust=False).mean()
    df["MACD_BAR"] = (df["MACD_DIF"] - df["MACD_DEA"]) * 2
    return df


# ---------------------------------------------------------------------------
# RSI (Relative Strength Index)
# ---------------------------------------------------------------------------

def compute_rsi(df: pd.DataFrame, periods: list[int] | None = None) -> pd.DataFrame:
    """Compute RSI using Wilder's smoothing (EMA, α=1/N). Adds RSI_6, RSI_12, RSI_24."""
    if df.empty:
        return df
    df = df.copy()
    delta = df["close"].diff()
    gain = delta.where(delta > 0, 0.0)
    loss = (-delta).where(delta < 0, 0.0)

    for period in periods or [6, 12, 24]:
        alpha = 1.0 / period
        avg_gain = gain.ewm(alpha=alpha, adjust=False).mean()
        avg_loss = loss.ewm(alpha=alpha, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, float('nan'))
        rsi = 100 - (100 / (1 + rs))
        rsi = rsi.fillna(50)
        df[f"RSI_{period}"] = rsi
    return df


# ---------------------------------------------------------------------------
# Bollinger Bands
# ---------------------------------------------------------------------------

def compute_bollinger(
    df: pd.DataFrame,
    window: int = 20,
    num_std: float = 2.0,
) -> pd.DataFrame:
    """Compute Bollinger Bands. Adds BB_UPPER, BB_MIDDLE, BB_LOWER."""
    if df.empty or len(df) < window:
        return df
    df = df.copy()
    ma = df["close"].rolling(window=window).mean()
    std = df["close"].rolling(window=window).std()
    df["BB_MIDDLE"] = ma
    df["BB_UPPER"] = ma + num_std * std
    df["BB_LOWER"] = ma - num_std * std
    return df


# ---------------------------------------------------------------------------
# ATR (Average True Range)
# ---------------------------------------------------------------------------

def compute_atr(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Compute ATR. Adds ATR column."""
    if df.empty or len(df) < period:
        return df
    df = df.copy()
    high_low = df["high"] - df["low"]
    high_close = (df["high"] - df["close"].shift(1)).abs()
    low_close = (df["low"] - df["close"].shift(1)).abs()
    true_range = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["ATR"] = true_range.rolling(window=period).mean()
    return df


# ---------------------------------------------------------------------------
# Volume Ratio
# ---------------------------------------------------------------------------

def compute_volume_ratio(df: pd.DataFrame, window: int = 5) -> pd.DataFrame:
    """Compute volume ratio: current volume / mean of last N days' volume."""
    if df.empty or len(df) < window + 1:
        return df
    df = df.copy()
    df["VOL_RATIO"] = df["volume"] / df["volume"].shift(1).rolling(window=window).mean()
    df["VOL_RATIO"] = df["VOL_RATIO"].fillna(1.0)
    return df


# ---------------------------------------------------------------------------
# MA Alignment Detection
# ---------------------------------------------------------------------------

def detect_ma_alignment(df: pd.DataFrame) -> str:
    """Detect MA alignment status from the latest bar.

    Returns: "bull", "bear", "weak_bull", "weak_bear", "consolidation"
    """
    if df.empty or len(df) < 20:
        return "consolidation"

    ma5, ma10, ma20 = df["MA5"].iloc[-1], df["MA10"].iloc[-1], df["MA20"].iloc[-1]

    if ma5 > ma10 > ma20:
        return "bull"
    if ma5 < ma10 < ma20:
        return "bear"
    if ma5 > ma10 and ma10 <= ma20:
        return "weak_bull"
    if ma5 < ma10 and ma10 >= ma20:
        return "weak_bear"
    return "consolidation"


# ---------------------------------------------------------------------------
# MA Cross Detection
# ---------------------------------------------------------------------------

def detect_ma_cross(
    df: pd.DataFrame,
    fast: int = 5,
    slow: int = 10,
    lookback: int = 3,
) -> str:
    """Detect if a golden/death cross occurred within the last ``lookback`` bars.

    Returns: "golden" (fast crosses above slow), "death" (fast crosses below slow), "none"
    """
    if df.empty or len(df) < slow + lookback:
        return "none"

    fast_col = f"MA{fast}"
    slow_col = f"MA{slow}"
    if fast_col not in df.columns or slow_col not in df.columns:
        return "none"

    f_series = df[fast_col]
    s_series = df[slow_col]
    diff = f_series - s_series

    for i in range(len(df) - lookback, len(df)):
        if i < 1:
            continue
        prev_diff = diff.iloc[i - 1]
        curr_diff = diff.iloc[i]
        if prev_diff <= 0 and curr_diff > 0:
            return "golden"
        if prev_diff >= 0 and curr_diff < 0:
            return "death"
    return "none"


# ---------------------------------------------------------------------------
# Fibonacci Retracement
# ---------------------------------------------------------------------------

def fibonacci_retracement(swing_low: float, swing_high: float) -> dict[str, float]:
    """Compute Fibonacci retracement levels."""
    diff = swing_high - swing_low
    return {
        "level_0": swing_high,
        "level_236": swing_high - diff * 0.236,
        "level_382": swing_high - diff * 0.382,
        "level_500": swing_high - diff * 0.500,
        "level_618": swing_high - diff * 0.618,
        "level_786": swing_high - diff * 0.786,
        "level_1": swing_low,
    }


# ---------------------------------------------------------------------------
# Support / Resistance Detection
# ---------------------------------------------------------------------------

def detect_support_resistance(
    df: pd.DataFrame,
    window: int = 20,
) -> Tuple[float | None, float | None]:
    """Detect approximate support and resistance from recent price range.

    Returns (support, resistance) where support is recent low area and
    resistance is recent high area.
    """
    if df.empty or len(df) < window:
        return None, None
    recent = df.tail(window)
    return float(recent["low"].min()), float(recent["high"].max())


# ---------------------------------------------------------------------------
# MACD Divergence Detection
# ---------------------------------------------------------------------------

def detect_macd_divergence(df: pd.DataFrame, lookback: int = 30) -> str:
    """Detect MACD divergence (simplified).

    Bullish divergence: price makes new low but MACD bar area is less negative.
    Bearish divergence: price makes new high but MACD bar area is less positive.

    Returns: "bullish", "bearish", "none"
    """
    if df.empty or len(df) < lookback + 10 or "MACD_BAR" not in df.columns:
        return "none"

    prices = df["close"].values
    macd_bar = df["MACD_BAR"].values
    n = len(prices)

    # Find local low in last ``lookback`` bars
    tail_prices = prices[-lookback:]
    tail_macd = macd_bar[-lookback:]

    low_idx = int(np.argmin(tail_prices))
    high_idx = int(np.argmax(tail_prices))

    low_price = tail_prices[low_idx]
    high_price = tail_prices[high_idx]

    # Sum MACD bars in two halves to gauge momentum
    half = max(lookback // 2, 5)
    recent_macd_sum = float(np.sum(tail_macd[-half:]))
    prior_macd_sum = float(np.sum(tail_macd[:-half]))

    # Check if price is near recent low and MACD is improving
    if low_price <= prices[-1] * 1.02 and recent_macd_sum > prior_macd_sum:
        return "bullish"

    if high_price >= prices[-1] * 0.98 and recent_macd_sum < prior_macd_sum:
        return "bearish"

    return "none"


# ---------------------------------------------------------------------------
# Pre-compute all standard indicators at once (convenience)
# ---------------------------------------------------------------------------

def compute_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute all standard indicators on a single DataFrame in one pass."""
    df = df.sort_values("date").reset_index(drop=True)
    df = compute_ma(df)
    df = compute_macd(df)
    df = compute_rsi(df)
    df = compute_bollinger(df)
    df = compute_atr(df)
    df = compute_volume_ratio(df)
    return df
