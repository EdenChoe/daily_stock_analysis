# KNOWLEDGE — src/services/

改代码必须知道什么。

## 修改备忘

- 改 `strategy_backtest_service.py` 时，必须同步检查：
  1. `_compute_sharpe_for_strategy()` 的 `eval_window_days` 参数是否与调用方一致（持有期年化公式依赖此值）
  2. `_compute_max_drawdown_for_strategy()` 是信号级权益曲线近似（接受日历时间重叠），非真实时间序列回撤
  3. `get_all_summaries()` 返回的 `sharpe_ratio` 和 `max_drawdown_pct` 是实时计算（不存 DB），修改计算逻辑后旧查询自动生效
  4. `get_all_summaries()` 被 orchestrator/executor 的 `_inject_strategy_backtest()` 消费，LLM 用 `sharpe×0.5 + win_rate×0.5` 排名策略
- 改 `strategy_backtest_service.py` 新增/修改汇总指标时，必须同步更新 `docs/architecture/strategy-backtest.md` 的汇总指标章节
- 改 `backtest_repo.py` 的 `save_results_batch()` 时，必须覆盖两条路径：(1) LLM-advice 回测（analysis_history_id NOT NULL），(2) 策略回测（analysis_history_id IS NULL，按 code+strategy+window+version 删除）
- 改 `etf_valuation_service.py` 的算法时，必须同步更新 `docs/architecture/etf-valuation.md` 的方法论说明
- 改 `etf_valuation_service.py` 的输入参数或输出字段时，必须同步检查：
  1. `src/schemas/report_schema.py` 中 `EtfValuationResult` 的字段定义
  2. `src/agent/agents/` 中相关 Agent 的 prompt 模板
  3. `templates/` 中 Markdown 报告模板的估值表格格式
  4. `data_provider/` 中缓存调用接口
- 改 `etf_valuation_cache.py` 的缓存键逻辑时，注意基本面缓存键包含 `budget_seconds` 的 100ms 分桶——不同预算的调用不会共享缓存
- 改 `report_renderer.py` 或 Jinja2 模板中的报告格式时，必须同步检查 `notification.py` 中对应的 Python fallback 路径（两条渲染路径必须同时更新）
- 改 `notification.py` 的 `generate_dashboard_report`/`generate_brief_report`/`generate_wechat_dashboard` 签名时，必须同步更新 `pipeline.py` 中 `_generate_aggregate_report` 的传参
- 改 `one_sentence` 截断逻辑时，必须同步更新 5 个截断点：`decision_agent.py`（Agent 路径后处理）、`orchestrator.py`（fallback 生成）、`notification.py`（3 处格式渲染）；Jinja2 模板（`report_brief.j2`、`report_wechat.j2`）通过 `smart_truncate` 全局函数统一处理
- 改失败标的在报告中的展示位置时，注意现在有两条路径：Jinja2 模板（`report_markdown.j2` 等）在统计行后直接渲染；Python fallback（`notification.py`）也在统计行后渲染。两者必须保持一致
- 改 `image_stock_extractor.py` 的 `EXTRACT_PROMPT` 时，必须在 PR 描述中附完整最新 prompt（AGENTS.md 稳定性护栏要求）
- 改 `portfolio_service.py` 或 `portfolio_import_service.py` 时，必须同步检查 `PortfolioRepository` 的 `_invalidate_account_cache_in_session` 缓存无效化范围
- 改 `stock_service.py` 的股票代码格式处理时，必须确认 `normalize_stock_code()` 与 `data_provider/base.py` 的行为一致

- 改 `search_service.py` 新增搜索 Provider 时，必须同步更新 `SearchService.__init__` 参数列表、`get_search_service()` 工厂传参、`has_search_capability_enabled()` 判断、`pipeline.py` 传参、`bot/commands/market.py` 传参、`.env.example` 说明、`DEFAULT_PROVIDER_PRIORITY` 列表
- 改 `search_service.py` 的搜索引擎优先级时，注意 `DEFAULT_PROVIDER_PRIORITY` 类属性和 `search_provider_priority` 环境变量共同决定排序：`search_provider_priority` 显式配置时以配置为准，未配置时使用 `DEFAULT_PROVIDER_PRIORITY`；未列出的引擎按 `DEFAULT_PROVIDER_PRIORITY` 内的相对顺序排在最后
- 改 `search_service.py` 的 `SEARCH_ENABLED` 开关时，注意 `is_available` 属性和 `has_search_capability_enabled()` 都会检查此开关；`SEARCH_ENABLED=false` 时 `__init__` 直接返回，不初始化任何 Provider，`is_available` 返回 false
- 改 `QwenSearchProvider` 的响应解析逻辑时，注意 Qwen Responses API 输出格式不稳定：消息内容可能是 `**📰 标题**：格式` 或 `### 📰 新闻一：标题` 格式或编号列表格式，解析器必须兼容多种变体
- 改 `search_service.py` 时，注意 `web_search_call.action.sources` 仅返回 `url` 和 `type`，不包含 title/snippet；标题和摘要需从 `message.content[].text` 中解析
- 改 `QwenSearchProvider` 时，注意单次请求耗时约 60-120 秒，是搜索 Provider 中最慢的，测试时需设置足够 timeout
- **QwenSearch vs Anspire 耗时对比**：Anspire 平均 ~2.4s（1.3-3.8s），QwenSearch 平均 ~75s（72-80s），慢约 30 倍。QwenSearch 适合作为二级深度搜索（搜长文/深度分析），Anspire 适合快速大量拦截。默认优先级 `Anspire > Tavily > QwenSearch` 即此考量
- **QwenSearch API 方式**：调用阿里云百炼 Responses API（非标准 chat completions），通过 `tools: [web_search, web_extractor]` 触发联网搜索；响应格式为 Markdown 文本（非 JSON），标题格式为 `**📰 标题**：内容` 或 `### 📰 新闻一：标题`
- 改 `QwenSearchProvider` 时，必须确保 `SearchResult.published_date` 不为 None：`_filter_news_by_date` 会把 `published_date=None` 的结果全部 `drop_unknown` 丢弃，导致 `kept=0`。解析器从 snippet 中的中文日期（`2026年5月8日`、`5月8日`）和 URL 中的 ISO 日期（`/2026-05-07/`）提取日期；若仍无法提取，应设为当天日期而非 None
- 改 `search_comprehensive_intel()` 或 `search_stock_news()` 时，注意新增了 `index_name` 参数，`pipeline.py` 从 `fundamental_context['etf_valuation']['valuation']['index_name']` 提取并传入；若参数缺失，`resolve_etf_index_name` 自动 fallback 到静态映射或名称推导
- 改 `SearchService.resolve_etf_index_name()` 时：优先级为 pipeline 传入（来自 Tushare `etf_valuation`）> `US_INDEX_MAPPING` > ETF 名称推导（去掉 ETF/基金公司/联接 + 加"指数"后缀）。**禁止**新增任何 ETF→指数名的静态映射字典——历史静态映射已被证实全部错误（159825→半导体指数、517770→黄金指数），唯一可靠来源是 Tushare API 运行时数据
- 改 `src/agent/tools/search_tools.py` 的 `_handle_search_comprehensive_intel` 或 `_handle_search_stock_news` 时，必须在调用 `search_comprehensive_intel()` / `search_stock_news()` 时传入 `index_name` 参数（通过 `resolve_etf_index_name()` 获取）；否则 Agent 路径的 ETF 搜索会缺失指数名称
- 改 ETF 搜索相关逻辑时，注意 Agent 路径和 pipeline 路径是两条独立的搜索调用链：pipeline 路径从 `fundamental_context['etf_valuation']` 提取 `index_name` 传入；Agent 路径通过 `search_tools.py` 调用，需要自行调用 `resolve_etf_index_name()` 获取。两条路径必须分别验证
- 改 `score` 或评分逻辑时，必须考虑 `ENABLE_REALTIME_TECHNICAL_INDICATORS` 的影响——开启时同一天不同时间的 MA/MACD/RSI 会随盘中价格漂移，产生 5-8 分的技术指标差异，叠加 LLM 随机性和搜索差异可放大到 29 分
- 改估值守卫阈值时，必须注意 `_compute_percentiles` 的守卫**只看 PE_TTM 5Y**，不检查 3Y（3Y 对所有 ETF 都 ≤4，天然稀疏）；守卫按 PE 单一指标连坐 PB/PS/ROE，降低阈值是缓解手段而非根治

## 踩坑记录

- **2026-05-14** — Sharpe Ratio 持有期时间尺度错配：`_compute_sharpe_for_strategy()` 将 30 天持有期收益当作日收益，使用 `r_f/252` 和 `√252`，虚高约 5.5 倍 → 根因：收益时间尺度与公式参数不匹配 → 正确做法：持有期无风险利率 `r_f×H/252`，年化因子 `√(252/H)`。Sharpe 和 max_drawdown 均为实时计算不存 DB，修复后无需重跑回测
- **2026-05-14** — save_results_batch replace 对策略回测不生效：`replace_existing=True` 仅按 `analysis_history_id IN (non_null_ids)` 删除旧行，策略回测 id=NULL → 不匹配 → 旧行追加而非替换 → 根因：未覆盖 NULL-id 路径 → 正确做法：新增按 `(code, eval_window_days, engine_version, strategy_id)` 删除 analysis_history_id IS NULL 的旧行
- **2026-05-10** — PE TTM 5Y 样本量不足导致伪分位值：部分指数成分股季度利润表数据稀疏，全年仅 ~6 个 PE 数据点，计算的百分位统计意义极弱，会误导 LLM 决策 → 根因：样本量小但百分位仍被计算 → 正确做法：`_compute_percentiles` 末尾增加 n<10 守卫，全量清空 `current_pe/pb/ps/roe` 和 `percentiles`，追加 error 说明
- **2026-05-10** — `result.errors = errors` 覆盖 `_compute_percentileges` 已有 errors：在增加样本量守卫时，赋值语句覆盖了之前 append 的错误信息 → 根因：Python list 赋值是引用替换而非合并 → 正确做法：使用 `result.errors.extend(errors)` 或在对象构造后统一设置
- **2026-05-08** — 索引估值从权重日期驱动改为 daily_basic 驱动：原来每天仅有 n=5 个数据点（5 个权重日期），改为使用 daily_basic 每日数据后 n≈1200 → 根因：权重数据稀疏 → 正确做法：新增 `IndexValuationRecordCache` 持久化记录缓存，`calculate()` 从权重日期驱动改为 daily_basic 驱动
- **2026-05-07** — PE/PB/PS 分位点 look-ahead bias：权重日期匹配使用了未来财报期间的数据 → 根因：权重日期未按期间匹配财报 → 正确做法：权重日期匹配对应财报期间，三项指标分位点不再趋同
- **2026-05-10** — QwenSearchProvider `published_date=None` 导致全部结果被 `drop_unknown` 丢弃：`_filter_news_by_date()` 对 `published_date=None` 的结果计为 `drop_unknown` 并跳过，Qwen Responses API 不返回发布时间字段 → 根因：解析器未从 snippet/URL 中提取日期 → 正确做法：`_parse_markdown_results` 新增 URL 路径日期提取（`/YYYY/MM/DD/`）和 snippet 中文日期提取（`YYYY年M月D日`、`M月D日`），优先使用 URL 日期、其次 snippet 日期

- **2026-05-07** — per-stock 去重 bug：在合并后的 DataFrame 上 `drop_duplicates(subset=['end_date'])` 导致所有股票共享同一 end_date，37/41 的股票被丢弃 → 根因：全局去重不区分股票代码 → 正确做法：先按 `ts_code` 分组，每组内独立 `drop_duplicates`
- **2026-05-11** — 估值守卫阈值 n<10 过严导致 11/24 ETF 估值全空：PE 需季度利润表做 TTM 反推，大部分成分股仅年报有数据，5Y 内 PE 点 <10 触发守卫清空 PB/PS/ROE → 根因：守卫阈值过高且按 PE 单一指标连坐所有指标 → 正确做法：阈值从 10 降为 5，后续考虑按指标独立守卫 + 保留 current 值仅隐藏分位点
- **2026-05-11** — LLM 最终决策评分高度稳定（无搜索 + 休市时）：3 只 ETF 各跑 2 次，平均差异 1.7 分（159891: 76→75, 159883: 75→72, 515950: 71→72） → 确认此前观测到的 29 分波动主要来自实时盘中数据注入（`ENABLE_REALTIME_TECHNICAL_INDICATORS`）+ 新闻搜索结果差异 → `ENABLE_REALTIME_TECHNICAL_INDICATORS=false` 可消除技术指标漂移
- **2026-05-11** — `parse_env_bool` 假值集合不含 `flase`：`.env` 中 `SEARCH_ENABLED=flase`（拼写错误）被当作 truthy 处理，因为 `"flase" not in {"0","false","no","off"}` → 根因：`parse_env_bool` 采用 falsy 白名单而非 truthy 黑名单 → 潜在改进：对不在白名单的值打印 warning
- **2026-05-11** — 估值 3Y 窗口天然稀疏：TTM PE 依赖季度利润表去累计，大部分成分股仅有年报节点（1231）的数据，3 年内仅 ~4 个有效 PE 点，因此**所有 ETF 的 3Y n≤4 是正常现象**，守卫绝不应基于 3Y。3Y 分位在报告中显示为 `--` 是正确行为。
- **2026-05-11** — 搜索对 LLM 评分的影响验证方法：同只 ETF 连续跑两次对比（搜索已关闭 + 休市 → 仅测 LLM 随机性；搜索开启 + 休市 → 隔离搜索差异）。结论：无搜索 diff=1~3 分，有搜索 diff=6 分 → 搜索是评分波动主因。
- **2026-05-11** — 本地多轮测试时 API server 残留：`main.py` 完成后自动启动 API server 占用端口，阻塞后续运行。每次测试前需 `Stop-Process -Name python`。
- **2026-05-12** — `one_sentence` 截断导致语义不完整：LLM 生成的 `one_sentence` 常达 80-100 字，多处硬性 `[:97]+"..."` 截断会导致如"叠加20…"的半句话 → 根因：5 个截断点（`decision_agent.py`、`orchestrator.py`、`notification.py`×2、Jinja2 模板×2）使用字符级截断，不考虑标点边界 → 正确做法：新增 `smart_truncate()` 函数在标点边界截断，限制从 100 提升到 120；Prompt 中 `one_sentence` 字数限制从 30→50 字（Agent 路径从 50→80 字）
- **2026-05-12** — 失败标的隐藏在报告末尾：用户反馈分析失败的 ETF 不易发现，需翻到末尾才看到 → 正确做法：`failed_items` 从统计行末尾移到开头，统计行增加 `⚠️失败:N`；`_generate_failure_section` 的尾部追加逻辑改为在 `generate_dashboard_report`/`generate_brief_report` 内直接渲染