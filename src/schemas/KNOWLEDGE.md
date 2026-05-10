# KNOWLEDGE — src/schemas/

改代码必须知道什么。

## 修改备忘

- 改 `report_schema.py` 的任何字段时，必须同步检查：
  1. `api/v1/schemas/` 中对应的 API schema 定义
  2. `src/analyzer.py` 中 `SYSTEM_PROMPT` 的 JSON 格式要求是否匹配新字段
  3. `src/agent/agents/decision_agent.py` 中 `JSON Schema` 定义是否包含新字段
  4. `templates/` 中 Markdown 报告模板是否引用了被改/删的字段
  5. `src/utils/data_processing.py` 中的 `_safe_float()` 等归一化函数是否覆盖了新字段的类型转换需求
- 新增 `AnalysisReportSchema` 字段时，注意同时更新 `dashboard` 嵌套结构和扁平字段（如果两者都需要）
- 删除字段前必须确认 API 的 `extra="allow"` 配置下旧客户端不会崩溃——但 `extra="allow"` 不会删除旧字段的数据，只是不再强制校验
- 修改 `Optional[Union[int, float, str]]` 类型字段时，注意 LLM 返回值的不确定性——可能是数字、字符串、`"N/A"` 甚至是 `null`

## 踩坑记录

- **2026-05-10** — LLM 输出的数值字段返回字符串形式：`PricePosition` 中 `bias` 可能返回 `"0.5%"` 而非 `0.005`，`support_price` 可能返回 `"N/A"` 而非数字 → 根因：LLM 无法保证类型一致性 → 正确做法：所有 `Union[int, float, str]` 字段的下游消费者必须使用 `_safe_float()` 归一化，不能假设字段已经是数值类型
- **2026-05-10** — 扁平字段与 Dashboard 双层重复：`volume_analysis`（自由文本）和 `dashboard.data_perspective.volume_analysis`（结构化）表示同一概念 → 根因：早期 LLM prompt 输出自由文本，后来增加结构化 Dashboard → 正确做法：Dashboard 是权威数据源，扁平字段是遗留兼容层，新代码应优先使用 Dashboard 数据
- **2026-05-10** — `extra="allow"` 的副作用：拼写错误的字段名（如 `sentiment_socre` 代替 `sentiment_score`）会被静默接受而非报错，导致下游取到 `None` 值 → 根因：Pydantic `extra="allow"` 允许未知字段通过 → 正确做法：关键字段使用后置校验（如检查 `result.sentiment_score is not None`），不可依赖 Schema 拒绝未知字段