# -*- coding: utf-8 -*-
"""Debug report for strategy backtest verification.

Reads per-stock JSON debug files (written by pipeline during analysis)
and assembles a comprehensive markdown report for manual review.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

DEBUG_DIR = Path("reports/debug")


def _safe_float(v: Any, fmt: str = ".2f") -> str:
    if v is None:
        return "N/A"
    try:
        f = float(v)
        if math.isnan(f):
            return "N/A"
        return f"{f:{fmt}}"
    except (ValueError, TypeError):
        return "N/A"


class DebugReportBuilder:
    """In-memory builder for debug markdown reports.

    Accumulates valuation and strategy data, then writes a single md file.
    """

    def __init__(self):
        self._valuations: List[Dict] = []
        self._strategies: List[Dict] = []
        self._code: str = ""
        self._name: str = ""

    def add_valuation(self, code: str, name: str, etf_valuation: Dict) -> None:
        self._code = code
        self._name = name
        self._valuations.append({
            "code": code,
            "name": name,
            "etf_valuation": etf_valuation,
        })

    def add_strategy_result(
        self,
        code: str,
        strategy_id: str,
        display_name: str,
        mode: str,
        signals: List[Dict],
        backtest_results: List[Dict],
        summary: Optional[Dict] = None,
    ) -> None:
        self._code = code
        self._strategies.append({
            "strategy_id": strategy_id,
            "display_name": display_name,
            "mode": mode,
            "signals": signals,
            "backtest_results": backtest_results,
            "summary": summary,
        })

    def write(self) -> Optional[Path]:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        today = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = DEBUG_DIR / f"debug_{today}.md"

        lines: List[str] = []
        lines.append("# 策略回测调试报告")
        lines.append("")
        lines.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"分析标的: {self._code}")
        lines.append("")
        lines.append("---")
        lines.append("")

        # ── Section 1: ETF Valuation ──
        if self._valuations:
            lines.append("## 一、ETF 估值明细（PE/PB/PS/ROE + 分位点）")
            lines.append("")
            for vs in self._valuations:
                code = vs.get("code", "?")
                name = vs.get("name", "?")
                etf_val = vs.get("etf_valuation", {})
                if etf_val.get("status") != "ok":
                    lines.append(f"### {code} ({name})")
                    lines.append("")
                    lines.append(f"> 估值计算未成功 (status={etf_val.get('status', '?')})")
                    lines.append("")
                    continue

                vdata = etf_val.get("valuation", {})
                lines.append(f"### {code} ({name})")
                lines.append("")
                lines.append(f"- 指数: {vdata.get('index_code', '?')} — {vdata.get('index_name', '?')}")
                lines.append(f"- 数据类型: {vdata.get('data_type', '?')} | A股 {vdata.get('n_a_stocks', '?')}只 | HK {vdata.get('n_hk_stocks', '?')}只")
                lines.append(f"- 最新报告期: {vdata.get('latest_period', '?')}")
                lines.append("")

                cur = vdata.get("current", {})
                lines.append("**当前估值：**")
                lines.append("")
                lines.append("| PE_TTM | PB | PS | ROE |")
                lines.append("|--------|----|----|-----|")
                lines.append(
                    f"| {_safe_float(cur.get('PE_TTM'))} | {_safe_float(cur.get('PB'), '.4f')} | {_safe_float(cur.get('PS'), '.4f')} | {_safe_float(cur.get('ROE'))} |"
                )
                lines.append("")

                pcts = vdata.get("percentiles", {})
                if pcts:
                    lines.append("**分位点明细（含 ALL 窗口）：**")
                    lines.append("")
                    lines.append("| 指标 | 窗口 | 当前值 | 最小值 | 最大值 | P25 | P50 | P75 | 分位% | 区间 |")
                    lines.append("|------|------|--------|--------|--------|-----|-----|-----|-------|------|")
                    for metric in ["PE_TTM", "PB", "PS"]:
                        if metric not in pcts or not pcts[metric]:
                            continue
                        for win in ["1Y", "3Y", "5Y", "ALL"]:
                            w = pcts[metric].get(win)
                            if not w:
                                continue
                            lines.append(
                                f"| {metric} | {win} | "
                                f"{_safe_float(w.get('current'))} | "
                                f"{_safe_float(w.get('min'))} | "
                                f"{_safe_float(w.get('max'))} | "
                                f"{_safe_float(w.get('p25'))} | "
                                f"{_safe_float(w.get('p50'))} | "
                                f"{_safe_float(w.get('p75'))} | "
                                f"{_safe_float(w.get('percentile'))}% | "
                                f"{w.get('zone', '?')} |"
                            )
                    lines.append("")

                elapsed_ms = etf_val.get("elapsed_ms", "?")
                lines.append(f"- 估值计算耗时: {elapsed_ms}ms")
                lines.append("")
                lines.append("---")
                lines.append("")

        # ── Section 2: Strategy Signals + Backtest Results ──
        if self._strategies:
            lines.append("## 二、策略信号与回测结果")
            lines.append("")

            lines.append(f"### {self._code}")
            lines.append("")

            lines.append("| # | 策略 | 模式 | 信号数 | 买入数 | 完成数 | 胜率 | 平均收益 | 最大回撤 | Sharpe |")
            lines.append("|---|------|------|--------|--------|--------|------|----------|----------|--------|")

            for i, ss in enumerate(self._strategies, 1):
                sid = ss.get("strategy_id", "?")
                dname = ss.get("display_name", "?")
                summary = ss.get("summary") or {}
                mode = ss.get("mode", "?")

                win_rate = summary.get("win_rate_pct") if summary else None
                avg_ret = summary.get("avg_return_pct") if summary else None
                max_dd = summary.get("max_drawdown_pct") if summary else None
                sharpe = summary.get("sharpe_ratio") if summary else None
                completed = summary.get("completed_count", 0) if summary else 0
                total_eval = summary.get("total_evaluations", 0) if summary else 0

                # Compute from backtest_results if summary missing
                bt_results = ss.get("backtest_results", [])
                if not summary and bt_results:
                    completed_list = [r for r in bt_results if r.get("eval_status") == "completed"]
                    wins = [r for r in completed_list if r.get("outcome") == "win"]
                    losses = [r for r in completed_list if r.get("outcome") == "loss"]
                    total_eval = len(bt_results)
                    completed = len(completed_list)
                    win_rate = len(wins) / (len(wins) + len(losses)) * 100 if (len(wins) + len(losses)) > 0 else None
                    avg_rets = [r.get("simulated_return_pct") for r in completed_list if r.get("simulated_return_pct") is not None]
                    avg_ret = sum(avg_rets) / len(avg_rets) if avg_rets else None

                wr_s = f"{win_rate:.1f}%" if win_rate is not None else "N/A"
                ar_s = f"{avg_ret:+.2f}%" if avg_ret is not None else "N/A"
                dd_s = f"{max_dd:.1f}%" if max_dd is not None else "N/A"
                sh_s = f"{sharpe:.2f}" if sharpe is not None else "N/A"

                lines.append(
                    f"| {i} | {dname} | {mode} | {total_eval} | {completed} | {completed} | {wr_s} | {ar_s} | {dd_s} | {sh_s} |"
                )

            lines.append("")

            for ss in self._strategies:
                sid = ss.get("strategy_id", "?")
                dname = ss.get("display_name", "?")
                summary = ss.get("summary") or {}
                mode = ss.get("mode", "?")

                lines.append(f"#### [{sid}] {dname}")
                lines.append("")

                if summary:
                    lines.append("**回测摘要：**")
                    lines.append("")
                    lines.append(f"- 模式: {summary.get('mode', mode)}")
                    lines.append(f"- 总评估: {summary.get('total_evaluations', 0)} | 完成: {summary.get('completed_count', 0)}")
                    lines.append(f"- 胜率: {_safe_float(summary.get('win_rate_pct'))}%")
                    lines.append(f"- 平均收益: {_safe_float(summary.get('avg_return_pct'), '+.2f')}%")
                    lines.append(f"- 最大回撤: {_safe_float(summary.get('max_drawdown_pct'))}%")
                    lines.append(f"- Sharpe: {_safe_float(summary.get('sharpe_ratio'))}")
                    lines.append(f"- 方向准确率: {_safe_float(summary.get('direction_accuracy_pct'))}%")
                    lines.append(f"- 中性率: {_safe_float(summary.get('neutral_rate_pct'))}%")
                    lines.append(f"- 止损触发率: {_safe_float(summary.get('stop_loss_trigger_rate'))}%")
                    lines.append(f"- 止盈触发率: {_safe_float(summary.get('take_profit_trigger_rate'))}%")
                    lines.append("")

                    advice = summary.get("advice_breakdown")
                    if advice:
                        lines.append("**按建议类型分解：**")
                        lines.append("")
                        lines.append("| 建议类型 | 数量 | 胜率 |")
                        lines.append("|----------|------|------|")
                        for adv, stats in advice.items():
                            n = stats.get("count", 0)
                            wr = stats.get("win_rate", 0)
                            lines.append(f"| {adv} | {n} | {wr:.1f}%")
                        lines.append("")
                else:
                    lines.append("> 无回测数据（可能信号不足或回测失败）")
                    lines.append("")

                lines.append("---")
                lines.append("")

        # ── Section 3: Summary ──
        lines.append("## 三、回测实现总结")
        lines.append("")
        lines.append(_BACKTEST_SUMMARY_TEXT)
        lines.append("")

        text = "\n".join(lines)
        output_path.write_text(text, encoding="utf-8")
        print(f"\n{'='*60}")
        print(f"[DEBUG REPORT] 调试报告已写入: {output_path}")
        print(f"{'='*60}")
        return output_path


class DebugReportAssembler:
    """Read per-stock JSON debug files and assemble a markdown report."""

    def assemble(
        self,
        code: str,
        name: str,
        fundamental_context: Optional[Dict] = None,
    ) -> Optional[Path]:
        """Assemble the debug report for the current run.

        Reads all JSON files in reports/debug/ and generates a single markdown.
        """
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        today = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = DEBUG_DIR / f"debug_{today}.md"

        # Collect all data
        valuations: List[Dict] = []
        backtests: List[Dict] = []

        # Read valuation JSON files
        for f in sorted(DEBUG_DIR.glob("*_valuation.json")):
            try:
                with open(f, 'r', encoding='utf-8') as fh:
                    data = json.load(fh)
                    valuations.append(data)
            except Exception:
                pass

        # Read backtest JSON files
        for f in sorted(DEBUG_DIR.glob("*_backtest.json")):
            try:
                with open(f, 'r', encoding='utf-8') as fh:
                    data = json.load(fh)
                    backtests.append(data)
            except Exception:
                pass

        if not valuations and not backtests:
            return None

        lines: List[str] = []
        lines.append(f"# 策略回测调试报告")
        lines.append(f"")
        lines.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"分析标的: {', '.join(set(v.get('code', '') for v in valuations))}")
        lines.append(f"")
        lines.append(f"---")
        lines.append(f"")

        # ── Section 1: ETF Valuation Details ──
        if valuations:
            lines.append(f"## 一、ETF 估值明细（PE/PB/PS/ROE + 分位点）")
            lines.append(f"")

            for vs in valuations:
                code = vs.get("code", "?")
                name = vs.get("name", "?")
                etf_val = vs.get("etf_valuation", {})

                if etf_val.get("status") != "ok":
                    lines.append(f"### {code} ({name})")
                    lines.append(f"")
                    lines.append(f"> 估值计算未成功 (status={etf_val.get('status', '?')})")
                    lines.append(f"")
                    continue

                vdata = etf_val.get("valuation", {})
                lines.append(f"### {code} ({name})")
                lines.append(f"")
                lines.append(f"- 指数: {vdata.get('index_code', '?')} — {vdata.get('index_name', '?')}")
                lines.append(f"- 数据类型: {vdata.get('data_type', '?')} | A股 {vdata.get('n_a_stocks', '?')}只 | HK {vdata.get('n_hk_stocks', '?')}只")
                lines.append(f"- 最新报告期: {vdata.get('latest_period', '?')}")
                lines.append(f"")

                # Current values
                cur = vdata.get("current", {})
                lines.append(f"**当前估值：**")
                lines.append(f"")
                lines.append(f"| PE_TTM | PB | PS | ROE |")
                lines.append(f"|--------|----|----|-----|")
                lines.append(
                    f"| {_safe_float(cur.get('PE_TTM'))} | {_safe_float(cur.get('PB'), '.4f')} | {_safe_float(cur.get('PS'), '.4f')} | {_safe_float(cur.get('ROE'))} |"
                )
                lines.append(f"")

                # Percentile windows
                pcts = vdata.get("percentiles", {})
                if pcts:
                    lines.append(f"**分位点明细（含 ALL 窗口）：**")
                    lines.append(f"")
                    lines.append(f"| 指标 | 窗口 | 当前值 | 最小值 | 最大值 | P25 | P50 | P75 | 分位% | 区间 |")
                    lines.append(f"|------|------|--------|--------|--------|-----|-----|-----|-------|------|")
                    for metric in ["PE_TTM", "PB", "PS"]:
                        if metric not in pcts or not pcts[metric]:
                            continue
                        for win in ["1Y", "3Y", "5Y", "ALL"]:
                            w = pcts[metric].get(win)
                            if not w:
                                continue
                            lines.append(
                                f"| {metric} | {win} | "
                                f"{_safe_float(w.get('current'))} | "
                                f"{_safe_float(w.get('min'))} | "
                                f"{_safe_float(w.get('max'))} | "
                                f"{_safe_float(w.get('p25'))} | "
                                f"{_safe_float(w.get('p50'))} | "
                                f"{_safe_float(w.get('p75'))} | "
                                f"{_safe_float(w.get('percentile'))}% | "
                                f"{w.get('zone', '?')} |"
                            )
                    lines.append(f"")

                # Elapsed time
                elapsed_ms = etf_val.get("elapsed_ms", "?")
                lines.append(f"- 估值计算耗时: {elapsed_ms}ms")
                lines.append(f"")
                lines.append(f"---")
                lines.append(f"")

        # ── Section 2: Strategy Signals + Backtest Results ──
        if backtests:
            lines.append(f"## 二、策略信号与回测结果")
            lines.append(f"")

            for bt in backtests:
                code = bt.get("code", "?")
                strategies = bt.get("strategies", [])
                if not strategies:
                    continue

                lines.append(f"### {code}")
                lines.append(f"")

                # Summary table
                lines.append(f"| # | 策略 | 模式 | 信号数 | 买入数 | 完成数 | 胜率 | 平均收益 | 最大回撤 | Sharpe |")
                lines.append(f"|---|------|------|--------|--------|--------|------|----------|----------|--------|")

                for i, ss in enumerate(strategies, 1):
                    sid = ss.get("strategy_id", "?")
                    dname = ss.get("display_name", "?")
                    summary = ss.get("summary") or {}

                    win_rate = summary.get("win_rate_pct")
                    avg_ret = summary.get("avg_return_pct")
                    max_dd = summary.get("max_drawdown_pct")
                    sharpe = summary.get("sharpe_ratio")
                    completed = summary.get("completed_count", 0)
                    mode = ss.get("mode", "?")
                    total_eval = summary.get("total_evaluations", 0)

                    wr_s = f"{win_rate:.1f}%" if win_rate is not None else "N/A"
                    ar_s = f"{avg_ret:+.2f}%" if avg_ret is not None else "N/A"
                    dd_s = f"{max_dd:.1f}%" if max_dd is not None else "N/A"
                    sh_s = f"{sharpe:.2f}" if sharpe is not None else "N/A"

                    lines.append(
                        f"| {i} | {dname} | {mode} | {total_eval} | {completed} | {completed} | {wr_s} | {ar_s} | {dd_s} | {sh_s} |"
                    )

                lines.append(f"")

                # Detailed per-strategy
                for ss in strategies:
                    sid = ss.get("strategy_id", "?")
                    dname = ss.get("display_name", "?")
                    summary = ss.get("summary") or {}

                    lines.append(f"#### [{sid}] {dname}")
                    lines.append(f"")

                    if summary:
                        lines.append(f"**回测摘要：**")
                        lines.append(f"")
                        lines.append(f"- 模式: {summary.get('mode', '?')}")
                        lines.append(f"- 总评估: {summary.get('total_evaluations', 0)} | 完成: {summary.get('completed_count', 0)}")
                        lines.append(f"- 胜率: {_safe_float(summary.get('win_rate_pct'))}%")
                        lines.append(f"- 平均收益: {_safe_float(summary.get('avg_return_pct'), '+.2f')}%")
                        lines.append(f"- 最大回撤: {_safe_float(summary.get('max_drawdown_pct'))}%")
                        lines.append(f"- Sharpe: {_safe_float(summary.get('sharpe_ratio'))}")
                        lines.append(f"- 方向准确率: {_safe_float(summary.get('direction_accuracy_pct'))}%")
                        lines.append(f"- 中性率: {_safe_float(summary.get('neutral_rate_pct'))}%")
                        lines.append(f"- 止损触发率: {_safe_float(summary.get('stop_loss_trigger_rate'))}%")
                        lines.append(f"- 止盈触发率: {_safe_float(summary.get('take_profit_trigger_rate'))}%")
                        lines.append(f"")

                        # Advice breakdown
                        advice = summary.get("advice_breakdown")
                        if advice:
                            lines.append(f"**按建议类型分解：**")
                            lines.append(f"")
                            lines.append(f"| 建议类型 | 数量 | 胜率 |")
                            lines.append(f"|----------|------|------|")
                            for adv, stats in advice.items():
                                n = stats.get("count", 0)
                                wr = stats.get("win_rate", 0)
                                lines.append(f"| {adv} | {n} | {wr:.1f}%")
                            lines.append(f"")
                    else:
                        lines.append(f"> 无回测数据（可能信号不足或回测失败）")
                        lines.append(f"")

                    lines.append(f"---")
                    lines.append(f"")

        # ── Section 3: Backtest Implementation Summary ──
        lines.append(f"## 三、回测实现总结")
        lines.append(f"")
        lines.append(_BACKTEST_SUMMARY_TEXT)
        lines.append(f"")

        text = "\n".join(lines)
        output_path.write_text(text, encoding="utf-8")
        print(f"\n{'='*60}")
        print(f"[DEBUG REPORT] 调试报告已写入: {output_path}")
        print(f"{'='*60}")
        return output_path


# ── Backtest implementation summary text ──
_BACKTEST_SUMMARY_TEXT = """\
### 整体架构

回测系统分为三层：

1. **BacktestEngine**（`src/core/backtest_engine.py`）— 底层评估器，无状态纯函数
   - `evaluate_single()`: 给定操作建议、起始价、未来N日K线，计算收益、方向正确性、止盈/止损触发情况
   - `_classify_outcome()`: 根据预期方向和实际收益，判定 win/loss/neutral
   - `_evaluate_targets()`: 扫描K线检查止损/止盈触发点
   - `compute_summary()`: 聚合多个 BacktestResult 计算胜率、平均收益、最大回撤等

2. **StrategyBacktestEngine**（`src/core/strategy_backtest_engine.py`）— 策略层编排器
   - 对每只股票，依次调用各策略的 SignalExtractor.extract_signals()
   - 过滤出买入信号，对每个信号调用 BacktestEngine.evaluate_single() 评估未来30日表现
   - 生成 BacktestResult ORM 对象并批量保存到数据库

3. **StrategyBacktestService**（`src/services/strategy_backtest_service.py`）— 服务层
   - 从数据库获取 OHLCV 数据，调用 StrategyBacktestEngine 执行回测
   - 保存结果到数据库，重新计算汇总统计
   - 提供 get_all_summaries() 供 LLM 工具调用

### 策略体系

共 11 个策略（SignalExtractor）：

| # | 策略ID | 中文名 | 模式 | 信号规则简述 |
|---|--------|--------|------|-------------|
| 1 | bull_trend | 默认多头趋势 | full | MA5>MA10>MA20 + 回调至MA5/MA10附近 |
| 2 | ma_golden_cross | 均线金叉 | full | MA5上穿MA10 + MACD金叉 + 放量 |
| 3 | volume_breakout | 放量突破 | full | 突破20日高点 + 量比>2 |
| 4 | shrink_pullback | 缩量回踩 | full | 多头排列 + 缩量回踩均线 |
| 5 | bottom_volume | 底部放量 | full | 下跌15%+ + 放量阳线 |
| 6 | box_oscillation | 箱体震荡 | partial | 60日聚类箱体，接近底部买入 |
| 7 | chan_theory | 缠论 | partial | MACD底背离 |
| 8 | emotion_cycle | 情绪周期 | partial | 缩量地量 + 价格接近MA20 |
| 9 | wave_theory | 波浪理论 | partial | 斐波那契38.2%-61.8%回撤位 |
| 10 | one_yang_three_yin | 一阳三阴 | full | 5日K线形态模式 |
| 11 | etf_valuation | 估值分位 | full | PE/PB/PS综合分位<20%买入,>80%卖出 |

**full vs partial**: full = 完整量化回测（所有规则可回测），partial = 部分量化（规则不完全可回测）。

### 回测参数

- **评估窗口**: 30个交易日（`eval_window_days=30`，可通过 `STRATEGY_BACKTEST_EVAL_WINDOW_DAYS` 环境变量调整）
- **回测历史**: 720个交易日（~3年，`_ensure_agent_history` 默认值）
- **中性带宽**: 2%（收益在±2%内判定为neutral）
- **引擎版本**: v1

### 回测流程

```
OHLCV 数据 (720日)
    ↓
compute_all_indicators() → 添加 MA/MACD/RSI/VOL_RATIO
    ↓
SignalExtractor.extract_signals(df, context) → List[SignalResult]
    ↓  过滤 buy signals
对每个买入信号:
    BacktestEngine.evaluate_single()
        → 取未来30日K线
        → 计算收益、方向正确性
        → 检查止损/止盈触发
        → 返回评估结果 dict
    → 包装为 BacktestResult
    ↓
保存到数据库 (backtest_results 表)
    ↓
重新计算汇总统计 (backtest_summaries 表)
    → 胜率、平均收益、最大回撤、Sharpe比率等
```

### ETF 估值策略（新增第12策略）

- **数据源**: PE_TTM/PB/PS 来自 EtfValuationService 整体法计算，ALL 窗口分位点
- **混合算法**: `blended = 0.6 * (PE分位+PB分位+PS分位)/3 + 0.4 * 价格分位`
  - 60% 来自 PE/PB/PS 综合估值分位（反映当前基本面相对历史的位置）
  - 40% 来自历史价格分位（作为历史估值水平的代理）
- **信号规则**:
  - blended < 20% → buy（低估），置信度 0.5~0.9
  - blended > 80% → sell（高估），置信度 0.5~0.9
  - 20%~80% → hold（合理区间），不生成信号
- **缓存**:
  - 股票级缓存（EtfValuationCache）：daily_basic 增量缓存，income/balancesheet 7天TTL
  - 索引级缓存（IndexValuationCache）：最终结果同日复用，跨日自动失效

### 已知限制

1. **前视偏差风险**: etf_valuation 策略使用 ALL 窗口分位点，理论上包含了"未来"数据（全部历史），
   但回测中每个信号日使用的是同一套 ALL 分位点（即当前计算的最新值），这可能导致轻微的前视偏差。
   理想做法是按历史时点滚动计算分位点，但这需要保存每个时点的完整 PE/PB/PS 序列。

2. **信号密度**: etf_valuation 可能产生大量连续的同方向信号（如连续100天都显示低估买入），
   导致回测样本间存在自相关性。

3. **个股 vs ETF**: 估值策略仅对 ETF 有效，个股无 PE/PB/PS 历史分位数据。
"""
