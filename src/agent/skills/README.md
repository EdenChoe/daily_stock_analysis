# src/agent/skills/ — 技能系统

可插拔的分析技能，支持动态路由到合适的技能处理。

## 关键文件

| 文件 | 职责 |
|------|------|
| `base.py` | 技能基类 |
| `defaults.py` | 默认技能集 |
| `router.py` | 技能路由：根据股票类型、市场、分析需求选择技能 |
| `skill_agent.py` | 技能 Agent：将技能包装为 Agent |
| `aggregator.py` | 技能结果聚合 |

## 设计要点

- 技能是比 Agent 更细粒度的能力单元
- 通过 Router 动态匹配技能到分析任务
- 技能可独立开发、注册、组合
- 市场状态检测：从 TechnicalAgent 输出的 `ma_alignment`（bullish/bearish/neutral）和 `trend_score`（0-100）推断 regime，再按技能声明的 `market_regimes` 标签匹配
- 路由优先级：显式请求 > 市场状态匹配 > `default_router` 兜底

## 已知陷阱

- **AGENT_SKILLS 设置后会跳过 regime 检测**：当 `AGENT_SKILLS` 配置了具体策略 ID 时，路由器将 `skills_requested` 作为"用户显式请求"直接返回前 3 个，市场状态检测完全被绕过。需要动态路由时必须清空此配置。
- **max_count=3 硬限制**：orchestrator 固定取 `selected[:3]`，即使配置了 6+ 个活跃技能，每次也只运行前 3 个。优先级由技能 YAML 的 `default_priority` 决定（数字越小越优先）。
- **sideways 检测过于宽泛**（已修复）：原条件 `35 <= trend_score <= 65` 覆盖 30% 区间，导致大多数股票被误判为震荡。已收紧为 `40 <= trend_score <= 60`，且将 volatile 检测提前到 sideways 之前。
- **`market_regimes: [any]` 不会匹配任何实际 regime**：`_detect_regime()` 返回值是 `trending_up/trending_down/sideways/volatile/sector_hot`，不包含 `any`。标记为 `any` 的技能（如 etf_valuation）只能通过 `default_router` 兜底路径被选中。
- **Archived 6 技能**：chan_theory、wave_theory、emotion_cycle、dragon_head、bottom_volume、one_yang_three_yin 虽然 YAML 文件存在于 `strategies/` 目录，但其 `market_regimes` 对应的 regime 极少被检测到（sector_hot 需外部标记、volatile 被 old sideways 吞掉），因此在自动路由下从未使用。

## Changelog

- 2026-05-10 — router 市场状态检测优化：sideways 条件从 `35 <= trend_score <= 65` 收紧为 `40 <= trend_score <= 60`；volatile 检测（volume_status="heavy"）提前到 sideways 之前，避免被 broad sideways 条件误吞
- 2026-05-04 — aggregator 支持聚合 ETF 估值分析结果
- 2026-04-30 — 初始版本
