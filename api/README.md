# api/ — FastAPI REST API

基于 FastAPI 的 RESTful API 服务，为 Web 前端和外部调用提供接口。

## 目录结构

| 子目录 | 职责 |
|--------|------|
| `v1/endpoints/` | API v1 端点实现 |
| `v1/schemas/` | 请求/响应 Pydantic 模型 |
| `middlewares/` | 中间件（认证、错误处理） |

## 关键文件

| 文件 | 职责 |
|------|------|
| `app.py` | FastAPI 应用工厂，注册路由和中间件 |
| `deps.py` | 依赖注入（数据库 session、配置等） |

## 端点列表

| 端点文件 | 路径前缀 | 功能 |
|----------|----------|------|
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

## 中间件

| 文件 | 职责 |
|------|------|
| `auth.py` | 认证中间件：验证用户身份 |
| `error_handler.py` | 全局异常处理 |

## Changelog

- 2026-04-30 — 初始版本
