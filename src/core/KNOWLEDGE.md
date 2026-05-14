# KNOWLEDGE — src/core/

改代码必须知道什么。

## 修改备忘

- 改 `strategy_signal.py` 新增/修改信号提取器时，必须同步检查：
  1. `SIGNAL_EXTRACTORS` 注册表是否已注册
  2. `STRATEGY_DISPLAY_NAMES` 是否有对应显示名
  3. `strategies/` 目录下是否有对应 YAML 文件（SkillAgent 需要）
  4. 信号重叠情况——条件持续满足时是否会产生连续买入信号？如果是，`signal_cooldown_days` 能否有效去重？
  5. `mode` 属性是否正确（full=完全可自动化 / partial=部分可自动化或回测存在已知偏差）
- 改 `strategy_backtest_engine.py` 时，必须同步检查：
  1. `_SIGNAL_TO_ADVICE` 映射是否覆盖新的 signal_type
  2. `_evaluate_signal()` 的 ATR 止损/止盈逻辑是否对新策略合理（默认 2×ATR 止损 / 3×ATR 止盈适用于趋势策略，反转策略可能需要不同参数）
  3. `signal_cooldown_days` 默认值（=eval_window_days）是否对新策略合理
- 改 `backtest_engine.py` 的 `evaluate_single()` 时，必须同步更新 `docs/architecture/strategy-backtest.md` 的评估逻辑描述
- 改 `backtest_engine.py` 的 `_classify_outcome()` 或 `neutral_band_pct` 默认值时，所有历史回测结果不可直接对比
- 改 `indicators.py` 新增指标时，必须确保 `compute_all_indicators()` 调用了新指标，否则 `strategy_signal.py` 的 `_prepare()` 和 `StrategyBacktestEngine` 都不会计算它
- 改 `pipeline.py` 的 `_run_strategy_backtest()` 时，注意它是 fire-and-forget（不阻塞分析流程），超时由 `strategy_backtest_timeout_seconds` 控制
- 改 `EtfValuationExtractor` 恢复回测能力时，必须先解决前瞻偏差问题（见踩坑记录），并在恢复后更新 `docs/architecture/strategy-backtest.md` 的 EtfValuationExtractor 章节

## 踩坑记录

- **2026-05-14** — ETF 估值策略回测前瞻偏差：`EtfValuationExtractor.extract_signals()` 存在两重前瞻偏差：(1) `composite_pct` 来自当前日期的 PE/PB/PS 百分位，应用于所有历史日期；(2) `price_min/price_max` 从全量历史取极值，早期信号使用了未来价格 → 根因：fundamental_context 仅提供当日估值快照，OHLCV 无法重建历史估值 → 正确做法：回测路径返回空信号；LLM agent 路径不受影响（估值数据仅用于当前日期）。恢复需要接入 IndexValuationRecordCache 逐日估值时间序列
- **2026-05-14** — 趋势策略信号重叠膨胀：bull_trend 在多头排列持续期间每日产出买入信号（如 2548 个信号中仅 7 个独立入场点），导致信号数/胜率/回撤全面失真 → 根因：回测模型假设"买入持有30天"，但未在持有期内抑制新信号 → 正确做法：新增 `signal_cooldown_days`（默认=eval_window_days=30），保留每个冷却窗口的首个信号
- **2026-05-14** — Sharpe Ratio 持有期时间尺度错配：`_compute_sharpe_for_strategy()` 将 30 天持有期收益当作日收益，使用 `r_f/252` 日无风险利率和 `√252` 日年化因子，虚高约 √30 ≈ 5.5 倍 → 根因：收益时间尺度与公式参数不匹配 → 正确做法：使用持有期匹配的 `r_f×H/252` 和 `√(252/H)` 年化因子
- **2026-05-14** — BullTrend 卖出信号死代码：原 `elif ma5 < ma20` 在 `if ma5 >= ma10 >= ma20` 内部，后者为 True 时 `ma5 < ma20` 永远不成立 → 根因：卖出逻辑写在买入条件分支内 → 正确做法：移至多头排列 else 分支，检测 MA5 下穿 MA20 死叉（前一日 MA5 ≥ MA20 且当日 MA5 < MA20）
- **2026-05-14** — 策略回测止损/止盈硬编码 None：`_evaluate_signal()` 传入 `stop_loss=None, take_profit=None`，`BacktestResult` 构建时 `hit_stop_loss=None, hit_take_profit=None` → 根因：最初实现未接入 ATR → 正确做法：`_compute_targets()` 用 ATR14 计算 SL/TP（entry±2/3×ATR），`hit_stop_loss`/`hit_take_profit` 从 evaluation dict 读取
- **2026-05-14** — save_results_batch replace 对策略回测不生效：`replace_existing=True` 时仅按 `analysis_history_id IN (non_null_ids)` 删除旧行，策略回测 `analysis_history_id=NULL`，条件不匹配 → 根因：未考虑 NULL-id 路径 → 正确做法：新增按 `(code, eval_window_days, engine_version, strategy_id)` 删除 analysis_history_id IS NULL 的旧行
