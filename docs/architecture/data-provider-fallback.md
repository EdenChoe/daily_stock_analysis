# 数据源适配与 Fallback — 设计文档

## 概述

数据获取层提供统一的数据接口，封装 Tushare、AkShare、BaoStock、YFinance、EFinance、LongBridge、PyTDX 等多数据源，通过优先级排序和自动 fallback 机制保证高可用。

核心代码：
- `data_provider/base.py` — `BaseFetcher` 抽象基类 + `DataFetcherManager` 调度器
- `data_provider/tushare_fetcher.py` — 主数据源（优先级最高）
- `data_provider/akshare_fetcher.py` — 免费开源数据源（主要 fallback）

## 架构

```
调用方（Pipeline / Service / API）
        ↓
DataFetcherManager.get_daily_data(code, ...)
        ↓  normalize_stock_code(code)
        ↓  按 source_order 遍历可用 Fetcher
        ├─ TushareFetcher._fetch_raw_data() → 成功 → normalize → 返回
        │                                     → 失败 ↓
        ├─ AkshareFetcher._fetch_raw_data()  → 成功 → normalize → 返回
        │                                     → 失败 ↓
        ├─ BaoStockFetcher._fetch_raw_data() → ...
        └─ ... (继续直到有数据或所有源耗尽)
```

## Fallback 机制

### 1. 数据获取 Fallback（get_daily_data）

Manager 按优先级遍历可用 Fetcher：
1. 调用 `fetcher.is_available()` 检查可用性（Token 是否配置、是否被熔断）
2. 调用 `fetcher._fetch_raw_data()` 获取原始数据
3. 成功则 normalize 返回；失败则继续下一个 Fetcher
4. 所有源都失败时返回 `None`

**特殊路由**：
- 美股：跳过常规优先级循环，直接选择 YFinance 或 LongBridge
- 港股实时行情：双源路由（Longbridge + AkShare），primary 和 secondary 互换补充
- ETF 成交量增强：三级 fallback（Tushare → AkShare → YFinance），详见下文

### 2. 实时行情 Fallback（get_realtime_quote）

采用"主源 + 补充"模式：
1. 从优先级最高的源获取行情数据
2. 对主源返回的字段，用次优源的值补充空缺字段（`_SUPPLEMENT_FIELDS` 控制哪些字段可补充）
3. 熔断器（Circuit Breaker）跟踪各源失败次数，超阈值后暂时禁用

### 3. 基本面数据聚合（get_fundamental_context）

按预算切开多个阶段：
1. 估值数据（realtime quote + index PE/PB）
2. 行业板块（belong_board）
3. 资金流向/龙虎榜（capital_flow / dragon_tiger）
4. 增长指标（growth metrics）
5. 盈利指标（earnings metrics）

每阶段消耗预算，预算耗尽则跳过后续阶段。

### 4. ETF 估值管线 Fallback

ETF 估值数据获取有独立的 fallback 和缓存策略，详见 `docs/architecture/etf-valuation.md`。

## 数据源优先级

| 数据类型 | 优先级顺序 | 说明 |
|---------|-----------|------|
| A 股日线 | Tushare → AkShare → BaoStock → EFinance | Tushare 配置 Token 后优先级最高 |
| 美股日线 | YFinance | 直接路由 |
| 港股日线 | Tushare → AkShare | 港股数据源有限 |
| 实时行情 | 主源 + 次源补充 | 取决于熔断器状态 |
| 基本面 | Tushare（优先） → AkShare | Tushare 优先提供资金流向/龙虎榜 |
| ETF 估值 | Tushare（全市场批量） | 独立管线 |

## 熔断与限流

### Tushare 限流

- 每分钟 API 调用配额（默认 500 次），通过 `_rate_limit_lock` 保护
- 调用失败时 `_release_rate_limit_slot()` 退还配额
- `batch_get_stock_daily_basic()` 受 `_daily_basic_sem` 信号量控制并发（默认跟随 `MAX_WORKERS`，全量重建时降为 2）

### AkShare 熔断

- 实时行情通过 `CircuitBreaker` 跟踪各子源（EM/Sina/Tencent）失败次数
- 失败超阈值后禁用该子源一段时间
- 模块级缓存（20 分钟 TTL）非线程安全

### Manager 层串行化

- `_call_fetcher_method()` 为每个 Fetcher 设置 `RLock`，确保同一 Fetcher 的方法调用串行化
- 批量分析时多个股票线程会争抢同一 Fetcher 的调用锁

## 关键设计细节

### 股票代码规范化（双重转换）

```
调用方 → Manager.normalize_stock_code("HK00700")
              → "00700.HK"（统一后缀格式）
         → TushareFetcher._convert_stock_code("00700.HK")
              → "00700.HK"（Tushare 格式）
         → AkshareFetcher._is_hk_code("00700.HK")
              → True → 内部转为 "00700"（AkShare 格式）
```

**陷阱**：代码被规范化两次（Manager 层 + Fetcher 层），新增 Fetcher 必须接收已规范化的代码。

### 成交量/额单位差异

| 数据源 | volume 单位 | amount 单位 | 转换 |
|--------|------------|------------|------|
| Tushare A 股 | 手 | 千元 | ×100 / ×1000 |
| Tushare 港股 | 股 | 元 | 无转换 |
| AkShare EM | 股 | 元 | 无转换 |
| Sina 实时 | 股 | 元 | 无转换 |
| Tencent 实时 | 手 | 元 | ×100 |

**陷阱**：A/H 股单位不同，`_normalize_data()` 中通过 `if not is_hk` 分支处理，漏掉则港股成交量膨胀 100 倍。

### 日期格式差异

| API 接口 | 日期格式 |
|---------|---------|
| Manager 层传参 | `YYYY-MM-DD` |
| Tushare API | `YYYYMMDD`（无连字符） |
| AkShare API | `YYYYMMDD`（无连字符） |
| 内部 DataFrame | `YYYY-MM-DD` |

所有 Fetcher 内部都有 `start_date.replace('-', '')` 转换。

## 已知陷阱

- **Sina/Tencent 行情字段位置硬编码**：`akshare_fetcher.py` 中字段按索引解析，上游 API 格式变化会静默解析出错误数据
- **`_SUPPLEMENT_FIELDS` 列表必须手动同步**：新增 `UnifiedRealtimeQuote` 字段后必须添加到此列表，否则字段永远不会被次优源补充
- **AkShare 模块级缓存无线程安全保护**：`_realtime_cache` 和 `_etf_realtime_cache` 是普通 dict
- **基本面预算消耗不均**：估值阶段可能消耗大部分预算，后续阶段直接 0 预算立即失败
- **`_is_missing_board_value()` 过于激进**：将 `"nan"`/`"none"`/`"null"`/`"na"`/`"n/a"` 都视为缺失，可能误吞合法数据
- **`_etf_index_cache` 无驱逐机制**：长期运行进程中缓存无限增长
- **双重常量不一致风险**：`base.py` 和各 fetcher 中 `_is_hk_market()`、`_is_etf_code()` 等工具函数有重复定义，逻辑必须保持同步

## ETF 成交量增强 Fallback

ETF 自身成交量仅反映产品申赎活跃度，不代表板块真实资金流向。需要用标的指数成交量替换：

```
Pipeline.analyze_stock()
    → DataFetcherManager.enrich_etf_volume_with_index(df, code)
        1. TushareFetcher.resolve_etf_index(code) → 解析 ETF→指数映射
        2. TushareFetcher.get_index_daily_data(index_code) → A/H 股指数日线
        3. AkshareFetcher.get_index_daily_data(index_code) → A/H 股指数 fallback
        4. YfinanceFetcher.get_index_daily_data(index_code) → 全球指数 fallback (NDX/SPX/N225)
        5. 三级均失败 → df.attrs['volume_unreliable'] = True → pipeline 终止趋势分析
```

### 指数数据源覆盖情况

| 指数代码 | 指数名称 | Tushare | AkShare | YFinance |
|---------|---------|---------|---------|-----------|
| 000016.SH | 上证50 | ✅ | ✅ (stock_zh_index_daily) | — |
| 980092.SZ | 国证自由现金流 | ❌ 空 | ✅ (stock_zh_index_daily) | — |
| 970070.SZ | 国证生物医药 | ❌ 空 | ✅ (stock_zh_index_daily) | — |
| HSTECH.HI | 恒生科技 | ❌ 空 | ✅ (stock_hk_index_daily_sina) | — |
| HSSCITI.HI | 恒生港股通科技 | ❌ 空 | ❌ 无映射 | — |
| NDX.NASDAQ | 纳斯达克100 | ❌ vol=nan | ❌ 不支持 | ✅ (^NDX) |
| SPTR500N.OTH | 标普500总回报 | ❌ vol=nan | ❌ 不支持 | ✅ (^GSPC) |
| N225.JT | 日经225 | ❌ vol=nan | ❌ 不支持 | ✅ (^N225) |

## Changelog

- 2026-05-10 — 新增 ETF 成交量增强三级 fallback 章节（Tushare → AkShare → YFinance → volume_unreliable），覆盖度表格
- 2026-05-10 — 初始版本：覆盖 Fallback 机制、优先级、熔断限流、数据规范化、已知陷阱