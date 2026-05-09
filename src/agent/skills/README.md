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

## Changelog

- 2026-05-04 — aggregator 支持聚合 ETF 估值分析结果
- 2026-04-30 — 初始版本
