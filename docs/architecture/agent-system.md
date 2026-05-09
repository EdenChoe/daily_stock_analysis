# Agent 系统 — 设计文档

## 概述

多 Agent 协作系统，将股票分析任务分解给多个专业 Agent 协同完成，由编排器统一调度。

核心代码：
- `src/agent/orchestrator.py` — 编排器
- `src/agent/executor.py` — 执行器
- `src/agent/runner.py` — 运行入口
- `src/agent/factory.py` — Agent 工厂
- `src/agent/agents/` — 专业 Agent 实现
- `src/agent/skills/` — 技能系统
- `src/agent/tools/` — 工具注册表

## 架构

```
Runner (入口)
    ↓
Orchestrator (编排)
    ↓  决定调用哪些 Agent
Executor (执行)
    ↓  阶段 1: Technical (先行，产出观点驱动技能路由)
    ↓  阶段 2: 并行组 (ThreadPoolExecutor, 各 Agent 写入独立 context key)
    ├─ IntelAgent      → 情报分析 (tools: 新闻搜索、舆情)
    ├─ RiskAgent       → 风控分析 (tools: 波动率、回撤)
    ├─ SkillAgent_1    → 策略技能 1 (如 bull_trend)
    ├─ SkillAgent_2    → 策略技能 2 (如 chan_theory)
    └─ ...             → 更多策略技能
    ↓  阶段 3: Decision (汇总所有 Agent 结果, 给出最终判断)
Aggregator (聚合)
    ↓  汇总 Agent 结果
→ 最终分析报告
```

## 核心组件

### Orchestrator（编排器）

- 根据股票类型（A 股/港股/美股/ETF）和上下文决定调用哪些 Agent
- 管理 Agent 间的依赖关系（DecisionAgent 依赖其他 Agent 的结果）
- 注入 fundamental_context（ETF 估值数据等）到 Agent 上下文

### Executor（执行器）

- **阶段 1**：Technical 先行执行，产出趋势观点用于技能路由
- **阶段 2**：Intel、Risk、各 Skill Agent 通过 ThreadPoolExecutor 并发执行（各 Agent 写入独立 context key，GIL 保证原子性，无需锁）
- **阶段 3**：Decision 最后执行，汇总所有 Agent 意见
- 异常隔离：非关键 Agent（intel/risk/skills）失败不中断管线

### Agent 基类

```python
class BaseAgent:
    def analyze(self, context: AgentContext) -> AgentResult:
        """执行分析，返回结构化结果"""
```

每个 Agent 可以：
- 调用 LLM（通过 `llm_adapter.py`）
- 调用工具（通过 `tools/` 注册表）
- 读取 context 中的数据和前置 Agent 的结果

### 技能系统 (Skills)

比 Agent 更细粒度的可插拔能力单元：
- 技能通过 Router 动态匹配到分析任务
- 技能可独立开发、注册、组合
- 默认技能集包含常用的分析模式

### 工具注册表 (Tool Registry)

```python
@register_tool(name="get_stock_info", description="获取股票基础信息")
def get_stock_info(code: str) -> dict: ...
```

Agent 通过注册表获取可用工具，支持运行时扩展。

## 数据注入路径

### 单 Agent 模式（executor.py）

直接使用 `AGENT_SYSTEM_PROMPT`，`_build_user_message()` 从 `context["fundamental_context"]["etf_valuation"]` 读取估值数据，格式化为 PE/PB/PS 表格 + 分位点 + 分析要点注入用户消息。

```
pipeline.py: fundamental_context['etf_valuation'] = get_etf_valuation()
    ↓
executor._build_user_message()
    ↓ 读取 context["fundamental_context"]["etf_valuation"]
    ↓ 格式化为 [系统已获取的指数估值数据] 表格
    ↓ 注入 user message
LLM prompt
```

### 多 Agent 模式（orchestrator.py）

Pipeline 将 `fundamental_context` 放入 `initial_context`，orchestrator 通过 `_build_context()` 复制到 `AgentContext.data`，再由 `_inject_cached_data()` 序列化注入。

**⚠️ 曾出过 BUG（2026-05-07 修复）**：`_build_context()` 的预填充循环未包含 `fundamental_context`，导致 ETF 估值数据在进入 Agent 前被丢弃。LLM 收到的 prompt 中无任何估值信息，报告自然缺失估值分析。

```
pipeline.py: initial_context["fundamental_context"] = fundamental_context
    ↓
orchestrator._build_context()
    ↓ 将 initial_context 中的 key 复制到 ctx.data（须含 "fundamental_context"）
    ↓
base_agent._inject_cached_data()
    ↓ 遍历 ctx.data，序列化为 [Pre-fetched: fundamental_context]
    ↓ 注入 messenger
LLM prompt
```

### System Prompt 估值引导

AGENT_SYSTEM_PROMPT（`executor.py`）包含：
- **第四阶段 · 估值分析**：ETF/指数标的专用，要求提取 PE/PB/PS + 分位点
- **规则 7**：估值数据必用；分位 >80% 须风险警告，<20% 强调低估机会
- **核心原则 6**：估值分位驱动决策
- **JSON Schema 新增 `valuation_analysis` 字段**

## 已知陷阱

### LLM 提示词字符限制不可靠

2026-05-08 发现：DecisionAgent prompt 中写了 `core_conclusion.one_sentence: ≤ 30 characters`，但 LLM 仍然输出了 200+ 字符的长文本，加上 thinking mode 的 reasoning 消耗输出 token，最终 `max_tokens` 耗尽导致响应被截断（报告末尾出现 `…`）。

**经验教训**：
- **提示词约束 ≠ 保证**。LLM 对字符数限制等非结构化约束的遵循率不稳定，必须在 `post_process()` 中加硬截断保护
- **Thinking mode 消耗双倍 token**。思考模式的 reasoning_content 计入输出 token 预算，`max_tokens` 需要至少 8192 才能容纳推理 + 最终响应
- `call_with_tools()` 原签名不带 `max_tokens` 参数，导致 Agent 路径完全依赖 litellm 默认值（可能只有 1024），必须在 runner 层显式传入

**修复**：DecisionAgent `post_process()` 对所有字段加后处理截断（one_sentence≤100、analysis_summary≤400、risk_warning≤150、key_points≤60），runner.py 的 `call_with_tools` 调用传入 `max_tokens=8192`。

## Changelog

- 2026-05-08 — 修复 Agent 模式报告缺少 ETF 估值表：`_agent_result_to_analysis_result` 传入 `fundamental_context` 构建 `market_snapshot`
- 2026-05-08 — 新增「已知陷阱」章节：LLM 提示词字符限制不可靠、Thinking mode token 预算
- 2026-05-07 — 修复 fundamental_context 未传入 AgentContext 导致 ETF 估值缺失；为 sub-agent system prompt 增加语言引导
- 2026-05-04 — DecisionAgent 支持 ETF 估值数据作为决策输入
- 2026-05-04 — Orchestrator 支持 fundamental_context 注入
- 2026-04-30 — Agent 系统初始版本
