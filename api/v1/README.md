# api/v1/ — API v1 版本

API v1 的路由注册和版本化入口。

## 目录结构

| 子目录/文件 | 说明 |
|-------------|------|
| `router.py` | 路由注册中心：聚合所有 v1 端点的 `APIRouter`，统一挂载到 `/api/v1` |
| `endpoints/` | 端点实现：每个文件一组相关 API |
| `schemas/` | 请求/响应 Pydantic 模型定义 |

## 版本化策略

- URL 路径中包含版本号：`/api/v1/...`
- 新增不兼容变更时创建 `api/v2/`，保持 v1 向后兼容
- `router.py` 是唯一的聚合点，新增端点只需在此 import 并 include

## Changelog

- 2026-04-30 — 初始版本
