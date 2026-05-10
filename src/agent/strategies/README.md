# src/agent/strategies/ — 策略 Agent 系统（兼容垫片）

策略级别的 Agent 路由和聚合。**注意**：本目录下三个文件均为兼容垫片，实际实现已迁移至 `src/agent/skills/`。

## 关键文件

| 文件 | 职责 |
|------|------|
| `__init__.py` | 重新导出 `StrategyAgent`、`StrategyRouter`、`StrategyAggregator` |
| `router.py` | **兼容垫片**：一行 import from `src/agent/skills/router` |
| `strategy_agent.py` | **兼容垫片**：一行 import from `src/agent/skills/skill_agent` |
| `aggregator.py` | **兼容垫片**：一行 import from `src/agent/skills/aggregator` |

## 设计要点

- 本目录是 **策略→技能 重命名的兼容层**，所有实际逻辑在 `src/agent/skills/` 中
- `StrategyAgent` → `SkillAgent`、`StrategyRouter` → `SkillRouter`、`StrategyAggregator` → `SkillAggregator`
- `__all__` 同时导出新旧类名，旧名可继续使用但不推荐
- `_DEFAULT_STRATEGIES` 和 `_DEFAULT_SKILLS` 均从 skills 模块重新导出，新代码应使用 `_DEFAULT_SKILLS`

## 已知陷阱

- ****无弃用警告****：垫片模块不发出 `DeprecationWarning`，调用方无自动化迁移信号。新代码应直接从 `src/agent/skills/` 导入 `SkillAgent`/`SkillRouter`/`SkillAggregator`
- ****双重常量****：`_DEFAULT_STRATEGIES` 和 `_DEFAULT_SKILLS` 同时可用，可能混淆哪个是权威来源。答案：`_DEFAULT_SKILLS` 是当前权威常量

## Changelog

- 2026-05-10 — 标注为兼容垫片，补充已知陷阱和设计要点
- 2026-05-04 — aggregator 支持 etf_valuation 策略信号聚合
- 2026-04-30 — 初始版本