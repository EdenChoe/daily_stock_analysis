# src/repositories/ — 数据访问层

封装数据库 CRUD 操作，为 Service 层提供结构化数据访问接口。基于 SQLAlchemy ORM，通过 `src/storage.py` 获取 session。

## 关键文件

| 文件 | 职责 |
|------|------|
| `analysis_repo.py` | 分析历史 CRUD：按 query_id 查询、按股票/日期分页、保存分析结果 |
| `backtest_repo.py` | 回测数据访问：候选取件、结果批量保存/替换、分页查询、绩效汇总 |
| `portfolio_repo.py` | 投资组合完整 CRUD：账户、交易、现金账、公司行动、仓位、快照、风控 |
| `stock_repo.py` | 股票日线数据读写、分析上下文聚合、回测前向数据获取 |

## 设计要点

- 每个 Repository 对应一组相关的数据库表，通过 `DatabaseManager` 获取 session
- `PortfolioRepository` 使用 `portfolio_write_session()` 上下文管理器，内部用 `BEGIN IMMEDIATE` 锁定 SQLite 数据库，保证写操作串行化
- 每次 portfolio 写操作后自动触发 `_invalidate_account_cache_in_session()` 清除受影响账户的仓位和快照缓存
- `BacktestRepo` 的 `save_results_batch()` 支持先删后写的替换模式，覆盖两条路径：(1) LLM-advice 回测按 analysis_history_id 删除，(2) 策略回测按 (code, eval_window_days, engine_version, strategy_id) 删除（因策略回测 analysis_history_id=NULL）
- `AnalysisRepo` 较薄，大量逻辑委托给 `DatabaseManager` 的方法；其他 Repo 包含较重的查询逻辑

## 已知陷阱

- **`PortmanPortfolioRepository` 未在 `__init__.py` 导出**：`from src.repositories import PortfolioRepository` 会失败，必须用 `from src.repositories.portfolio_repo import PortfolioRepository`。其他三个 Repo 正常导出
- **SQLite 专有锁**：`portfolio_write_session()` 使用 `BEGIN IMMEDIATE` 和 `_is_sqlite_locked_error` 检查，仅适用于 SQLite。迁移到其他数据库需要重写锁机制
- **`*_in_session` 变体双倍维护**：`PortfolioRepository` 几乎每个方法都有 `xxx` 和 `xxx_in_session` 两个版本，改一个必须同步改另一个
- **缓存无效化范围激进**：添加一笔交易会清除该账户所有仓位缓存（`from_date` 之后的全部快照），而非只清除受影响的
- **`parse_analysis_date_from_snapshot`** 静默依赖 JSON 结构：如果 `enhanced_context.date` 路径变化，此方法会静默返回 `None` 而非报错

- **`save_results_batch` 策略回测替换**：`replace_existing=True` 时，策略回测行 `analysis_history_id=NULL`，必须按 `(code, eval_window_days, engine_version, strategy_id)` 组合删除旧行；LLM-advice 回测行按 `analysis_history_id IN (...)` 删除。两条路径互不干扰 → 2026-05-14 修复

## Changelog

- 2026-05-14 — backtest_repo.py: save_results_batch() 修复 replace_existing 对策略回测（analysis_history_id=NULL）不生效的问题，新增按 (code, eval_window_days, engine_version, strategy_id) 删除旧行的分支
- 2026-05-10 — 补充设计要点、已知陷阱（PortfolioRepository 导出缺失、SQLite 锁、in_session 双倍维护、缓存无效化、JSON 依赖）
- 2026-05-04 — backtest_repo 新增策略回测结果查询
- 2026-04-30 — 初始版本