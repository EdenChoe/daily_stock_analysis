# KNOWLEDGE — src/monitor/

改代码必须知道什么。

## 修改备忘

- 改 `MonitorSignal` 或 `SignalChange` 字段时，必须同步更新 `SignalExtractor.extract()` 和 `SignalTracker.compute_diff()` 中的字段映射——两条链路各有一份字段赋值
- 改 `_advice_to_signal()` 的匹配词表时，必须确认 `AnalysisResult.get_position_advice()` 的返回值格式不会变化——`get_position_advice()` 可能返回长句原文而非简短关键词
- 改 `_load_baseline_reports()` 的 `raw_result` JSON 解析时，新增字段必须 `dict.get(key, "")` 兜底，历史记录可能缺少某些字段
- 改 `_format_report()` 时，注意全量推送和增量推送使用不同的列结构和文案
- 改 `monitor_state.db` 表结构时，必须同步更新 `DDL` 常量——SignalTracker 使用独立 sqlite3 连接，不走 SQLAlchemy 自动迁移
- 改买卖点原文展示逻辑（`_format_report()` 中 `no_position_text`/`has_position_text`）时，注意原文可能长达 80+ 字，邮件/企微消息有长度限制
- 改 `run_loop()` 的休眠逻辑时，注意 `_sleep_to_next_check()` 使用对齐到 `:00/:30` 的语义，而非"sleep N 分钟"
- 新增配置项（如 `MONITOR_*`）时，必须同步更新 `src/config.py` 的 dataclass 字段、`from_env()` 解析、`.env.example`
- 改 `monitor_daily_state` 表结构或 `mark_full_push_sent()` 的调用时机时，注意：只在 `is_full_push and current_signals` 时记录——无基准报告的周期不记录，否则后续周期会错误地跳过全量推送
- 改 `_format_report()` 的狙击点位展示时，注意 `ideal_buy`/`stop_loss`/`take_profit` 来自 `AnalysisHistory` 的 Float 列（已由 `storage._parse_sniper_value()` 解析），直接读取 `getattr(latest, 'ideal_buy', None)` 即可；不必再从 `raw_result` JSON 重复解析
- 新增 `MonitorSignal`/`SignalChange` 的 sniper 字段时，必须同步更新：① `SignalExtractor.extract()`（`getattr(result, ...)` ）② `SignalTracker.compute_diff()`（`sig.xxx`）③ `_load_baseline_reports()`（`AnalysisResult` 构造）④ `_format_report()`（展示逻辑）——四条链路各有一份字段赋值，遗漏任一条会导致字段丢失

## 踩坑记录

- **2026-05-11** — `send_to_all_channels()` 不存在：`NotificationService` 的通用发送方法是 `send()`（遍历所有已配置渠道），不是 `send_to_all_channels()` → 根因：未检查 `NotificationService` 的实际 API → 正确做法：调用 `notifier.send(report)`
- **2026-05-11** — `_DummyConfig` 和 `SimpleNamespace` 缺少新字段导致 `main()` 崩溃：`test_main_schedule_mode.py` 使用 `_DummyConfig(SimpleNamespace)` 模拟 args 和 config，新增 `monitor_enabled`/`monitor_stock_list` 字段时这些测试对象没有对应属性 → 根因：`main()` 直接访问属性而非使用 `getattr` → 正确做法：`main()` 中用 `getattr(args, 'monitor', False)` 和 `getattr(config, 'monitor_enabled', False)` 安全访问
- **2026-05-11** — `buy_reason` 字段在 Agent 模式报告中常为空：LLM 产出的报告 `buy_reason` 可能未填充，而 `position_advice.{no_position,has_position}` 始终有内容 → 根因：`buy_reason` 是可选的策略要求字段 → 正确做法：使用 `position_advice` 原文作为买卖点依据，`buy_reason` 仅作补充
- **2026-05-11** — `position_advice.no_position` 返回长句而非关键词："可在1.047（双底支撑）附近轻仓试多，止损1.04下方" 不含"买入"二字 → 根因：Agent 模式报告的 `position_advice` 内容是自然语言指令，非简短信号词 → 正确做法：信号映射使用顶层 `operation_advice` 字段，`position_advice` 原文直接展示不参与信号判断
- **2026-05-12** — 旧 `_is_first_push()` 逻辑在进程重启后失效：基于"tracker 中是否有任何行"的判断在持久化 DB 中永远返回 False → 根因：原逻辑不感知日期 → 正确做法：新增 `monitor_daily_state` 表，按日期判断是否已推送全量
- **2026-05-12** — 结构化狙击点位一直在 DB 中但监控从未读取：`AnalysisHistory` 表有 `ideal_buy`/`stop_loss`/`take_profit` 列（`_extract_sniper_points` 在 `save_analysis_history` 时已解析），但 `_load_baseline_reports()` 只读 `raw_result` JSON → 根因：Load 路径未覆盖 DB 的 Float 列 → 正确做法：直接 `getattr(latest, 'ideal_buy', None)` 读取列值，无需解析 JSON
