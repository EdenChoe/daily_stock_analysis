# debug/ — Agent 手搓临时验证脚本

本目录存放 **Agent 手搓的临时验证脚本**，用于开发过程中的快速验证、性能基准、一次性调试。这些脚本**不属于生产流程**，不保证长期维护，仅用于辅助开发。

## 定位

- 当你需要绕过完整流水线（跳过 LLM/Agent）快速验证某个计算模块时，在本目录创建脚本
- 脚本命名以用途为核心：`bench_`、`debug_`、`verify_`、`profile_` 等前缀
- 使用完毕后建议保留或清理，避免堆积

## 脚本列表

| 文件 | 用途 | 运行方式 |
|------|------|----------|
| `debug_valuation.py` | ETF 估值 + 策略回测端到端调试，跳过 LLM 和 Agent，仅运行估值计算和回测逻辑 | `python debug/debug_valuation.py 588790` |
| `bench_valuation.py` | ETF 估值流水线性能基准测试，分解各阶段耗时 | `python debug/bench_valuation.py` |
| `verify_indicators.py` | 技术指标计算验证 | `python debug/verify_indicators.py` |

## 注意事项

- 脚本中的路径假设运行目录为项目根目录
- 部分脚本会调用 Tushare API，需要有效的 `TUSHARE_TOKEN`
- 输出的调试报告写入 `reports/debug/`
- **`test.sh`、`test_env.py` 等正式测试脚本不属于本目录**，保留在根目录或 `tests/` 中
- 临时验证脚本用完即弃：ETF 成交量 fallback 验证脚本（test_akshare_final.py 等）已清理

## Changelog

- 2026-05-10 — 清理 ETF 成交量 fallback 临时验证脚本（10 个 .py + 2 个 .json）
- 2026-05-08 — debug_valuation.py 从根目录移入，修正 sys.path 指向项目根目录
- 2026-05-07 — 创建目录，移入 bench_valuation.py
