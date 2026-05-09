# -*- coding: utf-8 -*-
"""Index-specific valuation indicator configuration.

Maps index names to their most appropriate primary and secondary valuation
indicators. Different indices have different sector compositions, so the
most meaningful metric varies:

- Bank/financial-heavy indices (上证50, 中证红利) → PB primary
- Broad blue-chip indices (沪深300, 标普500) → PE primary
- Tech growth indices (科创50, 纳斯达克) → PS primary

New indices can be added by extending INDEX_INDICATOR_CONFIG below.
"""

from typing import Dict, List

IndexIndicatorConfig = Dict[str, Dict[str, object]]

# Match order matters — first substring match wins.
INDEX_INDICATOR_CONFIG: IndexIndicatorConfig = {
    # ── PS primary: tech/growth where earnings may be negative ──
    "科创人工智能": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "科创板 AI，盈利不稳定时 PS 评估收入增长质量",
    },
    "创业板人工智能": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "创业板 AI 主题，科技成长优先看收入规模",
    },
    "人工智能": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "AI 主题，高研发投入期 PS 比 PE 更能反映成长性",
    },
    "沪港深互联网": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "互联网科技，用户增长与收入规模优先",
    },
    "恒生科技": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "港股科技龙头，PS 评估平台型公司收入质量",
    },
    "恒生港股通科技": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "港股通科技，PS 评估 AI/半导体等硬科技收入质量",
    },
    "科创50": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "高成长科技股，盈利不稳定时 PS 评估收入增长质量",
    },
    "纳斯达克": {
        "primary": "PS",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "科技成长为主，PS 评估高增长未盈利公司的收入质量",
    },
    # ── PB primary: financial / asset-heavy / dividend value ──
    "非银行金融": {
        "primary": "PB",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "证券保险等非银金融，PB 评估周期底部与反弹弹性",
    },
    "银行": {
        "primary": "PB",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "银行业资产驱动，PB 看资产质量与安全边际",
    },
    "证券龙头": {
        "primary": "PB",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "证券行业周期性强，PB 捕捉行业低谷与牛市弹性",
    },
    "红利低波": {
        "primary": "PB",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "红利/低波动策略，核心看股息率+PB，PB 捕捉深度价值与防御性机会",
    },
    "上证50": {
        "primary": "PB",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "金融/银行权重高，PB 看资产安全边际与极端低估机会",
    },
    "中证红利": {
        "primary": "PB",
        "secondary": ["PE_TTM", "ROE"],
        "reason": "红利/价值策略，PB 捕捉深度价值与极端低估机会",
    },
    # ── PE_TTM primary: broad market / consumer / cyclical ──
    "标普500信息科技": {
        "primary": "PE_TTM",
        "secondary": ["PS", "ROE"],
        "reason": "美股科技巨头虽有盈利，但收入增长比资产更重要，PS 辅助验证",
    },
    "沪深300": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "宽基蓝筹指数，PE 看估值中枢与周期位置",
    },
    "中证500": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "中盘成长，PE 为主兼顾盈利增长趋势",
    },
    "创业板": {
        "primary": "PE_TTM",
        "secondary": ["PS", "ROE"],
        "reason": "成长型创新企业，部分未盈利，PE 为主、PS 补充验证",
    },
    "军工": {
        "primary": "PE_TTM",
        "secondary": ["PS", "ROE"],
        "reason": "军工企业盈利波动大，PE 为主、PS 交叉验证收入趋势",
    },
    "农业": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "强周期行业，单独 PE 易被周期扭曲，PB 辅助判断底部",
    },
    "汽车": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "周期行业，PE 为主、PB 结合资产价值判断底部",
    },
    "恒生": {
        "primary": "PE_TTM",
        "secondary": ["PB", "PS"],
        "reason": "港股宽基，PE 为主，关注 ROE 下行与流动性风险",
    },
    "标普500": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "美股蓝筹基准，PE 为核心长期估值锚",
    },
    "道琼斯": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "美股价值蓝筹，PE 看工业/消费巨头估值",
    },
    "日经": {
        "primary": "PE_TTM",
        "secondary": ["PB", "ROE"],
        "reason": "日本宽基指数，PE 结合日元汇率综合判断",
    },
}

DEFAULT_INDICATOR_CONFIG: Dict[str, object] = {
    "primary": "PE_TTM",
    "secondary": ["PB", "ROE"],
    "reason": "宽基指数默认估值逻辑 — PE 看周期，PB 看底部",
}


def resolve_indicator_config(index_name: str) -> Dict[str, object]:
    """Resolve indicator priority for an index by name.

    Matches ``index_name`` against config keys by substring (first match
    wins). Falls back to DEFAULT_INDICATOR_CONFIG if no match.

    Returns a dict with keys: index_category, primary, secondary, reason.
    """
    if index_name:
        for key, cfg in INDEX_INDICATOR_CONFIG.items():
            if key in index_name:
                result = dict(cfg)
                result["index_category"] = key
                return result
    result = dict(DEFAULT_INDICATOR_CONFIG)
    result["index_category"] = ""
    return result
