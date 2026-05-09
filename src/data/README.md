# src/data/ — 静态数据

股票基础信息、指数成分股等相对静态的参考数据。

## 关键文件

| 文件 | 职责 |
|------|------|
| `stock_mapping.py` | 股票代码 → 名称映射字典 |
| `stock_index_loader.py` | 股票/指数数据加载器 |

## 数据来源

- `stock_mapping.py` 中的映射数据通过 `scripts/` 下的脚本从 Tushare 等数据源定期更新
- 不包含实时行情数据（实时数据通过 `data_provider/` 获取）

## Changelog

- 2026-04-30 — 初始版本
