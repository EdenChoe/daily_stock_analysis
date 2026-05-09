# tests/ — 测试套件

基于 pytest 的测试集合，覆盖后端核心逻辑。

## 测试分类

- **单元测试**：单个函数/类的功能验证
- **集成测试**：多模块协作验证
- **网络测试**（`-m network`）：需要外部 API 的测试，CI 中作为非阻断观测项
- **冒烟测试**：关键路径快速验证

## 关键测试文件

| 文件 | 测试对象 |
|------|----------|
| `test_etf_valuation_service.py` | ETF 估值服务计算逻辑 |
| `test_etf_valuation_cache.py` | ETF 估值缓存 |
| `test_backtest_engine.py` | 回测引擎 |
| `test_backtest_service.py` | 回测服务 |
| `test_strategy_signal.py` | 策略信号提取（通过 test_backtest_engine 间接测试） |
| `test_agent_registry.py` | Agent 注册表 |
| `test_agent_orchestrator_*.py` | Agent 编排器 |
| `test_pipeline_*.py` | 主流程管线 |
| `test_config_*.py` | 配置管理 |
| `test_storage.py` | 数据库存储 |
| `test_auth.py` | 认证系统 |
| `test_notification*.py` | 通知系统 |
| `test_portfolio_*.py` | 投资组合功能 |
| `test_search_*.py` | 搜索服务 |
| `test_tushare_fetcher_*.py` | Tushare 数据源 |
| `test_*_fetcher.py` | 各数据源测试 |
| `test_formatters.py` | 格式化工具 |
| `test_trading_calendar.py` | 交易日历 |

## 运行方式

```bash
# 全部测试
python -m pytest

# 跳过网络测试
python -m pytest -m "not network"

# 单个测试文件
python -m pytest tests/test_etf_valuation_service.py -v
```

## Changelog

- 2026-05-04 — 新增 ETF 估值服务测试
- 2026-04-30 — 初始测试套件
