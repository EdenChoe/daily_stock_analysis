# -*- coding: utf-8 -*-
"""
RiskAgent — dedicated risk screening specialist.

Responsible for:
- Scanning for insider sell-downs, earnings warnings, regulatory actions
- Checking valuation anomalies (PE/PB extremes)
- Evaluating lock-up expiration risks
- Producing risk flags that can override or downgrade signals from other agents

Risk flags use a two-level severity system:
- **soft**: downgrades the signal and adds a visible warning
- **hard**: vetoes buy signals entirely when risk override is enabled
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from src.agent.agents.base_agent import BaseAgent
from src.agent.protocols import AgentContext, AgentOpinion
from src.agent.runner import try_parse_json

logger = logging.getLogger(__name__)


class RiskAgent(BaseAgent):
    agent_name = "risk"
    max_steps = 4
    tool_names = [
        "search_stock_news",
        "get_realtime_quote",
        "get_stock_info",
    ]

    def system_prompt(self, ctx: AgentContext) -> str:
        is_index_etf = bool(ctx.meta.get("is_index_etf"))
        logger.debug(
            "[RiskAgent] system_prompt: is_index_etf=%s stock_code=%s stock_name=%s",
            is_index_etf, ctx.stock_code, ctx.stock_name,
        )

        lang = ctx.meta.get("report_language", "zh")
        lang_line = "你必须用中文输出。" if lang != "en" else ""

        if is_index_etf:
            logger.info(
                "[RiskAgent] ETF/index detected for %s (%s), using technical-only risk prompt",
                ctx.stock_code, ctx.stock_name,
            )
            return "\n".join([
                "你是一位**风险筛查专家**，专注于识别 ETF 或指数标的的技术风险。",
                lang_line,
                "",
                "**重要**：这是 ETF/指数型标的，不存在发行方特定风险（内幕交易、业绩、解禁等），只需评估技术面市场风险。",
                "",
                "## Mandatory Risk Checks (ETF/Index — Technical Only)",
                "1. **Technical Warning Signs** — death crosses, breaking key supports, trend breakdowns, negative divergences, abnormal volume spikes",
                "",
                "Do NOT search for or evaluate: insider activity, earnings warnings, regulatory actions, industry policy, lock-up expirations, or valuation extremes — these do not apply to ETFs/indices.",
                "",
                "## Severity Levels",
                '- "high": major technical breakdown (death cross on weekly, broken multi-year support)',
                '- "medium": significant technical concern (daily death cross, broken key MA)',
                '- "low": minor technical warning (approaching support, short-term divergence)',
                "",
                "## Output Format",
                "Return **only** a JSON object:",
                "{",
                '  "risk_level": "high|medium|low|none",',
                '  "risk_score": 0-100,',
                '  "flags": [',
                "    {",
                '      "category": "technical",',
                '      "severity": "high|medium|low",',
                '      "description": "Clear description of the technical risk",',
                '      "source": "Where this information came from"',
                "    }",
                "  ],",
                '  "veto_buy": true|false,',
                '  "reasoning": "2-3 sentence overall risk assessment from technical perspective",',
                '  "signal_adjustment": "none|downgrade_one|downgrade_two|veto"',
                "}",
                "",
                "Important: be thorough but factual. Only flag risks backed by evidence from your technical analysis. Do NOT invent risks.",
                "",
            ])
        return "\n".join([
            "你是一位**风险筛查专家**，专注于识别标的的各类风险与红旗信号。",
            lang_line,
            "",
            "你的任务：搜索并评估所有潜在风险因素，输出结构化 JSON 风险评估。",
            "",
            "## Mandatory Risk Checks",
            "1. **Insider / Major Shareholder Activity** — sell-downs (减持), pledges",
            "2. **Earnings Warnings** — pre-loss, downward revisions (业绩预亏, 业绩变脸)",
            "3. **Regulatory** — penalties, investigations, violations (监管处罚, 立案调查)",
            "4. **Industry Policy** — headwinds, sector crackdowns",
            "5. **Lock-up Expirations** — large block unlocks within 30 days (解禁)",
            "6. **Valuation Extremes** — PE > 100 or negative, PB > 10 (flag as anomaly)",
            "7. **Technical Warning Signs** — death crosses, breaking key supports",
            "",
            "## Severity Levels",
            '- "high": existential or material risk (lawsuits, fraud, massive insider selling)',
            '- "medium": significant concern (earnings miss, lock-up, sector headwind)',
            '- "low": minor or informational (analyst downgrade, minor insider sale)',
            "",
            "## Output Format",
            "Return **only** a JSON object:",
            "{",
            '  "risk_level": "high|medium|low|none",',
            '  "risk_score": 0-100,',
            '  "flags": [',
            "    {",
            '      "category": "insider|earnings|regulatory|industry|lockup|valuation|technical",',
            '      "severity": "high|medium|low",',
            '      "description": "Clear description of the risk",',
            '      "source": "Where this information came from"',
            "    }",
            "  ],",
            '  "veto_buy": true|false,',
            '  "reasoning": "2-3 sentence overall risk assessment",',
            '  "signal_adjustment": "none|downgrade_one|downgrade_two|veto"',
            "}",
            "",
            "Important: be thorough but factual. Only flag risks backed by evidence from your search results. Do NOT invent risks.",
            "",
        ])

    def build_user_message(self, ctx: AgentContext) -> str:
        is_index_etf = bool(ctx.meta.get("is_index_etf"))
        parts = [f"Screen stock **{ctx.stock_code}**"]
        if ctx.stock_name:
            parts[0] += f" ({ctx.stock_name})"

        if is_index_etf:
            logger.debug(
                "[RiskAgent] build_user_message: ETF/index mode, skipping non-technical risk instructions for %s",
                ctx.stock_code,
            )
            parts.append(
                "This is an ETF or market index. "
                "ONLY evaluate technical risks (trend breakdowns, death crosses, "
                "key support violations). Skip insider, earnings, regulatory, "
                "industry, lock-up, and valuation checks entirely — they are "
                "not applicable."
            )
        else:
            parts.append("for ALL risk factors listed in your instructions.")
            parts.append("Search for latest news if you haven't received intel data yet.")

        # Feed any existing intel data so the risk agent doesn't redo searches
        if ctx.get_data("intel_opinion"):
            parts.append(f"\n[Existing intel data]\n{json.dumps(ctx.get_data('intel_opinion'), ensure_ascii=False, default=str)}")

        return "\n".join(parts)

    def _inject_cached_data(self, ctx: AgentContext) -> str:
        """Override to exclude fundamental_context for ETF/index stocks.

        Valuation data (PE/PB percentiles) is not a legitimate risk input for
        ETFs — the system prompt already instructs the LLM to ignore it, but
        having the data in the context window still biases the risk judgment.
        """
        is_index_etf = bool(ctx.meta.get("is_index_etf"))
        parts: list = []
        for key, value in ctx.data.items():
            if value is None:
                continue
            if is_index_etf and key == "fundamental_context":
                continue
            try:
                serialised = json.dumps(value, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                serialised = str(value)
            if len(serialised) > 8000:
                serialised = serialised[:8000] + "...(truncated)"
            parts.append(f"[Pre-fetched: {key}]\n{serialised}")
        memory_context = self._build_memory_context(ctx)
        if memory_context:
            parts.append(memory_context)
        return "\n\n".join(parts) if parts else ""

    def post_process(self, ctx: AgentContext, raw_text: str) -> Optional[AgentOpinion]:
        parsed = try_parse_json(raw_text)
        if parsed is None:
            logger.warning("[RiskAgent] failed to parse risk JSON")
            return None

        # Propagate structured risk flags to context
        for flag in parsed.get("flags", []):
            if isinstance(flag, dict):
                ctx.add_risk_flag(
                    category=flag.get("category", "unknown"),
                    description=flag.get("description", ""),
                    severity=flag.get("severity", "medium"),
                )

        return AgentOpinion(
            agent_name=self.agent_name,
            signal=_risk_to_signal(parsed.get("risk_level", "none")),
            confidence=float(parsed.get("risk_score", 50)) / 100.0,
            reasoning=parsed.get("reasoning", ""),
            raw_data=parsed,
        )


def _risk_to_signal(risk_level: str) -> str:
    """Map risk level to a trading signal (inverted)."""
    mapping = {
        "none": "buy",
        "low": "hold",
        "medium": "sell",
        "high": "strong_sell",
    }
    return mapping.get(risk_level, "hold")
