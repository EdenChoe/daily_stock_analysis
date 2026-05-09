# src/agent/strategies/ — 策略 Agent 系统

策略级别的 Agent 路由和聚合，将策略信号转化为 Agent 分析流程。

## 关键文件

| 文件 | 职责 |
|------|------|
| `router.py` | 策略路由：按股票类型和市场选择合适的策略集 |
| `strategy_agent.py` | 策略 Agent：将单个策略包装为 Agent |
| `aggregator.py` | 策略信号聚合：汇总多策略结果 |

## Changelog

- 2026-05-04 — aggregator 支持 etf_valuation 策略信号聚合
- 2026-04-30 — 初始版本
