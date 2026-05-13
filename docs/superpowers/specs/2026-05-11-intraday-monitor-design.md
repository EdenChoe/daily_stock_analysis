# Spec: Intraday Buy/Sell Signal Monitor

**Date**: 2026-05-11 | **Status**: draft

## Motivation

Current pipeline runs once daily (after market close). Users with active positions need
intraday alerts when buy/sell signals change relative to the latest analysis report.

## Scope

- New `--monitor` mode that loops every 30 minutes during market hours
- Independent monitor stock list (`MONITOR_STOCK_LIST`)
- Compares real-time data against latest DB-stored report signals
- Pushes only on signal direction change, with diff annotation

## Out of Scope

- Position tracking (empty vs holding is extracted from report text, not actual portfolio)
- Order execution / trading API integration
- Backtesting the monitor itself
- Web UI configuration for monitor settings (env-var only for now)

---

## Architecture

New module `src/monitor/` — completely decoupled from `StockAnalysisPipeline`:

```
src/monitor/
  __init__.py
  signal_extractor.py   — Parse buy/sell signals from AnalysisResult text
  signal_tracker.py     — Persist last-pushed signal state, compute diffs
  monitor_service.py    — Main loop: schedule, fetch, compare, notify
```

### Component 1: `SignalExtractor`

```
Input:  AnalysisResult (from DB, latest post-close report)
Output: MonitorSignal { code, name, empty_position_advice, holding_advice, confidence }

Strategy:
  1. Parse operation_advice field with rule-based mapping
     - "买入" → BUY, "加仓" → BUY, "持有" → HOLD, "减仓" → SELL, "卖出" → SELL, "观望" → HOLD
  2. Extract buy_reason / sell_reason fields from AnalysisResult
  3. If text is ambiguous, optional LLM call to disambiguate (feature-flagged)
```

### Component 2: `SignalTracker`

```
Stores in DB table `monitor_signal_state`:
  { code, last_pushed_signal, last_pushed_at, baseline_query_id }

Methods:
  - get_last_signal(code) → Optional[str]  (BUY/HOLD/SELL/NONE)
  - update_signal(code, signal, query_id) → None
  - compute_diff(current_signals, last_signals) → List[SignalChange]
     where SignalChange = { code, name, old_signal, new_signal, current_price }

DB schema (new table, managed via src/storage.py):
  CREATE TABLE IF NOT EXISTS monitor_signal_state (
    code TEXT PRIMARY KEY,
    last_pushed_signal TEXT NOT NULL,  -- BUY | HOLD | SELL
    last_pushed_at TEXT NOT NULL,
    baseline_query_id TEXT
  );
```

### Component 3: `MonitorService`

```
Main loop:
  while market is open for any monitored market:
    1. Load latest report for each monitored code from DB (get_latest_analysis_result)
    2. Baseline = latest report's extracted signal (empty-position buy, holding sell)
    3. Fetch real-time quote for each code (DataFetcherManager.get_realtime_quote)
    4. Compute current signal:
       - Empty-position perspective → buy/hold/sell
       - Holding perspective → buy/hold/sell
    5. Compare with last-pushed signal from SignalTracker
    6. If ANY signal changed → push notification with diff table
    7. Sleep 30 minutes (or until next :00/:30 mark)

Special: at 9:00 (market open), always push full list (no diff comparison).
Subsequent pushes (9:30, 10:00, ...) only show changes.
```

### Data Flow

```
On startup (9:00 AM):
  DB.get_latest_results(monitor_codes) → {code: AnalysisResult}
    ↓
  SignalExtractor.extract(result) → {code: MonitorSignal}
    ↓
  Push FULL notification (all monitored stocks with their signals)
    ↓
  SignalTracker.update_all(signals)

Every 30 min thereafter:
  DataFetcherManager.get_realtime_quote(code) → realtime data
    ↓
  Lightweight signal re-evaluation:
    - Compare current price vs report's key levels
    - Re-check operation_advice applicability
    ↓
  SignalTracker.compute_diff(current, last_pushed) → List[SignalChange]
    ↓
  IF changes exist → Push DIFF notification
    ↓
  SignalTracker.update_changed(changes)
```

---

## Configuration

New `.env` fields:

| Field | Default | Description |
|-------|---------|-------------|
| `MONITOR_STOCK_LIST` | `""` | Comma-separated codes to monitor |
| `MONITOR_ENABLED` | `false` | Enable intraday monitor mode |
| `MONITOR_INTERVAL_MINUTES` | `30` | Check interval |
| `MONITOR_MARKET_OPEN_TIME` | `09:00` | When to start (per market) |
| `MONITOR_LLM_PARSE` | `false` | Use LLM for ambiguous signal parsing |

---

## Notification Format

### Full push (9:00):
```
## 盘中信号监控 — 开盘全量推送

| 标的 | 代码 | 现价 | 涨跌 | 空仓建议 | 持仓建议 | 置信度 |
|------|------|------|------|----------|----------|--------|
| 茅台 | 600519 | 1680 | +1.2% | 买入 | 持有 | 高 |
| ...

> 基于昨日收盘后分析报告 | 报告时间: 2026-05-10 18:00
```

### Diff push (e.g., 10:30):
```
## 盘中信号变化 — 10:30

| 标的 | 代码 | 现价 | 涨跌 | 旧信号 | 新信号 | 变化原因 |
|------|------|------|------|--------|--------|----------|
| 茅台 | 600519 | 1710 | +3.0% | 买入 | 持有 | 股价已突破目标位 |
```

---

## Files Touched

| File | Change |
|------|--------|
| `src/monitor/__init__.py` | NEW — module init, exports |
| `src/monitor/signal_extractor.py` | NEW — signal parsing from AnalysisResult |
| `src/monitor/signal_tracker.py` | NEW — signal state persistence + diff |
| `src/monitor/monitor_service.py` | NEW — main loop |
| `src/config.py` | Add MONITOR_STOCK_LIST, MONITOR_ENABLED, etc. |
| `src/storage.py` | Add monitor_signal_state table migration |
| `main.py` | Add --monitor CLI flag + entry point |
| `src/notification.py` | Add monitor notification format methods |
| `tests/test_signal_extractor.py` | NEW |
| `tests/test_signal_tracker.py` | NEW |
| `tests/test_monitor_service.py` | NEW |

---

## Test Plan (TDD Order)

### Phase 1: `SignalExtractor` (pure logic, no IO)
1. `test_extract_buy_from_buy_advice` — operation_advice "买入" → BUY
2. `test_extract_hold_from_hold_advice` — "持有" → HOLD
3. `test_extract_sell_from_sell_advice` — "卖出" → SELL
4. `test_extract_from_empty_advice` — empty/missing → HOLD (safe default)
5. `test_extract_with_llm_fallback` — ambiguous text → LLM call (mocked)

### Phase 2: `SignalTracker` (DB interaction)
6. `test_save_and_load_signal` — round-trip persist/read
7. `test_compute_diff_no_change` — same signals → empty diff
8. `test_compute_diff_single_change` — one BUY→SELL → one diff entry
9. `test_compute_diff_new_code` — new code in current → diff + note

### Phase 3: `MonitorService` (integration, heavy mocking)
10. `test_startup_full_push` — first run pushes all, no diff
11. `test_subsequent_diff_only` — second run with no changes pushes nothing
12. `test_subsequent_diff_push` — signal change triggers push
13. `test_market_closed_skip` — outside market hours, loop exits

---

## Risk Mitigation

- **Existing pipeline unchanged**: monitor is a separate module, shares only DB reads and real-time quote fetcher
- **DB migration is additive**: new table, no existing schema modified
- **Notification channels unchanged**: monitor uses same `NotificationService` (read-only consumer)
- **Feature-gated**: `MONITOR_ENABLED=false` means zero code paths execute
- **Post-close detection** (2026-05-12 fix): `run_loop()` is a **persistent daemon** — when all sessions have ended it sleeps and retries instead of exiting, automatically resuming when markets reopen. `run_once()` skips computation when no market is in session, preventing off-hours pushes.
- **Activation gate** (2026-05-12 fix): `--monitor` is only activated via CLI flag. `MONITOR_ENABLED` / `MONITOR_STOCK_LIST` no longer auto-activate monitor mode, preventing `python main.py` from skipping normal analysis.

---

## Changelog

- 2026-05-12 — `run_loop()` 改为常驻守护循环 + `run_once()` 新增 `get_market_session_status()` 非交易时段跳过推送；`--monitor` 仅 CLI 激活，去掉自动启用
