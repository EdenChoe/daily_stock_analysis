# src/services/ — 业务服务层

封装具体业务逻辑，被 `core/pipeline.py` 和 API 层调用。

## 关键文件

| 文件 | 职责 |
|------|------|
| `etf_valuation_service.py` | **ETF 估值计算**：采用"整体法"计算 ETF 对应指数的 PE/PB/PS，PE 使用 TTM 季度去累计法，含历史百分位（3Y/5Y/ALL） |
| `etf_valuation_cache.py` | ETF 估值数据缓存：缓存 daily_basic/income/balancesheet 等财务数据 + 指数结果缓存 + 记录缓存（IndexValuationRecordCache），减少 Tushare API 调用 |
| `index_indicator_config.py` | **指数估值指标配置**：按指数类型（上证50→PB、沪深300→PE、科创50→PS）确定主要估值指标 |
| `strategy_backtest_service.py` | **策略回测服务**：管理策略回测的完整生命周期，包括运行回测、保存结果、查询汇总 |
| `analysis_service.py` | 分析任务服务 |
| `backtest_service.py` | 通用回测服务 |
| `portfolio_service.py` | 投资组合管理 |
| `portfolio_import_service.py` | 投资组合导入（截图识别等） |
| `portfolio_risk_service.py` | 组合风险评估 |
| `stock_service.py` | 股票基础信息服务 |
| `history_service.py` | 历史分析记录服务 |
| `history_comparison_service.py` | 历史对比分析 |
| `history_loader.py` | 历史数据加载器 |
| `social_sentiment_service.py` | 社交舆情分析 |
| `report_renderer.py` | 报告渲染：Markdown → 格式化输出 |
| `image_stock_extractor.py` | 图片中的股票代码提取（OCR/LLM） |
| `name_to_code_resolver.py` | 股票名称 → 代码解析 |
| `system_config_service.py` | 系统配置管理服务 |
| `task_service.py` | 任务管理服务 |
| `task_queue.py` | 任务队列 |
| `agent_model_service.py` | Agent 模型配置服务 |
| `import_parser.py` | 导入数据解析 |
| `stock_code_utils.py` | 股票代码工具函数 |

## ETF 估值计算要点

PE 采用**整体法 + TTM**：`PE = Σ(成分股总市值_元) / Σ(TTM净利润_元)`

- PE 使用 TTM（Trailing 12 Months）季度去累计法：中国会计准则累计利润 → 单季度 → 最近 4 季度求和
- PB/PS 使用年度报告（`end_date` 以 `1231` 结尾），净资产为时点值、营收波动较小
- 市值单位转换：daily_basic 的 `total_mv` 为**万元**，需 × 10000 转为元
- Per-stock 去重：先按股票分组，再各自 `drop_duplicates`，**不能**在合并后的 DataFrame 上去重
- 覆盖率阈值：默认 50%，参与计算成分股权重合计必须达到此阈值
- 亏损股处理：负利润股票仍计入分母（减小分母），与其在指数中的经济权重一致
- 分位窗口：仅 3Y/5Y/ALL（已移除 1Y 窗口）

## 已知陷阱

- **Sharpe Ratio 持有期时间尺度**：`_compute_sharpe_for_strategy()` 已修正为持有期年化公式 `sqrt(252/H)` 和 `r_f*H/252`，但需注意 `simulated_return_pct` 是 H 天持有期收益（默认30天），非日收益 → 2026-05-14 修正
- **PE TTM 分位点样本量不足**：部分指数成分股季度利润表数据稀疏，全年仅 ~6 个 PE 数据点，计算的百分位统计意义极弱。`_compute_percentiles` 末尾有 n<10 守卫，清空所有估值指标
- **per-stock 去重**：在合并后的 DataFrame 上 `drop_duplicates(subset=['end_date'])` 会丢弃不同股票的同日期数据，必须按 `ts_code` 分组后各自去重
- **look-ahead bias**：权重日期匹配必须对应财报期间，否则会使用未来数据计算分位点
- **`result.errors = errors` 覆盖问题**：Python list 赋值是引用替换而非合并，追加错误时必须用 `extend` 而非 `=` 赋值

详细踩坑记录见 `KNOWLEDGE.md`，详细设计见 `docs/architecture/etf-valuation.md`。

## Changelog

- 2026-05-14 — strategy_backtest_service.py: _compute_sharpe_for_strategy() 修正持有期时间尺度（年化因子 sqrt(252/H)、无风险利率 r_f*H/252），修复原实现 ~5.5x 虚高；_compute_max_drawdown_for_strategy() 补充 docstring 说明信号级权益曲线近似；backtest_repo.py save_results_batch() 修复 replace_existing 对策略回测（analysis_history_id=NULL）不生效的问题
- 2026-05-10 — `_compute_percentiles` 新增 PE_TTM 5Y 样本量守卫：n<10 时清空所有估值指标（PE/PB/PS/ROE=null, percentiles={}），标记为无效估值数据，防止稀疏数据产生的伪分位值误导 LLM 决策；修复 `result.errors = errors` 覆盖 `_compute_percentiles` 已有 errors 的 bug
- 2026-05-08 — 新增 IndexValuationRecordCache 持久化记录缓存，calculate() 从权重日期驱动改为 daily_basic 驱动（n=5 → ~1200），支持增量计算
- 2026-05-07 — PE 改为 TTM 季度去累计法，PB/PS 保持年度法；移除 1Y 分位窗口
- 2026-05-07 — PE/PB/PS 分位点修复 look-ahead bias：权重日期按期间匹配财报
- 2026-05-04 — 修复 PE calculation bug：drop_duplicates 从合并 DataFrame 改为 per-stock 执行
- 2026-04-30 — 新增 EtfValuationService 和 EtfValuationCache

- 2026-05-11 — 估值守卫阈值从 n<10 降为 n<5，缓解 PE 数据稀疏导致的估值全空问题（11/24 ETF 受影响）；新增 debug 日志打印各指标各窗口 n 值
- 2026-05-11 — LLM 最终决策评分高度稳定：3 只 ETF 各跑 2 次（无搜索+休市），平均差异 1.7 分；确认此前 29 分波动主因来自实时数据注入 + 新闻搜索变异性
