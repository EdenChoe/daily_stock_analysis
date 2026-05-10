# src/agent/agents/ — 专业 Agent 实现

每个 Agent 负责一个分析维度，由 Orchestrator 统一调度。

## Agent 列表

| 文件 | Agent | 职责 |
|------|-------|------|
| `base_agent.py` | BaseAgent | 所有 Agent 的基类，包含 LLM 调用、工具使用等通用逻辑 |
| `technical_agent.py` | TechnicalAgent | 技术面分析：趋势、均线、指标、形态识别 |
| `intel_agent.py` | IntelAgent | 情报分析：新闻检索、公告解读、舆情分析 |
| `decision_agent.py` | DecisionAgent | 综合决策：汇总各维度分析，给出最终买卖建议 |
| `portfolio_agent.py` | PortfolioAgent | 组合分析：持仓结构、行业分布、相关性 |
| `risk_agent.py` | RiskAgent | 风险分析：个股全面风控（7维度），ETF/指数仅技术面风控 |

## Agent 接口

```
class BaseAgent:
    def analyze(self, context: AgentContext) -> AgentResult:
        """执行分析，返回结构化结果"""
```

## 已知陷阱

- **RiskAgent ETF 数据泄露**：`BaseAgent._inject_cached_data()` 默认将所有 `ctx.data` 注入 LLM 上下文。ETF/指数下 `fundamental_context`（PE/PB 分位数据）即使 prompt 明确要求忽略，仍会占据上下文窗口并可能偏差 LLM 判断。RiskAgent 已 override 该方法排除此字段，新增 Agent 时需评估是否也需类似过滤。
- **DecisionAgent `core_conclusion` 类型不稳定**：LLM 有时返回 str 而非 dict，`str.get()` 会触发 AttributeError 导致整个 JSON 解析失败。`post_process` 已加 `isinstance(core_raw, dict)` 守卫，但根本原因是 prompt 约束不足。
- **LLM 字符限制不可靠**：prompt 中的字符限制（如 `≤50 chars`）仅是建议，LLM 经常超限。post_process 的硬截断是必要的安全网，但截断添加的 `"..."` 会在通知中呈现为截断标记。两类限制应保持一致。

## Changelog

- 2026-05-10 — DecisionAgent prompt 新增买卖点估值隔离规则：ideal_buy/stop_loss 必须来自技术分析，不得参考 PE/PB 分位值；`operation_advice` 规范化：超 30 字的操作建议退回信号映射，防止邮件摘要行过长
- 2026-05-10 — RiskAgent 新增 `_inject_cached_data()` override：ETF/指数标的下排除 `fundamental_context`（PE/PB 分位数据）注入 LLM 上下文，防止估值数据泄露导致风控 LLM 产生虚假估值风险 flag
- 2026-05-09 — DecisionAgent post_process 修复 `str.get()` 崩溃：core_conclusion 字段 LLM 有时返回 str 而非 dict，新增 `isinstance(core_raw, dict)` 守卫，防止整个 Agent 报告 JSON 解析失败
- 2026-05-08 — DecisionAgent 修复 `one_sentence` 被 LLM 截断：提示词字符限制强化 + post_process 后处理硬截断保护
- 2026-05-06 — RiskAgent 支持 ETF/指数识别，仅执行技术面风控（跳过不适用维度）
- 2026-05-04 — DecisionAgent 支持 ETF 估值数据作为决策依据
- 2026-04-30 — 初始版本，5 个专业 Agent
