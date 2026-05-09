# -*- coding: utf-8 -*-
"""Strategy backtest tool for Agent.

Exposes per-strategy historical backtest performance to the LLM,
so it can choose strategies based on data rather than prompt text alone.
"""

import logging

from src.agent.tools.registry import ToolParameter, ToolDefinition

logger = logging.getLogger(__name__)

_svc = None


def _get_svc():
    global _svc
    if _svc is None:
        from src.services.strategy_backtest_service import StrategyBacktestService
        _svc = StrategyBacktestService()
    return _svc


def _handle_get_strategy_backtest_summary(stock_code: str, eval_window_days: int = 30) -> dict:
    """Get per-strategy backtest summary for a specific stock."""
    logger.info("[BACKTEST-TOOL-CALL] get_strategy_backtest_summary 被调用 | stock_code=%s | eval_window_days=%s", stock_code, eval_window_days)
    try:
        svc = _get_svc()
        summaries = svc.get_all_summaries(stock_code, eval_window_days=eval_window_days)

        result = {
            "stock_code": stock_code,
            "eval_window_days": eval_window_days,
            "strategies": [],
        }

        for s in summaries:
            entry = {
                "id": s["id"],
                "name": s["name"],
                "mode": s.get("mode", "unknown"),
                "total_signals": s.get("total_evaluations", 0),
                "win_rate_pct": s.get("win_rate_pct"),
                "avg_return_pct": s.get("avg_return_pct"),
                "max_drawdown_pct": s.get("max_drawdown_pct"),
                "sharpe_ratio": s.get("sharpe_ratio"),
                "note": s.get("note"),
            }
            result["strategies"].append(entry)

        logger.info("[BACKTEST-TOOL-CALL] get_strategy_backtest_summary 结果: %d strategies for %s", len(summaries), stock_code)
        return result
    except Exception:
        logger.warning("[backtest_tools] get_strategy_backtest_summary error", exc_info=True)
        return {"error": "Failed to retrieve strategy backtest summaries."}


get_strategy_backtest_summary_tool = ToolDefinition(
    name="get_strategy_backtest_summary",
    description=(
        "获取某只股票各交易策略的历史回测表现。返回每个策略的胜率、平均收益率、最大回撤、夏普比率。"
        "用于基于历史数据评估哪个策略最适合当前标的，而非仅依赖策略描述文本。"
    ),
    parameters=[
        ToolParameter(
            name="stock_code",
            type="string",
            description="股票代码，如 '600519'",
            required=True,
        ),
        ToolParameter(
            name="eval_window_days",
            type="integer",
            description="评估窗口天数（默认 30），即信号产生后观察多少个交易日",
            required=False,
            default=30,
        ),
    ],
    handler=_handle_get_strategy_backtest_summary,
    category="data",
)


ALL_STRATEGY_BACKTEST_TOOLS = [get_strategy_backtest_summary_tool]
