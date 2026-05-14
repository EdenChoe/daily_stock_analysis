# src/core/ — 核心业务逻辑

主流程编排、策略信号提取、回测引擎、技术指标计算等核心功能。

## 关键文件

| 文件 | 职责 |
|------|------|
| `pipeline.py` | **主分析流水线**：协调数据抓取 → 技术分析 → 新闻搜索 → LLM 分析 → 报告生成 → 通知推送的全流程 |
| `strategy_signal.py` | **策略信号提取器**：定义 12 个策略的信号规则（均线、MACD、RSI、布林带等），每个策略将 OHLCV 数据转化为 buy/sell/hold 信号 |
| `strategy_backtest_engine.py` | **策略回测引擎**：对每个策略的历史信号进行前向评估（forward testing），计算胜率、平均收益、最大回撤 |
| `backtest_engine.py` | **底层回测引擎**：单个买卖建议的前向模拟评估 |
| `indicators.py` | **技术指标计算**：MA、MACD、RSI、布林带、ATR、斐波那契等 |
| `market_profile.py` | 大盘画像分析 |
| `market_review.py` | 大盘回顾生成 |
| `market_strategy.py` | 市场策略配置 |
| `debug_report.py` | 调试报告生成器（供 debug_valuation.py 使用） |
| `trading_calendar.py` | 交易日历：判断交易日、市场开盘状态、交易时段检测与收盘判断 (`is_market_session_ended`, `get_market_session_status`) |
| `config_manager.py` | 配置管理器 |
| `config_registry.py` | 配置注册表 |

## 策略体系

当前 12 个策略，按 mode 分类：

- **full**（信号规则完全可自动化）：bull_trend, ma_golden_cross, volume_breakout, shrink_pullback, bottom_volume, one_yang_three_yin
- **partial**（只部分可自动化）：etf_valuation（回测路径存在前瞻偏差，当前返回空信号）, rsi_oversold, macd_divergence, bollinger_support, fibonacci_support, support_resistance

每个策略实现 `SignalExtractor` 接口：
```
extract_signals(df, context=None) -> List[SignalResult]
```

## 设计要点

- **策略信号与回测分离**：`strategy_signal.py` 负责规则逻辑，`strategy_backtest_engine.py` 负责评估
- **信号冷却期去重**：`StrategyBacktestEngine` 默认在买入信号间施加 `eval_window_days`（30天）冷却期，防止趋势策略连续触发导致的信号膨胀和收益相关性
- **fundamental_context**：ETF 估值等基本面数据通过 context 参数注入策略提取器
- **中性带（neutral band）**：±2% 默认阈值，避免小额浮动的噪声信号

## 已知陷阱

- **ETF 估值策略前瞻偏差**：`EtfValuationExtractor` 在回测路径下返回空信号。原因：(1) `composite_pct` 来自当前日期的 PE/PB/PS 百分位，应用于历史所有日期构成前瞻偏差；(2) `price_min/max` 从全量历史取极值，早期信号使用了未来价格。LLM agent 路径不受影响（估值数据仅用于当前日期）。待 IndexValuationRecordCache 逐日估值数据接入后可恢复回测 → 2026-05-14
- **信号重叠膨胀**：趋势策略（bull_trend, shrink_pullback 等）条件持续满足时在连续交易日产生买入信号，导致信号数虚高、胜率虚高。已通过 `signal_cooldown_days` 冷却期过滤修复 → 2026-05-14
- **Sharpe Ratio 时间尺度错配**：`_compute_sharpe_for_strategy()` 将30天持有期收益当作日收益计算，虚高约 √30 ≈ 5.5 倍。已修正年化因子和无风险利率 → 2026-05-14
- **BullTrend 卖出信号曾为死代码**：原 `elif ma5 < ma20` 在 `if ma5 >= ma10 >= ma20` 内部永远为 False，已修正为在多头排列外检测 MA5 下穿 MA20 死叉 → 2026-05-14
- **策略回测止损/止盈**：`_evaluate_signal()` 新增 ATR14 止损（entry-2×ATR）/止盈（entry+3×ATR），`simulated_return_pct` 反映风控后的实际退出收益 → 2026-05-14
- **fundamental_context 注入遗漏**：修改 `_build_context()` 或 `initial_context` 传递逻辑时，必须确保 `fundamental_context` 被包含在复制循环中——2026-05-07 曾因此导致 Agent 模式报告缺失 ETF 估值数据
- **策略中性带参数影响回测**：±2% 的中性带阈值直接影响买入/卖出信号的触发条件，修改此参数会使历史回测结果不可比
- **分析失败追踪**：`analyze_stock` / `process_single_stock` 不再对异常和 volume_unreliable 返回 `None`，改为返回 `AnalysisResult(success=False, error_message=...)`。`run()` 收集失败项到 `failed_items`，追加到通知报告末尾，确保用户知晓哪些标的未完成分析及原因

## Changelog

- 2026-05-14 — 策略回测三个 P0 修复：(1) EtfValuationExtractor 回测路径返回空信号消除前瞻偏差，mode 从 full 改为 partial；(2) StrategyBacktestEngine 新增 signal_cooldown_days 冷却期去重，默认等于 eval_window_days（30交易日），防止趋势策略信号重叠膨胀；(3) _compute_sharpe_for_strategy() 修正持有期年化因子 sqrt(252/H) 和无风险利率 r_f*H/252，修复 ~5.5x 虚高问题
- 2026-05-14 — 额外修复：(1) save_results_batch replace_existing 对策略回测（analysis_history_id=NULL）不生效，新增按 (code, eval_window_days, engine_version, strategy_id) 删除旧行的逻辑；(2) BullTrendExtractor 卖出信号死代码修正——移至多头排列外检测 MA5 下穿 MA20 死叉；(3) _evaluate_signal() 新增 ATR14 止损/止盈（entry-2×ATR / entry+3×ATR），hit_stop_loss/hit_take_profit 从 evaluation dict 读取而非硬编码 None
- 2026-05-12 — trading_calendar.py: 新增 `MARKET_SESSIONS` 交易时段定义 + `is_market_session_ended()` / `get_market_session_status()` 函数；盘中监控使用这些函数判断交易时段，休市期休眠而非退出
- 2026-05-10 — pipeline.py: 成交量不可靠时 `analyze_stock` 不再返回 `None`，改为返回 `AnalysisResult(success=False)` 携带失败原因；`run()` 新增 `failed_items` 收集，在通知报告中追加「分析失败标的」段落列出失败代码、名称、原因
- 2026-05-09 — pipeline.py: `_agent_result_to_analysis_result()` 新增 `result.risk_warning` 字段传播，Agent 模式报告不再丢失风控覆盖警告
- 2026-05-08 — pipeline.py `_agent_result_to_analysis_result` 新增 `fundamental_context` 参数，构建 `market_snapshot` 供 Agent 模式报告使用
- 2026-05-07 — pipeline.py: ETF 估值超时 30s → 90s，新增 --rebuild-cache 参数支持全量缓存重建
- 2026-05-08 — 新增 --full-recalculate 参数：增量获取数据 + 全量计算 + 放开超时
- 2026-05-06 — pipeline.py 新增 _enrich_etf_volume_with_index()，ETF 技术分析使用标的指数成交量替换 ETF 自身成交量
- 2026-05-04 — 新增 EtfValuationExtractor（第 12 策略），扩展 SignalExtractor 接口支持 context
- 2026-05-04 — StrategyBacktestEngine 新增 fundamental_context 参数传递
- 2026-04-30 — 新增 strategy_backtest_engine.py，整合策略回测能力
