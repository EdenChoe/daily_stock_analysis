# KNOWLEDGE — data_provider/

改代码必须知道什么。

## 修改备忘

- 改 `STANDARD_COLUMNS`（`base.py`）时，必须同步检查所有 fetcher 的 `_normalize_data()` 方法，确保新列名被正确映射
- 改 `normalize_stock_code()`（`base.py`）时，必须检查所有 fetcher 的代码转换逻辑——代码被规范化两次（Manager 层 + fetcher 层），新增 fetcher 必须接收已规范化的代码
- 改 `UnifiedRealtimeQuote` 字段时，必须同步更新 `base.py` 中的 `_SUPPLEMENT_FIELDS` 列表，否则新字段永远不会被补充数据填充
- 改 Tushare 代码转换（`_convert_stock_code`、`_convert_hk_stock_code_for_tushare`）时，必须检查 ETF 估值管线中所有 TS code 构造路径
- 新增 fetcher 时，必须在 `_init_default_fetchers()` 中注册、设置优先级、更新 `_SUPPLEMENT_FIELDS`（如涉及实时行情）
- 改美股路由逻辑（`get_daily_data` 中 `source_order`）时，必须确认新的 source 在 `_init_default_fetchers` 中的优先级正确
- 改 akshare 列名映射时，必须验证 EM/Sina/Tencent 三种源的最新列名是否与代码一致——akshare 版本升级可能导致列名变化
- 改 `volume_ratio` 计算逻辑时，注意 BaseFetcher 的 `volume_ratio` 是位移比（当日 vs 前5日均量），不是盘中实时量比
- 改港股成交量/额时，注意 A 股有 ×100/×1000 的单位转换，港股没有
- **ETF 成交量增强 fallback 链**：`enrich_etf_volume_with_index()` 的调用顺序为 Tushare → AkShare → YFinance → 标记 `volume_unreliable`，pipeline 检测到此标记时返回 `AnalysisResult(success=False, error_message=...)` 终止该标的分析，`run()` 收集所有失败项并追加到通知报告末尾「⚠️ 分析失败标的」表格
- **AkShare 指数代码映射**：`_A_INDEX_SYMBOL_MAP` 和 `_HK_INDEX_SYMBOL_MAP` 中新增指数时，必须同步更新映射和测试
- **YFinance 全球指数映射**：`_GLOBAL_INDEX_YF_MAP` 映射 Tushare 全球指数代码到 YFinance ticker，新增指数时必须同步更新此映射和 `us_index_mapping.py`
- **海外指数（NDX/SPX/N225 等）**：YFinance 作为第三级 fallback；HSSCITI.HI 无免费数据源，确认不可获取

## 踩坑记录

- **2026-05-10** — 港股成交量单位：Tushare A 股 `volume` 单位是手（需 ×100）、`amount` 单位是千元（需 ×1000），港股数据无此转换。在 `_normalize_data` 中通过 `if not is_hk` 分支处理，漏掉此分支会导致港股成交量膨胀 100 倍 → 根因：A/H 股单位不同，正确做法是严格按市场分支处理
- **2026-05-10** — 日期格式地狱：Tushare 要求 `YYYYMMDD`（无连字符），akshare 的 `stock_zh_a_hist()` 也要求 `YYYYMMDD`，但 Manager 层传递 `YYYY-MM-DD`。所有 fetcher 内部都有 `start_date.replace('-', '')` 转换 → 根因：接口约定不一致，正确做法是在 Manager-fether 边界统一格式
- **2026-05-10** — Sina/Tencent 行情解析硬编码偏移量：字段位置是固定索引，上游 API 格式变化会静默解析出错误数据 → 正确做法：增加字段数量和基本合理性校验（如价格 > 0）
- **2026-05-10** — `_is_missing_board_value()` 过于激进：将 `"nan"`、`"none"`、`"null"`、`"na"`、`"n/a"`（不区分大小写）都视为缺失，可能误吞合法数据 → 正确做法：仅在已知的缺失标记范围内判断
- **2026-05-10** — AkShare 模块级缓存无线程安全保护：`_realtime_cache` 和 `_etf_realtime_cache` 是普通 dict，多线程并发访问可能竞态 → 根因：缺少 threading.Lock，正确做法是加锁或使用线程安全容器
- **2026-05-10** — ETF 估值管线中 `batch_get_stock_daily_basic` 按年分段请求，单年段失败会导致整批回退到逐股线程模式，消耗大量 API 配额 → 根因：无部分结果容错，正确做法是逐段容错保留成功部分
- **2026-05-10** — `_etf_index_cache` 无驱逐机制：长期运行进程中缓存会无限增长 → 根因：缺少 TTL 或 LRU 策略，正确做法是加 TTL 过期清理
- **2026-05-10** — ETF 成交量增强 fallback 设计：Tushare `index_daily` 对新指数（980092.SZ、970070.SZ）和港股指数（HSTECH.HI）返回空，AkShare `stock_zh_index_daily` 和 `stock_hk_index_daily_sina` 可获取成交量。修改后 fallback 链为 Tushare→AkShare→标记 `volume_unreliable`，pipeline 检测到标记时终止趋势分析而非使用不可靠数据
- **2026-05-10** — 6 只 ETF 标的指数成交量数据源覆盖情况：980092.SZ/970070.SZ（AkShare 可获取）、HSTECH.HI（AkShare Sina 可获取）、HSSCITI.HI（AkShare 无映射代码，确认不可获取）、NDX.NASDAQ/SPTR500N.OTH（YFinance 第三级 fallback 可获取）、N225.JT（YFinance 第三级 fallback 可获取）
- **2026-05-10** — ETF 成交量增强 fallback 链扩展为三级：Tushare → AkShare → YFinance。YFinance `_GLOBAL_INDEX_YF_MAP` 负责将 Tushare 全球指数代码（NDX.NASDAQ 等）映射到 YFinance ticker（^NDX 等），确保全球指数 ETF 的成交量可获取
- **2026-05-10** — 基本面预算消耗不均：`get_fundamental_context` 按优先级消费预算，如果估值（realtime quote）消耗过多时间，后续区块（growth, earnings）可能直接得到 0 预算而立即失败 → 根因：预算分配策略不感知阶段耗时，正确做法是为每阶段设定预算百分比或最低保障