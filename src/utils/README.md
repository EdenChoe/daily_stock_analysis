# src/utils/ — 工具函数

通用辅助函数，不依赖具体业务逻辑。

## 关键文件

| 文件 | 职责 |
|------|------|
| `data_processing.py` | 数据处理工具：DataFrame 操作、数据清洗、格式转换 |
| `analysis_metadata.py` | 分析元数据处理 |

## 设计原则

- 纯工具函数，无副作用
- 不依赖 Service/Repository 层
- 可被任何模块安全调用

## Changelog

- 2026-04-30 — 初始版本
