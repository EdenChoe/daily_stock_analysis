# api/middlewares/ — API 中间件

FastAPI 中间件，处理请求前后的横切关注点。

## 中间件列表

| 文件 | 职责 |
|------|------|
| `auth.py` | 认证中间件：验证请求中的身份凭据 |
| `error_handler.py` | 全局异常处理：统一错误响应格式 |

## 设计要点

- 中间件通过 `api/app.py` 中的 `app.include_router()` 或 `app.middleware("http")` 注册
- 认证中间件从请求 Header 中提取 token，校验后注入用户信息到 request state
- 错误处理中间件捕获所有未处理的异常，返回统一的 JSON 错误格式（code + message）
- 中间件执行顺序：后注册的先执行（LIFO），认证应在错误处理之前

## Changelog

- 2026-05-08 — 补充设计要点：注册方式、执行顺序、错误响应格式
- 2026-04-30 — 初始版本
