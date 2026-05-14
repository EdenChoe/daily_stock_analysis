# 交易策略目录 / Trading Strategies

本目录存放 **自然语言交易策略文件**（YAML 格式）。系统启动时自动加载此目录下所有 `.yaml` 文件。

对用户和文档，我们继续把这些能力称为“策略”；在代码、配置和 API 字段里，它们统一命名为 `skill`，你可以把它理解为“可复用的策略能力包”。

## 如何编写自定义策略（Strategy Skill）

只需创建一个 `.yaml` 文件，用中文（或任意语言）描述你的交易策略即可，**无需编写任何代码**。

### 最简模板

```yaml
name: my_strategy          # 唯一标识（英文，下划线连接）
display_name: 我的策略      # 显示名称（中文）
description: 简短描述策略用途

instructions: |
  你的策略描述...
  用自然语言写出判断标准、入场条件、出场条件等。
  可以引用工具名称（如 get_daily_history、analyze_trend）来指导 AI 使用哪些数据。
```

### 完整模板

```yaml
name: my_strategy
display_name: 我的策略
description: 简短描述策略适用的市场场景

# 策略分类：trend（趋势）、pattern（形态）、reversal（反转）、framework（框架）
category: trend

# 关联的核心交易理念编号（1-7），可选
core_rules: [1, 2]

# 策略需要使用的工具列表，可选
# 可用工具：get_daily_history, analyze_trend, get_realtime_quote,
#           get_sector_rankings, search_stock_news
required_tools:
  - get_daily_history
  - analyze_trend

# 可选别名（用于 /ask 等自然语言技能选择）
aliases: [我的战法, 我的模型]

# 以下元数据用于驱动默认行为（可选）
# default_active: 是否属于默认激活技能集
# default_router: 是否属于路由 fallback 技能集
# default_priority: 默认展示/排序优先级，数值越小越靠前
# market_regimes: 该技能优先适配的市场状态标签
default_active: true
default_router: false
default_priority: 100
market_regimes: [trending_up]

# 策略详细说明（自然语言，支持 Markdown 格式）
instructions: |
  **我的策略名称**

  判断标准：

  1. **条件一**：
     - 使用 `analyze_trend` 检查均线排列。
     - 描述你期望看到的趋势特征...

  2. **条件二**：
     - 描述量能要求...

  评分调整：
  - 满足条件时建议的 sentiment_score 调整
  - 在 `buy_reason` 中注明策略名称
```

### 核心交易理念参考

| 编号 | 理念 |
|------|------|
| 1 | 严进策略：乖离率 < 5% 才考虑入场 |
| 2 | 趋势交易：MA5 > MA10 > MA20 多头排列 |
| 3 | 效率优先：量能确认趋势有效性 |
| 4 | 买点偏好：优先回踩均线支撑 |
| 5 | 风险排查：利空新闻一票否决 |
| 6 | 量价配合：成交量验证价格运动 |
| 7 | 强势趋势股放宽：龙头股可适当放宽标准 |

## 自定义策略目录

除了本目录（内置策略），你还可以通过环境变量指定额外的自定义策略目录：

```env
AGENT_SKILL_DIR=./my_skills
```

系统会同时加载内置策略和自定义策略。如果名称冲突，自定义策略覆盖内置策略。

环境变量名仍然是 `AGENT_SKILL_DIR`，这是内部统一命名后的配置入口；在产品语义上，它依然表示”自定义策略目录”。

## 活跃技能清单

| 技能 | 市场状态 | 用途 |
|------|---------|------|
| bull_trend | trending_up | 默认多头趋势分析 |
| ma_golden_cross | trending_up | 均线金叉确认 |
| volume_breakout | trending_up | 放量突破形态 |
| box_oscillation | sideways | 箱体震荡交易 |
| shrink_pullback | trending_down / sideways | 缩量回踩确认 |
| etf_valuation | any | ETF/指数估值分位分析（回测路径因前瞻偏差返回空信号，LLM 路径正常） |

## 未启用技能（可通过 .env 恢复）

以下技能在 28 只 ETF 实际运行中从未被路由匹配，当前未在 `.env` 的 `AGENT_SKILLS` 中启用：

| 技能 | 原市场状态 | 未启用原因 |
|------|-----------|-----------|
| chan_theory | volatile | 28 次中从未检测到 volatile 状态 |
| wave_theory | volatile | 同上 |
| emotion_cycle | sector_hot | sector_hot 状态从未检测到 |
| dragon_head | sector_hot | 同上，短线投机策略不适合 ETF 分析 |
| bottom_volume | trending_down | trending_down 状态未出现 |

如需启用某个技能，只需在 `.env` 的 `AGENT_SKILLS` 中添加其名称，重启即可生效。

## Changelog

- 2026-05-14 — etf_valuation 回测路径因前瞻偏差返回空信号（LLM 路径正常）；bull_trend 卖出信号修正（MA5 下穿 MA20 死叉）
- 2026-05-08 — 通过 .env AGENT_SKILLS 控制策略加载，排除 6 个从未被调用的技能
- 2026-05-04 — 新增 etf_valuation.yaml 估值策略配置
- 2026-04-30 — 初始版本，支持 YAML 策略加载
