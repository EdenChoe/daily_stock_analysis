# src/monitor/ — 盘中买卖信号监测

开盘时段每 N 分钟拉实时行情，与上一交易日报告中的买卖信号比对，仅在信号方向变化时推送通知。

## 关键文件

| 文件 | 职责 |
|------|------|
| `signal_extractor.py` | 从 `AnalysisResult` 提取空仓/持仓两视角的 BUY/HOLD/SELL 信号 |
| `signal_tracker.py` | SQLite 持久化上次推送的信号状态，计算 diff |
| `monitor_service.py` | 主循环：加载报告 → 取行情 → 提取信号 → 比对 → 推送 |

## 设计要点

- **与 pipeline 完全解耦**：监控模块只读 DB 中的 `AnalysisHistory` 和 `DataFetcherManager.get_realtime_quote()`，不依赖 `StockAnalysisPipeline`
- **信号源**：报告的结构化价位（`ideal_buy`/`stop_loss`/`take_profit` Float 列来自 `AnalysisHistory`）作为锚点，结合实时价格自行计算盘中信号；无结构化价位时回退报告顶层 `operation_advice`
- **状态存储**：使用独立 SQLite 文件 `data/monitor_state.db`（非主库），含两张表——`monitor_signal_state`（信号快照）+ `monitor_daily_state`（每日全量推送记录）
- **推送规则**：
  - **每日首次推送 → 全量推送**：`_build_full_changes()` 将当前信号全部构建为 `SignalChange`（`old_*` 置 `None`），通知渲染为完整快照表格而非 diff 箭头。首轮推送不限于信号变化的标的
  - **同日后续推送 → 增量推送**：仅盘中信号方向变化时推送，标注变化箭头
- **日期缓存**：`monitor_daily_state` 表记录每日全量推送状态，只在 `is_full_push and current_signals` 时记录（无基准报告不记录）
- **盘中信号计算**：不直接沿用报告信号，用实时价格 vs 报告价位生成盘中信号
  - 空仓：价≤止损→HOLD，止损<价≤入场→BUY，入场<价≤目标→HOLD，价>目标→SELL
  - 持仓：价≤止损→SELL，止损<价≤目标→HOLD，价>目标→SELL
- **信号命名区分**：盘中信号用 `可买/等待/止盈/止损`，与分析报告的 `买入/持有/卖出` 明确区分；表头用 `盘中空仓/盘中持仓`
- **排序**：可买 → 等待 → 止盈/止损（即 BUY → HOLD → SELL）
- **市场感知**：通过 `get_open_markets_today()` 判断当日是否有市场开市；通过 `is_market_session_ended()` 判断所有监控标的市场是否已收盘；通过 `get_market_session_status()` 判断当前是否在交易时段。休市期休眠等待，下一交易时段自动恢复——循环永不主动退出；交易时段外不计算不推送
- **启动方式**：仅通过 `python main.py --monitor` 启动，`MONITOR_ENABLED` 已移除，`MONITOR_STOCK_LIST` 仅配置监控列表不自动激活
- **每日基准刷新**：`_ensure_fresh_baselines()` 在每天首次监控周期前自动检查各标的的最新分析报告，若报告日期早于当天则重新运行分析流水线（`max_workers=2`，不发通知），确保首推使用当日新鲜的结构化价位。刷新失败不阻断监控循环
- **监控列表热更新**：`_refresh_stock_list()` 每日从 `.env` 重新读取 `MONITOR_STOCK_LIST`，新增/删减的标的在当天首轮自动生效，无需重启守护进程

## 已知陷阱

- **`NotificationService.send()` 接收 Markdown 字符串**：不是 `send_to_all_channels()`，监控模块有自己的 report 格式生成逻辑，不经过 `generate_aggregate_report()`
- **实时行情失败不阻断**：`get_realtime_quote()` 失败时降级使用报告中存储的价格（`raw_result.current_price`）
- **无基准报告时静默跳过**：`get_analysis_history()` 返回空时该标的跳过本轮，不推送错误
- **`_advice_to_signal()` 只匹配精确中文词汇**：`{买入,加仓} → BUY`，`{持有,观望} → HOLD`，`{卖出,减仓} → SELL`，其他一律回退 HOLD。长文本如"可在1.047附近轻仓试多"不会匹配到 BUY，需靠 `operation_advice` 字段兜底
- **结构化狙击点位可能为空**：`AnalysisHistory.ideal_buy` 等 Float 列在旧记录中为 NULL，此时回退展示 `position_advice` 原文；若原文也为空，HOLD 不展示详情

## Changelog

- 2026-05-14 — 修复全量推送只推部分标的 bug：新增 `_build_full_changes()` 在 `is_full_push=True` 时为所有基准报告构建 `SignalChange`，不再依赖 `compute_diff()`（diff 仅用于增量推送）；新增 `_ensure_fresh_baselines()` 每日自动刷新过期分析报告（日历日期判断，每日最多一次，`max_workers=2`，失败不阻断）；新增 `_refresh_stock_list()` 每日从 `.env` 重新读取 `MONITOR_STOCK_LIST`，支持免重启热更新监控列表
- 2026-05-13 — 移除 `MONITOR_ENABLED` 配置项和自动启用逻辑；监控模式仅通过 `--monitor` CLI 参数激活；`run_once()` 新增 `get_market_session_status()` 检查，非交易时段不计算不推送
- 2026-05-12 — `run_loop()` 改为常驻守护循环：休市/非交易日时 `sleep` + `continue` 替代 `break`，永不主动退出，下一交易时段自动恢复；导入 `get_market_session_status` 支持按市场时段判断活跃状态
- 2026-05-12 — 收盘停止修复：`run_loop()` 新增 `is_market_session_ended()` 检查，所有监控标的市场均已收盘后主动退出循环，不再空跑至午夜；`trading_calendar.py` 新增 `MARKET_SESSIONS` / `is_market_session_ended()` / `get_market_session_status()`
- 2026-05-12 — 盘中信号命名区分：可买/等待/止盈/止损（盘中）vs 买入/持有/卖出（报告），表头改为"盘中空仓/盘中持仓"；SELL 根据原因区分止盈/止损显示
- 2026-05-12 — 新增盘中实时信号计算：不再照搬报告信号，而是用实时价格对比报告结构化价位（入场/止损/目标）重新判断空仓和持仓的 BUY/HOLD/SELL；信号变化检测也基于盘中信号
- 2026-05-12 — 新增日期缓存：`monitor_daily_state` 表 + 日期感知的 `_is_first_push()`，确保进程重启后当日首次仍为全量推送
- 2026-05-12 — 新增结构化买卖点展示：读取 DB 中 `ideal_buy`/`stop_loss`/`take_profit` Float 列，替代冗长的 `position_advice` 原文；缺失时自动回退原文
- 2026-05-11 — 初始实现：SignalExtractor + SignalTracker + MonitorService 三组件，支持开盘全量推送 + 盘中间隔增量推送，排序 BUY 优先，附加买卖点原文
