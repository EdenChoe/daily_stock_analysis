# src/repositories/ — 数据访问层

封装数据库 CRUD 操作，为 Service 层提供结构化数据访问接口。

## 关键文件

| 文件 | 职责 |
|------|------|
| `stock_repo.py` | 股票数据访问：日线数据查询、保存 |
| `analysis_repo.py` | 分析记录访问：历史分析结果存取 |
| `backtest_repo.py` | 回测数据访问：回测结果存取 |
| `portfolio_repo.py` | 投资组合数据访问 |

## 设计原则

- 每个 Repo 对应一组相关的数据库表
- 使用 SQLAlchemy ORM，通过 `storage.py` 获取 session
- 不包含业务逻辑，只做数据存取

## Changelog

- 2026-05-04 — backtest_repo 新增策略回测结果查询
- 2026-04-30 — 初始版本
