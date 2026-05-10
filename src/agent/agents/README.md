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

## Changelog

- 2026-05-10 — RiskAgent 新增 `_inject_cached_data()` override：ETF/指数标的下排除 `fundamental_context`（PE/PB 分位数据）注入 LLM 上下文，防止估值数据泄露导致风控 LLM 产生虚假估值风险 flag
- 2026-05-09 — DecisionAgent post_process 修复 `str.get()` 崩溃：core_conclusion 字段 LLM 有时返回 str 而非 dict，新增 `isinstance(core_raw, dict)` 守卫，防止整个 Agent 报告 JSON 解析失败
- 2026-05-08 — DecisionAgent 修复 `one_sentence` 被 LLM 截断：提示词字符限制强化 + post_process 后处理硬截断保护
- 2026-05-06 — RiskAgent 支持 ETF/指数识别，仅执行技术面风控（跳过不适用维度）
- 2026-05-04 — DecisionAgent 支持 ETF 估值数据作为决策依据
- 2026-04-30 — 初始版本，5 个专业 Agent
