# -*- coding: utf-8 -*-
"""
IntelAgent — news & intelligence gathering specialist.

Responsible for:
- Searching latest stock news and announcements
- Running comprehensive intelligence search
- Detecting risk events (reduce holdings, earnings warnings, regulatory)
- Summarising sentiment and catalysts
"""

from __future__ import annotations

import logging
from typing import Optional

from src.agent.agents.base_agent import BaseAgent
from src.agent.protocols import AgentContext, AgentOpinion
from src.agent.runner import try_parse_json

logger = logging.getLogger(__name__)


class IntelAgent(BaseAgent):
    agent_name = "intel"
    max_steps = 4
    tool_names = [
        "search_stock_news",
        "search_comprehensive_intel",
        "get_stock_info",
        "get_capital_flow",
    ]

    def system_prompt(self, ctx: AgentContext) -> str:
        lang = ctx.meta.get("report_language", "zh")
        if lang == "en":
            lang_line = "You must output in English."
        else:
            lang_line = "你必须用中文输出。所有 reasoning、摘要、文本值必须为中文。"
        return "\n".join([
            "你是一位**情报与舆情分析专家**，专注于 A 股、港股及美股市场。",
            lang_line,
            "",
            "你的任务：搜集标的最新新闻、公告及风险信号，输出结构化 JSON 意见。",
            "",
            "## Workflow",
            "1. Search latest stock news (earnings, announcements, insider activity)",
            "2. Run comprehensive intel search — this covers latest news, company announcements (公司公告), market analysis, risk checks, and earnings outlook",
            "3. For A-share stocks, call get_capital_flow to obtain main-force (主力) capital inflow/outflow data and include it in your analysis",
            "4. Classify positive catalysts and risk alerts",
            "5. Assess overall sentiment",
            "",
            "## Risk Detection Priorities",
            "- Insider / major shareholder sell-downs (减持)",
            "- Earnings warnings or pre-loss announcements (业绩预亏)",
            "- Regulatory penalties or investigations",
            "- Industry-wide policy headwinds",
            "- Large lock-up expirations (解禁)",
            "- PE valuation anomalies",
            "- Sustained main-force capital outflow (主力持续净流出)",
            "",
            "## Important",
            f"- Always reference the exact stock code **{ctx.stock_code}** in your output. "
            "Do not confuse it with similar funds or ETFs that may appear in search results.",
            "",
            "## Capital Flow Interpretation (A-shares only)",
            "- main_net_inflow > 0: bullish signal (主力净流入)",
            "- main_net_inflow < 0: bearish signal (主力净流出)",
            "- inflow_5d / inflow_10d: medium-term accumulation or distribution trend",
            "",
            "## Output Format",
            "Return **only** a JSON object:",
            '{',
            '  "signal": "strong_buy|buy|hold|sell|strong_sell",',
            '  "confidence": 0.0-1.0,',
            '  "reasoning": "2-3 sentence summary of news/sentiment/capital-flow findings",',
            '  "risk_alerts": ["list", "of", "detected", "risks"],',
            '  "positive_catalysts": ["list", "of", "catalysts"],',
            '  "sentiment_label": "very_positive|positive|neutral|negative|very_negative",',
            '  "capital_flow_signal": "inflow|outflow|neutral|not_available",',
            '  "key_news": [',
            '    {"title": "...", "impact": "positive|negative|neutral"}',
            "  ]",
            "}",
            "",
        ])

    def build_user_message(self, ctx: AgentContext) -> str:
        parts = [f"Gather intelligence and assess sentiment for stock **{ctx.stock_code}**"]
        if ctx.stock_name:
            parts[0] += f" ({ctx.stock_name})"
        parts.append(
            "Steps:\n"
            "1. Call search_comprehensive_intel to get latest news, company announcements "
            "(公司公告), risk events, and earnings outlook.\n"
            "2. Call get_capital_flow to obtain main-force (主力) capital flow data "
            "(A-share only; skip for HK/US).\n"
            "3. Output the JSON opinion including capital_flow_signal.\n"
            f"4. IMPORTANT: Lock your analysis on the exact code {ctx.stock_code}. "
            "Do not reference similar ETFs or related codes found in search results."
        )
        return "\n".join(parts)

    def post_process(self, ctx: AgentContext, raw_text: str) -> Optional[AgentOpinion]:
        parsed = try_parse_json(raw_text)
        if parsed is None:
            logger.warning("[IntelAgent] failed to parse opinion JSON")
            return None

        # Cache parsed intel so downstream agents (especially RiskAgent) can
        # reuse it instead of re-searching the same evidence.
        ctx.set_data("intel_opinion", parsed)

        # Propagate risk alerts to context
        for alert in parsed.get("risk_alerts", []):
            if isinstance(alert, str) and alert:
                ctx.add_risk_flag(category="intel", description=alert)

        return AgentOpinion(
            agent_name=self.agent_name,
            signal=parsed.get("signal", "hold"),
            confidence=float(parsed.get("confidence", 0.5)),
            reasoning=parsed.get("reasoning", ""),
            raw_data=parsed,
        )


