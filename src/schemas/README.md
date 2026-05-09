# src/schemas/ — 数据结构定义

Pydantic 模型和数据结构定义，用于 API 响应、报告格式等。

## 关键文件

| 文件 | 职责 |
|------|------|
| `report_schema.py` | 分析报告的数据结构定义 |

## 设计原则

- 使用 Pydantic 进行数据验证和序列化
- Schema 与 API schemas（`api/v1/schemas/`）互补：前者定义内部数据结构，后者定义 API 契约

## Changelog

- 2026-04-30 — 初始版本
