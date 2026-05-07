# ETF 估值计算 — 设计文档

## 概述

对 ETF 对应的底层指数进行整体估值，计算 PE（市盈率）、PB（市净率）、PS（市销率）三个指标及其在多个历史窗口中的百分位。

核心代码：`src/services/etf_valuation_service.py`

## 整体法（Aggregate Method）

采用**整体法**而非简单加权平均：

```
PE = Σ(成分股总市值_元) / Σ(成分股净利润_元)
PB = Σ(成分股总市值_元) / Σ(成分股净资产_元)
PS = Σ(成分股总市值_元) / Σ(成分股营业收入_元)
```

### 为什么用整体法？

- 简单加权平均 PE 会被极端值（亏损股 PE 为负、微利股 PE 极大）严重扭曲
- 整体法直接计算指数组合的总市值除以总利润，等价于"把指数当成一家公司"来计算
- 与指数编制公司的官方方法一致

## 数据流程

```
index_weight (指数权重)
    ↓
daily_basic (市值、PE/PB/PS TTM 值)    income (利润表：净利润、营收)
    ↓                                    ↓
normalize_valuation_data()              _build_np_lookup()
    ↓                                    ↓
    merge on (ts_code, period_date)
    ↓
_calc_pe_aggregate() / _calc_pb_aggregate() / _calc_ps_aggregate()
    ↓
df_val (每期估值序列)
    ↓
_compute_percentiles() → EtfValuationResult
```

## 关键实现细节

### 1. 单位转换

| 数据源 | 字段 | 原始单位 | 转换为 |
|--------|------|----------|--------|
| daily_basic | total_mv | 万元 | × 10000 → 元 |
| income | n_income | 元 | 不变 |
| balancesheet | total_hldr_eqy_exc_min_int | 元 | 不变 |
| income | total_revenue | 元 | 不变 |
| hk_fina_indicator | total_market_cap | 万元 | × 10000 → 元 |

### 2. 年报过滤（CRITICAL）

净利润、净资产、营收查找表只取**年报**数据（`end_date` 以 `1231` 结尾）：

```python
annual = df[df['end_date'].str.endswith('1231', na=False)]
```

**原因**：PE 的 E（Earnings）必须是全年 12 个月的利润。如果用 Q1/Q2/Q3 的累计数据，分母会被严重低估，导致 PE 虚高。

### 3. Per-Stock 去重（曾出过 BUG）

```python
# CORRECT: 逐股票去重
for code in annual['ts_code'].unique():
    code_rows = annual[annual['ts_code'] == code].sort_values('end_date', ascending=False)
    code_rows = code_rows.drop_duplicates(subset=['end_date'], keep='first')
    latest = code_rows.iloc[0]

# WRONG (曾经): 在合并后的 DataFrame 上去重
# annual.drop_duplicates(subset=['end_date'])
# → 所有股票共享相同的 end_date（如 20251231），只保留一行，37/41 的股票被丢弃！
```

### 4. 覆盖率阈值

默认 `min_coverage = 50%`：参与计算的成分股权重合计必须 ≥ 50%，否则该期估值设为 None。

### 5. 港股处理

港股（`ts_code` 以 `.HK` 结尾）无 income/balancesheet 数据，改用 `hk_fina_indicator`：
- PE → 反推净利润：`NP = MV_yuan / PE`
- PB → 反推净资产：`BV = MV_yuan / PB`
- PS → 反推营收：`Revenue = operate_income * 10000`

### 6. 历史百分位窗口

| 窗口 | 含义 |
|------|------|
| 1Y | 最近 1 年 |
| 3Y | 最近 3 年 |
| 5Y | 最近 5 年 |
| ALL | 全部历史 |

百分位含义：当前值在历史上低于多少比例的值。如 PE 在 ALL 窗口分位 15%，表示历史上 15% 的时间 PE 更低，85% 的时间 PE 更高，即当前处于低估区间。

### 7. 估值区间分类

| 百分位 | 区间标签 |
|--------|----------|
| < 20% | 低估 |
| 20%-40% | 偏低 |
| 40%-60% | 合理 |
| 60%-80% | 偏高 |
| > 80% | 高估 |

## 输入输出契约

### 输入

| 参数 | 类型 | 说明 |
|------|------|------|
| weights_df | pd.DataFrame | 必须有 `trade_date`, `ts_code`, `w`, `w_pct`, `is_hk` 列 |
| daily_basic_df | pd.DataFrame | A 股日度指标，必须有 `ts_code`, `trade_date`, `total_mv`, `pe_ttm`, `pb` |
| income_df | pd.DataFrame | A 股利润表，必须有 `ts_code`, `end_date`, `n_income`, `total_revenue` |
| balancesheet_df | pd.DataFrame | A 股资产负债表，必须有 `ts_code`, `end_date`, `total_hldr_eqy_exc_min_int` |
| hk_fina_df | pd.DataFrame (可选) | 港股财务指标，必须有 `ts_code`, `end_date`, `pe_ttm`, `pb_ttm`, `total_market_cap` |

### 输出

`EtfValuationResult`:
- `current_pe`, `current_pb`, `current_ps` — 当前估值
- `percentiles` — 各指标 × 各窗口的分位信息
- `n_a_stocks`, `n_hk_stocks` — 成分股数量
- `errors` — 计算过程中的问题列表

## 缓存策略

### 两级缓存架构

| 缓存层 | 实现类 | 存储位置 | TTL |
|--------|--------|----------|-----|
| 成分股级 | `EtfValuationCache` | `data/etf_valuation_cache/{api_name}/{ts_code}.json` | 日期范围覆盖检测 |
| 指数级 | `IndexValuationCache` | `data/etf_valuation_cache/index_result/{index_code}.json` | 当日有效 |

### 成分股缓存（EtfValuationCache）

按股票代码独立缓存三种 API 数据：`daily_basic`（按 `trade_date` 去重）、`income`（按 `end_date` 去重）、`balancesheet`（按 `end_date` 去重）。

**增量更新**：每次运行时检查缓存覆盖的日期范围，仅请求缺失的日期段，拉取后合并去重。首次运行建立完整缓存后，后续运行几乎零 API 调用。

**跨指数共享**：成分股缓存按股票代码存储，不同 ETF 若包含相同成分股（如 600519 同时在多个指数中），数据只拉取一次。

### 指数级缓存（IndexValuationCache）

缓存 `EtfValuationService.calculate()` 的最终结果。同一指数被多个 ETF 跟踪时（如多个沪深300 ETF），只计算一次，当日复用。

### 预算与降级

默认预算 90s（可通过 `ETF_VALUATION_TIMEOUT_SECONDS` 环境变量调整）。预算检查点：

1. daily_basic 完成后 → 超预算则跳过 income + balancesheet
2. income 完成后 → 超预算则跳过 balancesheet

降级优先级：完整计算 > daily_basic 估值 > 返回 None。

### 全量重建（--rebuild-cache）

`python main.py --rebuild-cache`：跳过所有缓存检查，放开超时限制（3600s），从 Tushare API 全量重取所有历史数据并覆盖写入缓存。适用于：
- 首次部署初始化
- 缓存数据损坏修复
- 季度财报发布后强制刷新

## Changelog

- 2026-05-07 — income/balancesheet 改用 income_vip/balancesheet_vip 全市场批量接口，API 调用量降低 ~93%
- 2026-05-07 — income/balancesheet 增量缓存 + 预算检查点增强 + --rebuild-cache 参数
- 2026-05-04 — 修复 per-stock 去重 bug，PE 计算从 139→181（37 只股票被错误丢弃）
- 2026-04-30 — 从 ETF_Analysis/unified_valuation/ 移植，首次集成
