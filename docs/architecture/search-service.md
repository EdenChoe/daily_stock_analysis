# 搜索服务架构 — 设计文档

## 概述

搜索服务提供股票新闻、情报和事件的多引擎搜索能力。支持 8 个搜索 Provider，通过可配置的优先级排序和自动 fallback 保证高可用；另有 3 种搜索调用模式适配不同场景。

核心代码：
- `src/search_service.py` — `SearchService` 调度器 + 各 `SearchProvider` 实现
- `src/agent/tools/search_tools.py` — Agent 路径搜索工具 handler
- `src/core/pipeline.py` — Pipeline 路径搜索调用

## 架构

```
调用方（Pipeline / Agent / Bot）
        ↓
SearchService.search_xxx()
        ↓  按 provider_priority 遍历
        ├─ Anspire (2-3s, 中文优化)  ──→ 成功 → 保留 → 继续尝试找更优
        ├─ Tavily  (2-3s, 全球覆盖)  ──→ 成功 → 保留 → 继续...
        ├─ QwenSearch (75s, 深度搜索) ──→ 成功 → 保留
        ├─ Bocha / Brave / SerpAPI / MiniMax / SearXNG
        ↓
filter → dedup → format → SearchResponse
```

## Provider 列表

| Provider | 类名 | 平均耗时 | 特点 | 配置方式 |
|----------|------|----------|------|----------|
| Anspire | `AnspireSearchProvider` | ~2.4s | 中文专用，快速大量拦截 | `ANSPIRE_API_KEYS` |
| Tavily | `TavilySearchProvider` | ~2-3s | 免费额度 1000 次/月 | `TAVILY_API_KEYS` |
| QwenSearch | `QwenSearchProvider` | ~75s | Responses API，深度长文搜索 | `QWEN_SEARCH_API_KEY` |
| Bocha | `BochaSearchProvider` | ~2-3s | 中文优化，AI 摘要 | `BOCHA_API_KEYS` |
| Brave | `BraveSearchProvider` | ~2-3s | 隐私优先 | `BRAVE_API_KEYS` |
| SerpAPI | `SerpAPISearchProvider` | ~2-3s | 100 次/月免费 | `SERPAPI_API_KEYS` |
| MiniMax | `MiniMaxSearchProvider` | ~3-5s | 结构化结果 | `MINIMAX_API_KEYS` |
| SearXNG | `SearXNGSearchProvider` | ~3-5s | 无配额，自建/公共实例 | `SEARXNG_BASE_URLS` |

## 3 种搜索调用模式

| 模式 | 方法 | 用途 | Fallback 逻辑 |
|------|------|------|--------------|
| 通用新闻搜索 | `search_stock_news()` | Pipeline 补充新闻上下文、Agent tool | 遍历所有 Provider，中文模式下取中文新闻最多的；`preferred_count >= max_results` 时提前返回 |
| 多维度情报搜索 | `search_comprehensive_intel()` | Pipeline Step 4 情报、Agent 决策辅助 | 轮换使用引擎（每个维度不同引擎），不做 fallback |
| 增强降级搜索 | `search_stock_price_fallback()` | 所有行情源失败时的兜底 | 多组关键词模板分别搜索，每个模板成功即跳下一模板 |

## 优先级与 Fallback

优先级由两层决定：
1. `SEARCH_PROVIDER_PRIORITY` 环境变量（逗号分隔，如 `Anspire,Tavily,QwenSearch`）
2. `DEFAULT_PROVIDER_PRIORITY` 类属性兜底（未在配置中列出的引擎按此顺序排在最后）

默认优先级：`Anspire > Tavily > QwenSearch > Bocha > Brave > SerpAPI > MiniMax > SearXNG`

设计原理：Anspire 快速（2.4s）处理大量中文新闻，Tavily 补充英文/国际新闻，QwenSearch 深度覆盖（75s 但能提取长文内容）。

## 关键配置

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `SEARCH_ENABLED` | `true` | `false` 完全关闭搜索，跳过所有 Provider 初始化 |
| `SEARCH_PROVIDER_PRIORITY` | 见上方默认 | 逗号分隔的 Provider 名称，从高到低 |
| `NEWS_MAX_AGE_DAYS` | 3 | 新闻最大时效 |
| `NEWS_STRATEGY_PROFILE` | `short` | ultra_short/short/medium/long |

## QwenSearch 实现细节

### API 方式
调用阿里云百炼 **Responses API**（`POST /compatible-mode/v1/responses`），不是标准 chat completions API。通过 `tools: [{type: "web_search"}, {type: "web_extractor"}]` 触发联网搜索和网页内容提取。

### 响应格式
Qwen Responses API 返回的是 Markdown 格式文本，不是 JSON。
- 标题格式：`**📰 标题**：内容` 或 `### 📰 新闻一：标题`
- URL 来源：`web_search_call.action.sources[]` 仅包含 `url` 和 `type` 字段
- 标题/摘要需从 `message.content[].text` Markdown 中解析

### 日期提取
Qwen 不返回 `published_date` 字段。`_parse_markdown_results()` 从以下来源提取：
1. URL 路径：`/2026/05/07/` 或 `2026-05-07` 格式
2. Snippet 中文日期：`2026年5月8日`、`5月8日`
3. Fallback：当天日期（而非 None，防止被 `drop_unknown` 丢弃）

### 性能
- 单次请求耗时 72-80s（平均值 ~75s），是 Anspire 的约 30 倍
- 原因：Qwen `web_search` + `web_extractor` 工具链需要先搜索 → 爬取网页 → 解析内容
- 最佳定位：作为**二级深度搜索**（搜长文、财报分析、行业深度），由 Anspire 做快速第一层拦截

## Agent 与 Pipeline 双路径

搜索服务有两条独立的调用链：
- **Pipeline 路径**：`src/core/pipeline.py` 直接调用 `SearchService` 方法，`index_name` 从 `fundamental_context['etf_valuation']['valuation']['index_name']` 提取（Tushare 运行时数据）
- **Agent 路径**：`src/agent/tools/search_tools.py` 的 handler 调用，需自行调用 `resolve_etf_index_name()` 推导 `index_name`

两条路径必须分别验证，修改任一路径的搜索逻辑时需同步检查另一路径。

## ETF 指数名称解析

`resolve_etf_index_name()` 三级 fallback：
1. Pipeline 传入的 Tushare `index_name`（最准确）
2. `US_INDEX_MAPPING` 静态映射（仅美股指数）
3. ETF 名称推导：去掉 ETF/基金公司/联接字样 → 加"指数"后缀

**禁止新增 ETF→指数名的静态映射字典**（历史静态映射已证实全部错误）。

## 已知陷阱

- **[QwenSearch 响应格式不稳定]**：返回内容可能是 Markdown 标题、编号列表或纯文本，解析器必须兼容所有变体。→ `_parse_qwen_response()` + `_parse_markdown_results()` 双解析器
- **[QwenSearch 超时风险]**：单次 75s，28 只 ETF × 7 维度可超 200 分钟 → 用优先级的快速引擎（Anspire 2.4s）在前排拦截，QwenSearch 居后
- **[published_date=None 导致结果丢弃]**：`_filter_news_by_date` 会把 `None` 日期结果全量 `drop_unknown` → 解析器必须从 URL/snippet 提取日期
- **[web_search_call.sources 无 title/snippet]**：误解该字段包含内容会导致空解析 → 标题和摘要从 `message.content[].text` 提取
- **[Agent/Pipeline 双路径不一致]**：修改搜索逻辑时只改一条路径会导致另一路径行为异常 → 两条路径都需更新 `search_tools.py` handler

## Changelog

- 2026-05-11 — 新增本文档，覆盖搜索服务架构、Provider 对比、QwenSearch 实现细节、双路径说明
- 2026-05-11 — 新增 `SEARCH_ENABLED` 和 `SEARCH_PROVIDER_PRIORITY` 配置项，Provider 排序从硬编码 `insert(0)` 改为优先级列表统一排序
- 2026-05-10 — QwenSearchProvider 接入，published_date=None 修复，ETF 搜索指数名称增强
