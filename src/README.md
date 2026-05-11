# src/ — 核心源码

项目后端核心逻辑所在，包含主流程编排、Agent 系统、业务服务、数据访问、工具函数等。

## 目录结构

| 子目录 | 职责 |
|--------|------|
| `core/` | 主流程编排、策略信号提取、回测引擎、技术指标计算 |
| `agent/` | 多 Agent 协作系统：编排器、专家 Agent、技能路由、工具注册 |
| `services/` | 业务服务层：ETF 估值、策略回测、投资组合、通知、搜索等 |
| `repositories/` | 数据访问层：封装数据库 CRUD 操作 |
| `data/` | 静态数据：股票名称映射、指数成分股 |
| `schemas/` | 数据结构定义（报告 Schema 等） |
| `utils/` | 通用工具函数 |
| `notification_sender/` | 多通道通知发送器（飞书、Telegram、钉钉、邮件等） |

## 关键顶层文件

| 文件 | 职责 |
|------|------|
| `config.py` | 全局配置加载，从 .env / 环境变量读取 |
| `storage.py` | 数据库连接管理、ORM 模型定义 |
| `analyzer.py` | LLM 分析器，调用 AI 模型生成分析报告 |
| `notification.py` | 通知服务，汇总分析结果并推送到各通道 |
| `stock_analyzer.py` | 技术面趋势分析器 |
| `market_analyzer.py` | 大盘分析器 |
| `scheduler.py` | 定时任务调度器 |
| `search_service.py` | 新闻/信息搜索服务 |

## 设计原则

- **分层清晰**：`core/` → `services/` → `repositories/`，上层可调用下层，反之不可
- **配置驱动**：所有可配置项通过 `Config` 类统一管理，不写死
- **失败降级**：各服务失败不拖垮主流程

## Changelog

- 2026-05-09 — stock_analyzer.py: `_analyze_volume()` 新增 volume_ratio_5d 异常值守卫 (0.01-100.0)，超出范围回退为 1.0，防止混合来源成交量单位导致虚假缩量信号
- 2026-05-09 — notification.py: 风控接管时追加解释文案，说明降级原因和对整体评估的保守影响
- 2026-05-09 — storage.py: record_llm_usage() 改为通过 _run_write_transaction() 写入，统一走 SQLite BEGIN IMMEDIATE + retry，消除绕过已有重试机制导致的 database lock 错误（5-15 次/轮）
- 2026-05-09 — repositories/backtest_repo.py: upsert_summary() 改为通过 _run_write_transaction() 写入，消除回测汇总 upsert 路径的 SQLite lock 并发竞争
- 2026-05-09 — config.py 新增 `tushare_daily_basic_max_concurrency` 配置，默认跟随 MAX_WORKERS，全量重建时降为 2
- 2026-05-07 — ETF 估值计算优化: 向量化替代 iterrows() + 权重日期对齐 + 删除 debug print，计算阶段 186s→4.5s（97%降低）
- 2026-05-07 — ETF 估值数据获取优化: income/balancesheet 改用 VIP 全市场批量接口，API 调用量降低 ~93%
- 2026-05-07 — ETF 估值缓存增强: income/balancesheet 增量缓存 + 预算检查点 + --rebuild-cache 全量重建
- 2026-05-08 — 新增 IndexValuationRecordCache 持久化记录缓存 + --full-recalculate 参数：增量获取数据 + 全量计算 + 放开超时
- 2026-05-04 — 新增 ETF 估值分位策略（etf_valuation），扩展 SignalExtractor 接口支持 fundamental_context
- 2026-04-30 — P0 ETF/指数估值分析集成，新增 EtfValuationService
- 2026-04-29 — 初始提交，日股分析系统上线
- 2026-05-11 — search_service.py: 新增 `search_enabled` 开关和 `search_provider_priority` 配置；搜索引擎初始化从硬编码 insert(0) 改为统一排序，默认优先级 Anspire > Tavily > QwenSearch > Bocha > Brave > SerpAPI > MiniMax > SearXNG
- 2026-05-11 — config.py: 新增 `search_enabled`（默认 true）和 `search_provider_priority`（默认 Anspire,Tavily,QwenSearch,...）配置项；`has_search_capability_enabled()` 现在检查 `search_enabled`
