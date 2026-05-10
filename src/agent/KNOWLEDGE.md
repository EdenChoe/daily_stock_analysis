# KNOWLEDGE — src/agent/

改代码必须知道什么。

## 修改备忘

- 改 Agent 编排逻辑（`orchestrator.py`）时，必须检查 `docs/architecture/agent-system.md` 的阶段描述是否同步
- 改 `executor.py` 的 `AGENT_SYSTEM_PROMPT` 时，必须同步检查 `src/schemas/report_schema.py` 的字段定义是否匹配（特别是 `dashboard` 嵌套结构和 `valuation_analysis` 字段）
- 改 `AgentContext` 的数据注入时，必须确认 `fundamental_context` 是否被 `_build_context()` 正确传递——2026-05-07 修过的 bug：预填充循环未包含 `fundamental_context`，导致 ETF 估值数据丢失
- 改 `_build_user_message()` 时，必须检查 Markdown 表格和 `系统已获取的指数估值数据` 格式是否与 LLM prompt 期望一致
- 改 DecisionAgent 的 `post_process()` 时，所有字段截断限制必须与 prompt 中的字符约束一致——但 LLM 不遵守字符约束，必须依赖硬截断保护
- 改 `call_with_tools` 签名时，必须确保 `max_tokens` 参数被显式传入 Agent 调用链——默认值可能只有 1024，Thinking mode 下 reasoning 消耗双倍 token
- 新增 Agent 时，必须在 `orchestrator.py` 的阶段定义中注册、在 `runner.py` 中注册工厂方法、在 `README.md` 和架构文档中更新 Agent 列表
- 改技能路由（`skills/router.py`）时，必须检查 `strategies/router.py` 兼容垫片是否仍能正确转发

## 踩坑记录

- **2026-05-08** — LLM 提示词字符限制不可靠：DecisionAgent prompt 中要求 `one_sentence: ≤ 30 characters`，但 LLM 输出 200+ 字符。加上 Thinking mode 的 reasoning 消耗输出 token，导致 `max_tokens` 耗尽、响应被截断（报告末尾出现 `…`）→ 根因：提示词约束 ≠ 硬保证，LLM 对字符数限制遵循率不稳定 → 正确做法：`post_process()` 中加硬截断（one_sentence≤100、analysis_summary≤400、risk_warning≤150、key_points≤60），`call_with_tools` 传入 `max_tokens=8192`
- **2026-05-08** — Agent 模式报告缺少 ETF 估值表：`_agent_result_to_analysis_result` 未传入 `fundamental_context` 构建 `market_snapshot` → 根因：Agent 结果转换路径遗漏了估值数据 → 正确做法：在结果转换时显式传入 `fundamental_context`
- **2026-05-07** — ETF 估值数据在多 Agent 模式下丢失：`orchestrator._build_context()` 的预填充循环未包含 `fundamental_context`，导致 Agent 收到的 prompt 中无估值信息 → 根因：新增字段到 `initial_context` 时忘记在复制逻辑中包含 → 正确做法：`_build_context()` 必须复制所有 `initial_context` 中的 key