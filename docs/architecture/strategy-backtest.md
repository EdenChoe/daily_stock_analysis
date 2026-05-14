# 策略回测系统 — 设计文档

## 概述

对交易策略进行历史回测：用历史 OHLCV 数据重演策略信号，再对每个买入信号做前向评估（forward testing），统计胜率、平均收益、最大回撤等指标。

核心代码：
- `src/core/strategy_signal.py` — 策略信号提取器
- `src/core/strategy_backtest_engine.py` — 策略级回测引擎
- `src/core/backtest_engine.py` — 底层单笔回测引擎
- `src/services/strategy_backtest_service.py` — 回测服务（编排、存储、统计）
- `src/repositories/backtest_repo.py` — 回测数据访问层

## 架构

```
OHLCV 历史数据 (pd.DataFrame)
    ↓
compute_all_indicators()           ← src/core/indicators.py (MA/MACD/RSI/BB/ATR/VOL_RATIO)
    ↓
SignalExtractor.extract_signals()  ← src/core/strategy_signal.py
    ↓  (fundamental_context 可选传入)
List[SignalResult]  (每个信号: date, buy/sell/hold, entry_price, confidence)
    ↓
信号冷却期去重 (signal_cooldown_days)
    ↓  保留第一个信号，后续 N 交易日内的新信号跳过
    ↓  默认 cooldown = eval_window_days (30 交易日)
List[SignalResult]  (去重后的买入信号)
    ↓
StrategyBacktestEngine._evaluate_signal()
    ↓  ATR14 止损/止盈计算: SL = entry - 2×ATR, TP = entry + 3×ATR
    ↓  对每个信号取前向 N 根 K 线
BacktestEngine.evaluate_single()   ← src/core/backtest_engine.py
    ↓  前向评估: 止盈/止损触发 vs 窗口到期
List[BacktestResult]  (每个信号: outcome, simulated_return_pct, first_hit, hit_sl, hit_tp)
    ↓
StrategyBacktestService.run_for_stock()
    ↓  批量保存 (replace_existing=force 时按 code+strategy+window+version 删除旧行)
    ↓  重算 BacktestSummary
    ↓  实时计算 Sharpe Ratio (持有期年化) / Max Drawdown (信号级权益曲线)
BacktestSummary + computed metrics (sharpe, max_drawdown)
```

## 策略体系

### Mode 分类

| Mode | 含义 | 策略列表 |
|------|------|----------|
| `full` | 信号规则完全可自动化 | bull_trend, ma_golden_cross, volume_breakout, shrink_pullback, bottom_volume, one_yang_three_yin |
| `partial` | 只有部分规则可自动化，或回测存在已知偏差 | **etf_valuation**（前瞻偏差，回测返回空信号）, rsi_oversold, macd_divergence, bollinger_support, fibonacci_support, support_resistance |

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

### EtfValuationExtractor（回测路径禁用）

基于 PE/PB/PS 历史分位点的 ETF 专用策略。**在回测路径下返回空信号**，原因：

1. **前瞻偏差 #1**：`fundamental_context` 仅包含当前日期的 PE/PB/PS 百分位，`extract_signals()` 将其应用于历史所有日期
2. **前瞻偏差 #2**：`price_min/price_max` 从全量历史取极值，早期信号使用了未来价格

LLM agent 路径不受影响——估值数据通过 `fundamental_context` 注入 prompt 时仅用于当前日期，无前瞻偏差。

**恢复路径**：`IndexValuationRecordCache` 中存在逐日 PE/PB/PS 时间序列（`data/etf_valuation_cache/index_records/{index_code}.json`），待接入 `extract_signals()` 后可按日期计算滚动百分位，消除前瞻偏差。

## 回测评估

### 信号冷却期去重

趋势策略（bull_trend, shrink_pullback 等）在条件持续满足时会在连续交易日产生买入信号，导致信号数膨胀和收益相关性。去重规则：

- `signal_cooldown_days`：默认等于 `eval_window_days`（30交易日），建模"持有期内不再入场"
- 保留每个冷却窗口的第一个信号（最早入场点）
- 间隔计算：日历天 × 5/7 近似交易日（忽略节假日误差 <1 天）
- 可通过 `signal_cooldown_days=0` 恢复旧行为

### ATR 止损/止盈

每个买入信号自动计算止损/止盈价位：

- **止损**：`entry_price - 2 × ATR14`（约 2 倍真实波幅下方）
- **止盈**：`entry_price + 3 × ATR14`（1.5:1 盈亏比）
- ATR14 来自 `compute_all_indicators()` 预计算列
- 若信号日 ATR 不可用（NaN/None/≤0），止损止盈为 None，回退到窗口到期退出

### 前向评估窗口

默认 30 个交易日。从买入信号次日起，向前搜索：

- **止盈触发**：日最高价 ≥ take_profit → 模拟退出价 = take_profit
- **止损触发**：日最低价 ≤ stop_loss → 模拟退出价 = stop_loss
- **同日双触发**：first_hit = "ambiguous"，保守假设止损先触发
- **窗口到期**：未触发止盈止损 → 退出价 = 窗口末尾收盘价

### 评估结果

每个 BacktestResult 包含：
- `eval_status`: "completed" / "insufficient_data" / "error"
- `outcome`: "win" / "loss" / "neutral"（基于 neutral_band_pct 判定）
- `simulated_return_pct`: 模拟收益率（反映止损/止盈退出，非裸持有收益）
- `first_hit`: "stop_loss" / "take_profit" / "ambiguous" / "neither" / "window_end"
- `first_hit_trading_days`: 触发所需交易日数
- `hit_stop_loss` / `hit_take_profit`: 是否触发

### 汇总指标

- **胜率** = 盈利笔数 / (盈利 + 亏损) 笔数（中性结果不计入分母）
- **平均收益** = 所有已完成评估的平均 simulated_return_pct
- **最大回撤** = 信号级权益曲线的 peak-to-trough（将独立持仓期收益按时间序链式累乘，接受日历时间重叠近似）
- **Sharpe Ratio** = `√(252/H) × (mean(R_hp) - r_f × H / 252) / std(R_hp)`
  - R_hp 是 H 天（默认 30）持有期收益，非日收益
  - 年化因子 `√(252/H)` 和持有期无风险利率 `r_f × H / 252` 与持有期匹配
  - 信号间可能存在日历时间重叠，视为独立观测的近似

## 数据流（含 fundamental_context）

```
pipeline.py: _run_strategy_backtest()
    ↓  构造 fundamental_context = {'etf_valuation': {...}}
strategy_backtest_service.py: run_for_stock(code, fundamental_context=...)
    ↓
strategy_backtest_engine.py: backtest_single_strategy(code, sid, df, fundamental_context=...)
    ↓  1. compute_all_indicators(df)
    ↓  2. extractor.extract_signals(df, context=fundamental_context)
    ↓  3. 过滤 buy 信号 + 冷却期去重
    ↓  4. 对每个去重后信号: _evaluate_signal() → ATR 止损/止盈 + evaluate_single()
    ↓  5. 构建 BacktestResult 列表
backtest_repo.py: save_results_batch(results, replace_existing=force)
    ↓  策略回测按 (code, eval_window_days, engine_version, strategy_id) 删除旧行
strategy_backtest_service.py: _recompute_strategy_summary()
    ↓  BacktestEngine.compute_summary() + 实时 Sharpe / MaxDrawdown
```

## 已知陷阱

- **etf_valuation 回测前瞻偏差**：当前 fundamental_context 只含当日估值，历史回测不可用。LLM agent 路径不受影响。见 EtfValuationExtractor 章节
- **save_results_batch 替换条件**：策略回测 `analysis_history_id=NULL`，原有替换逻辑仅匹配 `analysis_history_id IN (non_null_ids)` 导致不生效。已新增按 `(code, eval_window_days, engine_version, strategy_id)` 删除 NULL-id 行的分支
- **BullTrend 卖出信号**：原 `elif ma5 < ma20` 在 `if ma5 >= ma10 >= ma20` 内部永远为 False。已修正为在多头排列外检测 MA5 下穿 MA20 死叉
- **胜率排除中性**：win_rate = win/(win+loss)，中性不计入分母。中性比例高时，百分比胜率可能误导
- **max_drawdown 信号级近似**：链式累乘假设独立持仓串行执行，实际日历时间可能重叠，回撤值为策略排名用近似
- **Sharpe 信号重叠近似**：若信号间存在日历时间重叠（冷却期=eval_window 可减少但无法完全消除），Sharpe 将重叠信号视为独立观测

## Changelog

- 2026-05-14 — 六项修复：(1) EtfValuationExtractor 回测路径返回空信号消除前瞻偏差，mode 从 full 改为 partial；(2) StrategyBacktestEngine 新增 signal_cooldown_days 冷却期去重；(3) _compute_sharpe_for_strategy() 修正持有期年化公式；(4) save_results_batch 修复策略回测 replace_existing 不生效；(5) BullTrendExtractor 卖出信号从死代码修正为 MA5 下穿 MA20 死叉；(6) _evaluate_signal() 新增 ATR14 止损/止盈 + hit_stop_loss/hit_take_profit 从 evaluation 读取
- 2026-05-04 — 新增 EtfValuationExtractor；SignalExtractor 接口扩展 context 参数
- 2026-05-04 — StrategyBacktestEngine 新增 fundamental_context 传递链
- 2026-04-30 — 策略回测引擎初始版本，11 个策略
