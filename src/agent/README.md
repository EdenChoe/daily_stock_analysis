# src/agent/ — 多 Agent 协作系统

AI Agent 系统，负责将分析任务分解给多个专业 Agent 协同完成。

## 目录结构

| 子目录 | 职责 |
|--------|------|
| `agents/` | 专业 Agent 实现：技术面、基本面、决策、情报、风控 |
| `skills/` | 技能系统：可插拔的分析技能，支持动态路由 |
| `strategies/` | 策略系统：策略 Agent 的路由和聚合 |
| `tools/` | 工具注册表：Agent 可调用的工具函数 |

## 关键顶层文件

| 文件 | 职责 |
|------|------|
| `orchestrator.py` | **编排器**：协调多 Agent 协作的主控制器 |
| `executor.py` | **执行器**：执行编排后的 Agent 任务 |
| `runner.py` | **运行器**：Agent 任务运行入口 |
| `factory.py` | **工厂**：创建 Agent 实例 |
| `llm_adapter.py` | **LLM 适配器**：统一不同 LLM 的调用接口，支持同模型重试（RateLimitError/APIConnectionError/APITimeoutError，指数退避 2s→4s→8s） |
| `conversation.py` | 对话管理 |
| `memory.py` | Agent 记忆系统 |
| `events.py` | 事件系统 |
| `protocols.py` | 协议定义 |
| `research.py` | 深度研究功能 |

## 专业 Agent

| Agent | 职责 |
|-------|------|
| `technical_agent.py` | 技术面分析：趋势、指标、形态 |
| `intel_agent.py` | 情报分析：新闻、舆情、公告 |
| `decision_agent.py` | 决策分析：综合各维度给出最终判断 |
| `portfolio_agent.py` | 组合分析：投资组合层面评估 |
| `risk_agent.py` | 风控分析：个股7维全面风控，ETF/指数仅技术面风控 |

## 设计要点

- **编排器模式**：Orchestrator 负责决定调用哪些 Agent、如何组合结果。specialist 模式下 Technical 先行，Intel/Risk/Skills 并行执行，Decision 最后汇总
- **并行执行**：ThreadPoolExecutor 并发执行非依赖 Agent 组，各 Agent 写入独立 ctx key 无需锁（GIL 原子性）
- **LLM 重试**：llm_adapter.py / analyzer.py 对同模型实现 3 次重试（RateLimitError / APIConnectionError / APITimeoutError），指数退避 2s→4s→8s，再失败才跳下一模型
- **技能路由**：Skill 系统支持按股票类型和市场动态选择分析技能
- **工具注册**：Agent 通过 Tool Registry 获取可用工具，支持运行时扩展

## 已知陷阱

- **LLM 不遵守字符数约束**：DecisionAgent prompt 中要求 `one_sentence: ≤ 50 characters`，但 LLM 输出可达 200+ 字符。必须在 `post_process()` 中硬截断。Thinking mode 的 reasoning 也消耗输出 token 预算，`max_tokens` 需至少 8192
- **fundamental_context 传递遗漏**：Orchestrator 的 `_build_context()` 必须将 `initial_context` 中所有 key 复制到 `AgentContext.data`，新增字段时容易遗漏
- **strategies/ 是兼容垫片**：`src/agent/strategies/` 中的文件全部是从 `src/agent/skills/` 的 re-export，新代码应直接从 skills 导入
- **AGENT_SKILLS 设置后会绕过 market regime 检测**：当 env 配置了具体策略 ID 时，router 将其视为"用户显式请求"直接取前 3 个返回，所有股票的技能路由完全一致。需要动态路由时必须清空 `AGENT_SKILLS` 并设置 `AGENT_SKILL_ROUTING=auto`
- **ideal_buy 估值泄露**：orchestrator 的 `_normalize_dashboard_payload` 后备链中包含 `ideal_buy_if_valuation_improves` 键，估值改善预期可能通过 key_levels 间接影响买卖点。已移除该后备键，DecisionAgent prompt 也新增了估值隔离规则

详细踩坑记录见 `KNOWLEDGE.md`，详细架构见 `docs/architecture/agent-system.md`。

## Changelog

- 2026-05-10 — orchestrator.py: 回测表全中文化 + 仅展示当前启用策略的回测数据（此前显示全部 12 个策略）；移除 `ideal_buy_if_valuation_improves` 后备键防止估值数据间接影响买卖点
- 2026-05-10 — router.py 市场状态检测优化：sideways 从 35-65 收紧为 40-60；volatile（heavy volume）提前到 sideways 之前检测；env 清空 AGENT_SKILLS 启用自动 regime 路由
- 2026-05-10 — DecisionAgent prompt 新增买卖点估值隔离：ideal_buy/stop_loss 必须来自技术分析不得参考 PE/PB 分位值；operation_advice 规范化（超 30 字退回信号映射）
- 2026-05-10 — orchestrator.py ETF 风控强化：P1 修复 ETF 仅当有 high 级别风险 flag 时才触发 signal 降级（ETF 风控 agent 仅见技术面数据，medium flag 过于脆弱）；P2 修复 ETF 改用渐进式扣分（-10/-20/-30）替代硬 band clamp，保留分数相对排序而非强制压入 [20,39]
- 2026-05-08 — pipeline.py `_agent_result_to_analysis_result` 新增 market_snapshot 构建，Agent 模式报告可渲染 ETF 估值表
- 2026-05-08 — DecisionAgent 修复 `one_sentence` 截断：提示词字符限制强化 + post_process 后处理截断保护 + call_with_tools 新增 max_tokens=8192
- 2026-05-08 — llm_adapter.py / analyzer.py LLM 调用增加同模型重试机制（最多 3 次，指数退避），避免瞬时错误导致整体失败
- 2026-05-08 — Orchestrator specialist 模式支持 Intel/Risk/Skills 并行执行（ThreadPoolExecutor），~8-15% 耗时节省
- 2026-05-06 — RiskAgent 识别 ETF/指数时仅执行技术面风控，跳过不适用维度
- 2026-05-04 — 修改 decision_agent 和 orchestrator 以支持 ETF 估值数据注入
- 2026-04-30 — Agent 系统初始版本
