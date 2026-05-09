# api/v1/schemas/ — API 数据模型

Pydantic 模型定义，用于 API 请求验证和响应序列化。

## 文件列表

| 文件 | 对应端点 |
|------|----------|
| `analysis.py` | 分析相关请求/响应 |
| `backtest.py` | 回测相关 |
| `stocks.py` | 股票查询 |
| `portfolio.py` | 投资组合 |
| `history.py` | 历史记录 |
| `system_config.py` | 系统配置 |
| `usage.py` | 用量统计 |
| `common.py` | 通用模型（分页、错误响应等） |

## 与 src/schemas/ 的区别

- `api/v1/schemas/` — API 层契约，定义 HTTP 请求/响应的形状
- `src/schemas/` — 内部数据结构，如报告 Schema

## Changelog

- 2026-04-30 — 初始版本
