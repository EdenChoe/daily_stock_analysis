# 策略回测系统 — 设计文档

## 概述

对交易策略进行历史回测：用历史 OHLCV 数据重演策略信号，再对每个买入信号做前向评估（forward testing），统计胜率、平均收益、最大回撤等指标。

核心代码：
- `src/core/strategy_signal.py` — 策略信号提取器
- `src/core/strategy_backtest_engine.py` — 策略级回测引擎
- `src/core/backtest_engine.py` — 底层单笔回测引擎

## 架构

```
OHLCV 历史数据 (pd.DataFrame)
    ↓
compute_all_indicators()           ← src/core/indicators.py
    ↓
SignalExtractor.extract_signals()  ← src/core/strategy_signal.py
    ↓  (fundamental_context 可选传入)
List[SignalResult]  (每个信号: date, buy/sell/hold, entry_price, confidence)
    ↓
StrategyBacktestEngine.backtest_single_strategy()
    ↓  遍历每个 buy 信号
BacktestEngine.evaluate_single()   ← src/core/backtest_engine.py
    ↓  前向评估窗口内寻找止盈/止损触发
List[BacktestResult]  (每个信号: outcome, simulated_return_pct, first_hit)
```

## 策略体系

### Mode 分类

| Mode | 含义 | 策略列表 |
|------|------|----------|
| `full` | 信号规则完全可自动化 | bull_trend, ma_golden_cross, volume_breakout, shrink_pullback, bottom_volume, one_yang_three_yin, etf_valuation |
| `partial` | 只有部分规则可自动化 | rsi_oversold, macd_divergence, bollinger_support, fibonacci_support, support_resistance |

### SignalExtractor 接口

```python
class SignalExtractor(Protocol):
    @property
    def mode(self) -> str: ...
    @property
    def strategy_id(self) -> str: ...
    def extract_signals(self, df: pd.DataFrame, context: Optional[Dict] = None) -> List[SignalResult]: ...
```

- `context` 参数为可选扩展点，用于注入非 OHLCV 数据（如 ETF 估值数据）
- 已有策略默认忽略 `context`，保持向后兼容

### 第 12 策略：EtfValuationExtractor

基于 PE/PB/PS 历史分位点的 ETF 专用策略：

```
对每一天：
1. 取当前 PE/PB/PS 值
2. 用 ALL 窗口的 min/max 做线性插值，计算综合百分位
   综合百分位 = (PE分位 + PB分位 + PS分位) / 3
3. 信号判定：
   - 综合 < 20% → buy  (低估)
   - 综合 > 80% → sell (高估)
   - 20%~80% → hold
```

## 回测评估

### 前向评估窗口

默认 30 个交易日。从买入信号日起，向前搜索：

- **止盈**：价格涨幅超过 neutral_band（默认 ±2%）的买入
- **止损**：价格跌幅超过 neutral_band
- **超时**：窗口内未触发止盈或止损 → 标记为 no_signal

### 评估结果

每个 BacktestResult 包含：
- `eval_status`: "completed"（已触发方向）/ "timeout"（窗口内未触发）
- `outcome`: "win" / "loss"（仅 completed）
- `simulated_return_pct`: 模拟收益率
- `first_hit`: 首次触发方向（"止盈"/"止损"）
- `first_hit_trading_days`: 触发所需交易日数

### 汇总指标

- **胜率** = 盈利笔数 / (盈利 + 亏损) 笔数
- **平均收益** = 所有已完成评估的平均 simulated_return_pct
- **最大回撤** = 累计净值曲线的最大回撤

## 数据流（含 fundamental_context）

```
pipeline.py: _run_strategy_backtest()
    ↓  构造 fundamental_context = {'etf_valuation': {...}}
strategy_backtest_service.py: run_for_stock(code, fundamental_context=...)
    ↓
strategy_backtest_engine.py: backtest_single_strategy(code, sid, df, fundamental_context=...)
    ↓
signal_extractor.extract_signals(df, context=fundamental_context)
```

## Changelog

- 2026-05-04 — 新增 EtfValuationExtractor；SignalExtractor 接口扩展 context 参数
- 2026-05-04 — StrategyBacktestEngine 新增 fundamental_context 传递链
- 2026-04-30 — 策略回测引擎初始版本，11 个策略
