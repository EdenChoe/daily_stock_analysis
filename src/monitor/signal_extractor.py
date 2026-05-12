# -*- coding: utf-8 -*-
"""Parse buy/sell signals from AnalysisResult text."""

from dataclasses import dataclass
from typing import Optional

# Maps Chinese operation_advice values to signal constants
_BUY_WORDS = {"买入", "加仓"}
_SELL_WORDS = {"卖出", "减仓"}
_HOLD_WORDS = {"持有", "观望"}


def _advice_to_signal(advice: Optional[str]) -> str:
    """Convert Chinese operation advice text to BUY/HOLD/SELL signal."""
    if not advice or not isinstance(advice, str):
        return "HOLD"
    advice = advice.strip()
    if not advice:
        return "HOLD"
    if advice in _BUY_WORDS:
        return "BUY"
    if advice in _SELL_WORDS:
        return "SELL"
    return "HOLD"


@dataclass
class MonitorSignal:
    """Trading signal for a monitored stock, split by position status."""

    code: str
    name: str
    no_position_signal: str   # BUY | HOLD | SELL — advice for those NOT holding
    has_position_signal: str  # BUY | HOLD | SELL — advice for those holding
    confidence: str           # 高 | 中 | 低
    current_price: Optional[float] = None
    change_pct: Optional[float] = None
    # Baseline report context (for notification enrichment)
    analysis_summary: str = ""
    buy_reason: str = ""
    report_operation_advice: str = ""
    trend_prediction: str = ""
    no_position_text: str = ""   # 空仓买卖点原文
    has_position_text: str = ""  # 持仓买卖点原文
    # Structured sniper points (Float from AnalysisHistory)
    ideal_buy: Optional[float] = None
    secondary_buy: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None


class SignalExtractor:
    """Extract trading signals from an AnalysisResult.

    Uses the dashboard's position_advice when available; otherwise falls
    back to the generic operation_advice for both position perspectives.
    """

    def extract(self, result) -> MonitorSignal:
        """Parse an AnalysisResult into a MonitorSignal.

        Args:
            result: src.analyzer.AnalysisResult instance

        Returns:
            MonitorSignal with no_position_signal and has_position_signal decoded
        """
        code = result.code or ""
        name = result.name or code

        # Use position-specific advice when available in the dashboard
        no_pos_advice = result.get_position_advice(has_position=False)
        has_pos_advice = result.get_position_advice(has_position=True)

        confidence = (result.confidence_level or "").strip()
        if not confidence:
            confidence = "中"

        return MonitorSignal(
            code=code,
            name=name,
            no_position_signal=_advice_to_signal(no_pos_advice),
            has_position_signal=_advice_to_signal(has_pos_advice),
            confidence=confidence,
            current_price=result.current_price,
            change_pct=result.change_pct,
            analysis_summary=(result.analysis_summary or "").strip(),
            buy_reason=(result.buy_reason or "").strip(),
            report_operation_advice=(result.operation_advice or "").strip(),
            trend_prediction=(result.trend_prediction or "").strip(),
            ideal_buy=getattr(result, 'ideal_buy', None),
            secondary_buy=getattr(result, 'secondary_buy', None),
            stop_loss=getattr(result, 'stop_loss', None),
            take_profit=getattr(result, 'take_profit', None),
        )
