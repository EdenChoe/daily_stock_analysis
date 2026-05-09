# api/v1/endpoints/ — API 端点实现

FastAPI 路由处理函数，每个文件对应一组相关端点。

## 端点列表

| 文件 | 路径前缀 | 功能 |
|------|----------|------|
| `health.py` | `/api/v1/health` | 健康检查 |
| `analysis.py` | `/api/v1/analysis` | 分析任务管理 |
| `stocks.py` | `/api/v1/stocks` | 股票信息查询 |
| `portfolio.py` | `/api/v1/portfolio` | 投资组合管理 |
| `backtest.py` | `/api/v1/backtest` | 回测查询 |
| `history.py` | `/api/v1/history` | 历史记录 |
| `agent.py` | `/api/v1/agent` | Agent 交互 |
| `auth.py` | `/api/v1/auth` | 认证 |
| `system_config.py` | `/api/v1/system_config` | 系统配置 |
| `usage.py` | `/api/v1/usage` | 用量统计 |

## 设计规范

- 使用 FastAPI `APIRouter`，在 `api/app.py` 中注册
- 请求/响应模型定义在 `api/v1/schemas/` 中
- 通过 `api/deps.py` 注入依赖（数据库 session、配置等）

## Changelog

- 2026-04-30 — 初始版本
