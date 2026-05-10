# src/utils/ — 共享工具函数

提供跨模块使用的通用工具函数：分析元数据常量、数据归一化和解析辅助。

## 关键文件

| 文件 | 职责 |
|------|------|
| `analysis_metadata.py` | 定义 `SELECTION_SOURCES` 元组（`"manual"`/`"autocomplete"`/`"import"`/`"image"`）和 `SELECTION_SOURCE_PATTERN` 正则，用于追踪股票入选来源 |
| `data_processing.py` | 数据归一化和解析辅助：`_safe_float()`、`parse_json_field()`、`normalize_model_used()`、`extract_fundamental_context()` 等 |

## 设计要点

- `analysis_metadata.py` 被 API 层用于验证请求中的 `selection_source` 字段
- `data_processing.py` 主要服务于 Service 层处理原始基本面和上下文数据
- `extract_fundamental_context()` 有回退链：先尝试 `context_snapshot.enhanced_context.fundamental_context`，再尝试 `fallback_fundamental_payload`。两者都存在时快照版本优先
- `normalize_model_used()` 将占位值（`"unknown"`、`"error"`、`"none"`、`"null"`、`"n/a"`）统一转为 `None`

## 已知陷阱

- **`_safe_float()` 静默去 `%` 号**：处理 `"5.2%"` 时会返回 `5.2` 而非 `0.052`。调用方如果期望小数比例，必须自行除以 100
- **下划线前缀不是真的私有**：`_safe_float()`、`_non_empty_dict()`、`_normalize_belong_boards()` 等以 `_` 开头的函数实际被 `src/services/` 跨模块调用，下划线前缀具有误导性
- **`__init__.py` 为空**：导入必须使用完整路径如 `from src.utils.data_processing import extract_fundamental_context`，不能用 `from src.utils import ...`
- **`extract_fundamental_context` 回退行为**：如果快照和 fallback 都存在，快照版本静默优先，无合并逻辑

## Changelog

- 2026-05-10 — 补充设计要点、已知陷阱（_safe_float 百分号行为、下划线函数跨模块调用、__init__.py 为空、回退行为）
- 2026-04-30 — 初始版本