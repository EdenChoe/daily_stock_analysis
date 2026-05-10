# src/schemas/ — 数据结构定义

Pydantic 模型和数据结构定义，用于 LLM 输出验证和内部数据传递。与 `api/v1/schemas/` 互补：本目录定义 LLM 输出和内部结构的 schema，`api/v1/schemas/` 定义 API 请求/响应契约。

## 关键文件

| 文件 | 职责 |
|------|------|
| `report_schema.py` | **LLM 报告输出 schema**：定义 `AnalysisReportSchema` 及其嵌套结构（CoreConclusion、DataPerspective、BattlePlan、Dashboard 等） |
| `__init__.py` | 重新导出 `AnalysisReportSchema` |

## 设计要点

- `AnalysisReportSchema` 是 LLM JSON 输出的验证入口，与 `src/analyzer.py` 中的 `SYSTEM_PROMPT` 对齐
- Schema 分为两层：**扁平字段**（`trend_analysis`、`volume_analysis` 等自由文本）+ **嵌套 Dashboard**（`CoreConclusion`、`DataPerspective`、`BattlePlan` 等结构化数据）
- 使用 `ConfigDict(extra="allow")` 允许 LLM 输出携带额外字段，因为 LLM 可能产生 Schema 之外的内容
- `PricePosition`、`VolumeAnalysis`、`ChipStructure` 中的数值字段使用 `Optional[Union[int, float, str]]`，因为 LLM 可能返回字符串形式的数字（如 `"N/A"` 或 `"5.2%"`）
- 所有字段默认 `None`，业务逻辑必须处理字段缺失的情况

## 已知陷阱

- **`Union[int, float, str]` 陷阱**：LLM 经常返回字符串形式的数字，下游消费者必须使用 `_safe_float()` 或类似函数进行归一化，不能假设字段已经是数值类型
- **扁平字段与 Dashboard 重复**：同一概念（如成交量分析）同时出现在顶层 `volume_analysis`（自由文本）和 `dashboard.data_perspective.volume_analysis`（结构化）中。Dashboard 是权威数据源，扁平字段是早期 LLM prompt 的遗留
- **`extra="allow"` 的副作用**：拼写错误的字段名会被静默接受而非报错，下游必须检查 `None` 值而非依赖 Pydantic 拒绝未知字段
- **修改报告 schema 必须同步检查**：改 `report_schema.py` 的字段时，必须同步检查：
  1. `api/v1/schemas/` 对应的 API schema
  2. `src/agent/agents/decision_agent.py` 的 JSON Schema 定义
  3. `templates/` 的 Markdown 模板引用
  4. `src/analyzer.py` 的 SYSTEM_PROMPT 是否与新增字段匹配

## Changelog

- 2026-05-10 — 补充设计要点、已知陷阱（Union 类型、扁平/Dashboard 双层、extra="allow" 副作用、修改联动清单）
- 2026-04-30 — 初始版本