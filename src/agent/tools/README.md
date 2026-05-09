# src/agent/tools/ — Agent 工具注册表

Agent 可调用的工具函数集合，通过 Tool Registry 统一管理。

## 关键文件

| 文件 | 职责 |
|------|------|
| `registry.py` | 工具注册表：管理所有可用工具的注册、查询 |
| `analysis_tools.py` | 分析工具：技术分析、信号提取等 |
| `backtest_tools.py` | 回测工具：策略回测相关功能 |
| `strategy_backtest_tool.py` | 策略回测包装工具：将 StrategyBacktestEngine 包装为 Agent 可调用工具 |
| `data_tools.py` | 数据工具：数据查询、获取 |
| `market_tools.py` | 市场工具：大盘数据、市场状态 |
| `search_tools.py` | 搜索工具：新闻搜索、信息检索 |

## 工具注册模式

```python
@register_tool(name="get_stock_info", description="获取股票基础信息")
def get_stock_info(code: str) -> dict: ...
```

## Changelog

- 2026-05-04 — 新增 strategy_backtest_tool.py，将策略回测能力暴露给 Agent
- 2026-04-30 — 初始版本
