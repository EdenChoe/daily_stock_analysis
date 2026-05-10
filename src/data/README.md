# src/data/ — 静态参考数据

提供股票代码与名称的映射和索引查找，是名称解析和自动补全的基础数据层。

## 关键文件

| 文件 | 职责 |
|------|------|
| `stock_mapping.py` | 硬编码股票代码→名称映射（`STOCK_NAME_MAP`，约 80 只 A 股/港股/美股），及 `is_meaningful_stock_name()` 判断函数 |
| `stock_index_loader.py` | 惰性加载 `stocks.index.json` 构建多键查找索引，线程安全缓存 |

## 设计要点

- **双数据源**：`STOCK_NAME_MAP`（硬编码，约 80 只）和 `stocks.index.json`（由脚本生成，覆盖数千只股票）。前端自动补全使用索引文件，映射表仅作 MVP 兜底
- `stock_index_loader.py` 使用 `threading.RLock` + 模块级全局 `_STOCK_INDEX_CACHE` 实现惰性加载和线程安全
- `_build_lookup_keys()` 为每个股票代码生成多种查找键：原始码（`00700.HK`）、纯数字（`00700`）、市场前缀（`HK00700`）等，提高模糊匹配命中率

## 已知陷阱

- **双数据源漂移风险**：新增股票时可能只更新了 `STOCK_NAME_MAP` 而未重新生成索引文件（或反之）。补充数据时应始终重新运行 `python scripts/generate_index_from_csv.py`
- **键碰撞风险**：`_build_lookup_keys()` 将不同市场的代码转换为多种形式。如果两只不同股票的纯数字部分相同（极少见但理论上可能），后加载的会覆盖先加载的
- **代码格式不一致**：`STOCK_NAME_MAP` 中 A 股用纯数字（`"600519"`），索引文件用带后缀形式（`600519.SH`）。混用两种查找策略可能找不到结果

## Changelog

- 2026-05-10 — 补充设计要点、已知陷阱（双数据源漂移、键碰撞、代码格式不一致）
- 2026-04-30 — 初始版本