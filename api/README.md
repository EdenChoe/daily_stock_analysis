# api/ — FastAPI REST API

基于 FastAPI 的 RESTful API 服务，为 Web 前端和外部调用提供接口。

## 目录结构

| 子目录 | 职责 |
|--------|------|
| `v1/endpoints/` | API v1 端点实现（9 个模块：agent、analysis、auth、backtest、health、history、portfolio、stocks、system_config、usage） |
| `v1/schemas/` | 请求/响应 Pydantic 模型（与 `src/schemas/` 互补：这里定义 API 契约，`src/schemas/` 定义内部数据结构） |
| `middlewares/` | 中间件（认证、全局异常处理） |

## 关键文件

| 文件 | 职责 |
|------|------|
| `app.py` | FastAPI 应用工厂：注册 CORS、AuthMiddleware、ErrorHandlerMiddleware、v1 路由、健康检查、SPA 静态文件回退 |
| `deps.py` | FastAPI 依赖注入：`get_db()`、`get_config_dep()`、`get_database_manager()`、`get_system_config_service()` |
| `v1/router.py` | 路由聚合：将 9 个子路由器挂载到 `/api/v1` |

## 端点列表

| 端点文件 | 路径前缀 | 功能 |
|----------|----------|------|
| `health.py` | `/api/v1/health` | 健康检查 |
| `analysis.py` | `/api/v1/analysis` | 分析任务管理（同步/异步/SSE 流式状态） |
| `stocks.py` | `/api/v1/stocks` | 股票行情、历史 K 线、图片提取、导入解析 |
| `portfolio.py` | `/api/v1/portfolio` | 投资组合 CRUD：账户、交易、现金账、公司行动、快照、风控、CSV 导入 |
| `backtest.py` | `/api/v1/backtest` | 回测运行、结果查询、绩效统计 |
| `history.py` | `/api/v1/history` | 历史分析列表、详情、关联新闻、Markdown 报告 |
| `agent.py` | `/api/v1/agent` | Agent 对话（同步/SSE 流式）、深度研究、技能/模型列表、会话管理 |
| `auth.py` | `/api/v1/auth` | 登录、登出、改密、认证状态、开关认证 |
| `system_config.py` | `/api/v1/system` | 系统配置 CRUD、校验、导出/导入、LLM 通道测试/发现 |
| `usage.py` | `/api/v1/usage` | LLM Token 用量统计 |

## 设计要点

- **认证中间件**：`AuthMiddleware` 始终注册，是否强制认证取决于 `is_auth_enabled()` 运行时检查；白名单路径 `/api/v1/auth/login`、`/api/v1/auth/status`、`/api/health` 等豁免认证
- **错误响应统一**：`ErrorHandlerMiddleware` 将所有未捕获异常转为 `{"error": "...", "message": "..."}` JSON 格式
- **SPA 回退**：非 API 路径回退到 `index.html`；API 404 返回 JSON 而非 HTML
- **异步任务队列**：分析接口支持 `async_mode`，任务状态通过 SSE 实时推送
- **批量去重**：批量分析自动去重，进行中的重复请求返回 409
- **前端资产检查**：`create_app()` 启动时校验 `index.html` 引用的 JS/CSS 文件是否存在，防止白屏

## 已知陷阱

- **修改端点时必须同步 `v1/schemas/`**：API schema 与内部 schema（`src/schemas/`）是两套独立体系，修改字段时两处都要改
- **SPA 回退与 API 404 冲突**：`app.py` 中静态文件挂载的 `mount` 顺序影响路由——`/api/v1` 路由必须在 StaticFiles 挂载之前注册，否则 API 404 会被 SPA 回退拦截
- **认证中间件与 CORS 顺序**：Starlette 中间件按注册顺序反向执行，`add_middleware(AuthMiddleware)` 和 `add_cors()` 的顺序影响预检请求是否需要认证

## Changelog

- 2026-05-10 — 补充设计要点、已知陷阱、端点详情
- 2026-04-30 — 初始版本
