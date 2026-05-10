# data_provider/ — 多数据源适配层

统一的数据获取接口，封装多种数据源（Tushare、AkShare、BaoStock、YFinance 等），提供自动 fallback 机制。

## 关键文件

| 文件 | 职责 |
|------|------|
| `base.py` | **基类与接口**：定义 `DataFetcher` 抽象类、`DataFetcherManager` 调度器、股票代码标准化、Tushare 优先数据流（资金流向/龙虎榜） |
| `tushare_fetcher.py` | **Tushare 数据源**：主要数据源，提供 OHLCV、财务数据、指数权重、ETF 持仓、板块成分、资金流向、龙虎榜等 |
| `akshare_fetcher.py` | **AkShare 数据源**：免费开源数据源，作为主要 fallback |
| `baostock_fetcher.py` | **BaoStock 数据源**：证券宝数据源 |
| `efinance_fetcher.py` | **EFinance 数据源**：东方财富数据 |
| `yfinance_fetcher.py` | **YFinance 数据源**：美股数据主要来源 |
| `longbridge_fetcher.py` | **LongBridge 数据源**：港股/美股实时数据 |
| `pytdx_fetcher.py` | **PyTDX 数据源**：通达信数据接口 |
| `tickflow_fetcher.py` | **TickFlow 数据源**：另类数据 |
| `fundamental_adapter.py` | **基本面适配器**：统一不同数据源的基本面数据格式 |
| `realtime_types.py` | 实时行情数据类型定义 |
| `us_index_mapping.py` | 美股指数映射 |

## 架构

```
DataFetcherManager
  ├─ TushareFetcher (优先级最高)
  ├─ AkShareFetcher
  ├─ BaoStockFetcher
  ├─ YFinanceFetcher (美股)
  └─ ... (其他 fallback)
```

- Manager 按优先级依次尝试各数据源
- 每个 Fetcher 通过 `is_available()` 报告可用性
- 单一数据源失败不阻塞整体流程

## 已知陷阱

- **A/H 股成交量单位不同**：Tushare A 股 `volume` 是手（需 ×100）、`amount` 是千元（需 ×1000），港股无此转换。`_normalize_data` 中通过 `if not is_hk` 分支处理，漏掉则港股成交量膨胀 100 倍
- **代码被规范化两次**：Manager 层 `normalize_stock_code()` 先转换，各 Fetcher 内部再转换。新增 Fetcher 时必须接收已规范化的代码
- **ETF 成交量增强 fallback 链**：Tushare `index_daily` → AkShare（A 股用 `stock_zh_index_daily`，港股用 `stock_hk_index_daily_sina`）→ YFinance（全球指数 NDX/SPX/N225）→ 标记 `volume_unreliable`。若三者均失败，DataFrame 标记 `volume_unreliable=True`，pipeline 据此终止趋势分析
- **ETF 指数数据源覆盖**：980092.SZ/970070.SZ（AkShare 可获取）、HSTECH.HI（AkShare Sina 可获取）、HSSCITI.HI（无免费数据源，不可获取）、NDX.NASDAQ/SPTR500N.OTH/N225.JT（YFinance fallback 可获取）
- **`_SUPPLEMENT_FIELDS` 必须手动同步**：新增 `UnifiedRealtimeQuote` 字段后必须添加到此列表
- **AkShare 模块级缓存无线程安全保护**：`_realtime_cache` 和 `_etf_realtime_cache` 是普通 dict

详细踩坑记录见 `KNOWLEDGE.md`，详细设计见 `docs/architecture/data-provider-fallback.md`。

## Changelog

- 2026-05-10 — base.py: income/balancesheet 缓存覆盖度采样修复：从单只股票（a_codes[0]）改为多只采样（5-6 只）取缓存日期的并集，避免单只股数据完整导致误判"全量缓存命中"而跳过 API 拉取（Issue: 399967 pe_n=6）；--full-recalculate 时也强制重取 income/balancesheet（此前仅 force_rebuild 触发全量拉取）
- 2026-05-09 — base.py: get_capital_flow_context() 和 get_dragon_tiger_context() 入口新增 _is_etf_code() 守卫，防止 ETF 代码被作为个股传入底层 API（此前仅在 get_fundamental_context() 层面做了 shortcut，这两个公开接口也可被独立调用）
- 2026-05-09 — tushare_fetcher.py 新增 BoundedSemaphore 控制 batch_get_stock_daily_basic() 并发上限，跟随 MAX_WORKERS 默认值，--full-recalculate/--rebuild-cache 时降为 2，缓解多 ETF 并发争抢 Tushare API
- 2026-05-08 — base.py 新增 Tushare 优先数据流：_try_tushare_capital_flow / _try_tushare_dragon_tiger，资金流向/龙虎榜优先走 Tushare，失败回退 akshare
- 2026-05-08 — tushare_fetcher.py 新增 get_belong_board() / get_capital_flow() / get_dragon_tiger_flag()，板块成分/资金流向/龙虎榜全部可由 Tushare 提供
- 2026-05-08 — tushare_fetcher.py 新增 _release_rate_limit_slot()，API 失败后退还配额计数器
- 2026-05-08 — tushare_fetcher.py @retry 装饰器加入 RateLimitError，限流时自动指数退避重试
- 2026-05-07 — tushare_fetcher.py: income/balancesheet 改用 income_vip/balancesheet_vip 全市场批量接口，节省 ~93% API 调用
- 2026-05-07 — tushare_fetcher.py: 速率限制默认值 80 → 500（最高配额）
- 2026-05-07 — base.py get_etf_valuation(): income/balancesheet 增量缓存 + 中间预算检查点 + force_rebuild_cache 跳过缓存逻辑
- 2026-05-08 — base.py get_etf_valuation(): 支持 --full-recalculate 增量获取数据 + 全量计算；index_daily 返回空时新增 warning；balancesheet_vip 未来日期修复
- 2026-05-10 — base.py: ETF 成交量增强 fallback 链扩展为三级（Tushare → AkShare → YFinance），YFinance 新增 get_index_daily_data() 获取全球指数日线数据
- 2026-05-10 — yfinance_fetcher.py: 新增 _GLOBAL_INDEX_YF_MAP 和 get_index_daily_data()，支持 NDX.NASDAQ/SPTR500N.OTH/N225.JT 全球指数 fallback
- 2026-05-10 — us_index_mapping.py: 新增 N225（日经225指数）映射
- 2026-05-06 — tushare_fetcher.py 新增 get_index_daily_data()，支持获取标的指数日线数据用于 ETF 成交量增强
- 2026-05-04 — base.py 修改：ETF 估值数据获取增强
- 2026-04-30 — 新增 fundamental_adapter.py，统一基本面数据接口
