# KNOWLEDGE — src/services/

改代码必须知道什么。

## 修改备忘

- 改 `etf_valuation_service.py` 的算法时，必须同步更新 `docs/architecture/etf-valuation.md` 的方法论说明
- 改 `etf_valuation_service.py` 的输入参数或输出字段时，必须同步检查：
  1. `src/schemas/report_schema.py` 中 `EtfValuationResult` 的字段定义
  2. `src/agent/agents/` 中相关 Agent 的 prompt 模板
  3. `templates/` 中 Markdown 报告模板的估值表格格式
  4. `data_provider/` 中缓存调用接口
- 改 `etf_valuation_cache.py` 的缓存键逻辑时，注意基本面缓存键包含 `budget_seconds` 的 100ms 分桶——不同预算的调用不会共享缓存
- 改 `report_renderer.py` 的报告格式时，必须同步更新 API schema（`api/v1/schemas/`）和前端渲染逻辑
- 改 `image_stock_extractor.py` 的 `EXTRACT_PROMPT` 时，必须在 PR 描述中附完整最新 prompt（AGENTS.md 稳定性护栏要求）
- 改 `portfolio_service.py` 或 `portfolio_import_service.py` 时，必须同步检查 `PortfolioRepository` 的 `_invalidate_account_cache_in_session` 缓存无效化范围
- 改 `stock_service.py` 的股票代码格式处理时，必须确认 `normalize_stock_code()` 与 `data_provider/base.py` 的行为一致

## 踩坑记录

- **2026-05-10** — PE TTM 5Y 样本量不足导致伪分位值：部分指数成分股季度利润表数据稀疏，全年仅 ~6 个 PE 数据点，计算的百分位统计意义极弱，会误导 LLM 决策 → 根因：样本量小但百分位仍被计算 → 正确做法：`_compute_percentiles` 末尾增加 n<10 守卫，全量清空 `current_pe/pb/ps/roe` 和 `percentiles`，追加 error 说明
- **2026-05-10** — `result.errors = errors` 覆盖 `_compute_percentileges` 已有 errors：在增加样本量守卫时，赋值语句覆盖了之前 append 的错误信息 → 根因：Python list 赋值是引用替换而非合并 → 正确做法：使用 `result.errors.extend(errors)` 或在对象构造后统一设置
- **2026-05-08** — 索引估值从权重日期驱动改为 daily_basic 驱动：原来每天仅有 n=5 个数据点（5 个权重日期），改为使用 daily_basic 每日数据后 n≈1200 → 根因：权重数据稀疏 → 正确做法：新增 `IndexValuationRecordCache` 持久化记录缓存，`calculate()` 从权重日期驱动改为 daily_basic 驱动
- **2026-05-07** — PE/PB/PS 分位点 look-ahead bias：权重日期匹配使用了未来财报期间的数据 → 根因：权重日期未按期间匹配财报 → 正确做法：权重日期匹配对应财报期间，三项指标分位点不再趋同
- **2026-05-07** — per-stock 去重 bug：在合并后的 DataFrame 上 `drop_duplicates(subset=['end_date'])` 导致所有股票共享同一 end_date，37/41 的股票被丢弃 → 根因：全局去重不区分股票代码 → 正确做法：先按 `ts_code` 分组，每组内独立 `drop_duplicates`