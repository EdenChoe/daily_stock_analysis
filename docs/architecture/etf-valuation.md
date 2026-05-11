# ETF 估值计算 — 设计文档

## 概述

对 ETF 对应的底层指数进行整体估值，计算 PE-TTM（滚动市盈率）、PB（市净率）、PS（市销率）三个指标及其在多历史窗口中的百分位。

PE 采用 **TTM（Trailing 12 Months）** 方法：从中国会计准则累计利润表中反推单季度净利润（去累计），再对最近 4 个单季度求和。PB/PS 继续使用年度（1231）报告数据。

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
daily_basic (市值、PE/PB/PS TTM 值)    income (利润表：净利润、营收，按季度索引)
    ↓                                    ↓
normalize_valuation_data()              _build_ttm_np_lookup() [PE: TTM 去累计]
    ↓                                    _build_bv_lookup()      [PB: 年度 1231]
    ↓                                    _build_rev_lookup()     [PS: 年度 1231]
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
| hk_fina_indicator | total_market_cap | 元 | ÷ 10000 → 万元（与 A 股统一） |
| hk_fina_indicator | operate_income | 元 | 不变（直接用于营收 lookup） |

### 2. 财报期间匹配

**PE 使用 TTM（Trailing 12 Months）季度去累计法**：

中国会计准则利润表为累计值（Q1=1-3月, Q2=1-6月, Q3=1-9月, Q4=1-12月）。TTM 计算步骤：

1. 同一财年内去累计：`单季度 NP = 累计(当期) − 累计(前期)`（Q1 已是单季度，不减去上年 Q4）
2. TTM = 最近 4 个单季度净利润之和

```python
# 去累计（同财年内）
if cur[:4] == prev[:4]:
    sq[cur] = pivot[cur] - pivot[prev]
# TTM = 最近 4 列之和
ttm = sq[cols[-4:]].sum(axis=1)
```

**PB/PS 继续使用年度（1231）数据**：
净资产是时点值（资产负债表），营收波动较小，年度数据即可满足精度要求。

```python
annual = df[df['end_date'].str.endswith('1231', na=False)]
```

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
| 3Y | 最近 3 年 |
| 5Y | 最近 5 年 |
| ALL | 全部历史 |

百分位含义：当前值在历史上低于多少比例的值。如 PE 在 ALL 窗口分位 15%，表示历史上 15% 的时间 PE 更低，85% 的时间 PE 更高，即当前处于低估区间。

### 7. 样本量不足守卫（N<5 Suppression）

部分指数（如中证军工 399967）因成分股季度利润表数据稀疏，TTM 去累计法仅能在年报节点（1231）产出有效 PE，导致全年仅有 ~6 个 PE 数据点。此时计算的百分位（如"5Y 分位 80%"）统计意义极弱，会误导 LLM 决策。

**守卫逻辑**（`_compute_percentiles` 末尾）：
- 检查 PE_TTM 5Y 窗口的样本数 `n`
- 若 `n < 5`：将 `current_pe/pb/ps/roe` 全部置为 `None`，清空 `percentiles`，追加 error 说明
- 下游（Markdown 渲染、Agent prompt 注入）检测到 `current_pe is None` 时跳过估值板块展示
- 每个指标/窗口的 n 值通过 `[估值n值]` DEBUG 日志输出，标注 `OK`（n>=5）或 `SPARSE`（n<5）

**历史调整**：原阈值 n<10 导致 11/24 ETF 估值全空（PB/PS 年度数据有 25+ 个点但被 PE 连坐清空）。2026-05-11 降为 n<5，大幅减少无效清空，同时保留对极端稀疏数据的保护。典型数据：159891（医疗）PE_TTM 3Y n=4（SPARSE）、5Y n=47（OK）、ALL n=186（OK）；3Y 分位在报告中显示为 `--`，5Y/ALL 正常展示。

### 8. 估值区间分类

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

### 全量计算（--full-recalculate）

`python main.py --full-recalculate`：数据获取使用增量缓存（仅拉取缺失的 daily_basic/income/balancesheet），但估值计算阶段对所有历史日期全量计算并持久化到记录缓存。超时放开至 3600s。适用于：
- 积累更多历史分位数据点（n=5 → ~1200）
- 每日运行后增量追加新交易日数据

**收入/资产负债缓存覆盖度采样**（`DataFetcherManager.get_etf_valuation()`）：

判断哪些报告期需要从 API 拉取时，不再只检查第一只 A 股成分股（`a_codes[0]`）的缓存——单只股票数据完整不代表整个指数的所有成分股数据都完整。改为均匀采样 5-6 只成分股，取所有采样股缓存日期的并集与全量报告期需求比对，任一报告期在任何采样股中缺失即触发拉取。

`--full-recalculate`（`config.full_recalculate`）现在也与 `--rebuild-cache`（`config.force_rebuild_cache`）一样强制重取 income/balancesheet，而非走采样路径。

### 全量重建（--rebuild-cache）

`python main.py --rebuild-cache`：跳过所有缓存检查，放开超时限制（3600s），从 Tushare API 全量重取所有历史数据并覆盖写入缓存。适用于：
- 首次部署初始化
- 缓存数据损坏修复
- 季度财报发布后强制刷新

### daily_basic 并发控制

`batch_get_stock_daily_basic()` 是 ETF 估值流程中最重的 API 调用——每只 ETF 按年分段请求全市场 daily_basic 数据（~19 次 API 调用），每次返回 5000+ 只 A 股的 PE/PB/PS 估值。当 pipeline 以 6 并发同时运行多只 ETF 时，6 个批量请求同时争抢 Tushare API 连接，服务端排队导致单次请求耗时从 ~5s 膨胀到 ~30s+，估值耗时呈指数增长。

**机制**：`TushareFetcher` 内部维护一个 `threading.BoundedSemaphore`，在 `batch_get_stock_daily_basic()` 入口获取、出口释放。

**配置** (`tushare_daily_basic_max_concurrency`)：
- 默认跟随 `MAX_WORKERS`（通常 6）——正常日无阻塞
- `--full-recalculate` / `--rebuild-cache` 时自动降为 2——最多 2 只 ETF 同时执行 daily_basic 批量获取

**效果**：159883（医疗器械ETF）估值从 70min 降至 ~15min，因为只有 1-2 个对手同时竞争 API 而非 5-6 个。

## Changelog

- 2026-05-11 — 稀疏数据守卫阈值从 n<10 降为 n<5；新增 `[估值n值]` DEBUG 日志输出（指标/窗口/n值/状态），方便排查估值全空问题
- 2026-05-10 — 新增 PE_TTM 5Y 样本量不足守卫（n<10 时清空全部估值指标，标记为无效数据）；修复 `result.errors` 覆盖 bug
- 2026-05-10 — income/balancesheet 缓存覆盖度采样修复：单只股票 → 多只采样取并集；`--full-recalculate` 时也强制重取
- 2026-05-09 — 新增 daily_basic 并发控制：BoundedSemaphore 限流 batch_get_stock_daily_basic()，全量重建时降为 2，解决多 ETF 并发争抢 Tushare API 导致估值耗时指数增长
- 2026-05-08 — 新增 IndexValuationRecordCache 持久化记录缓存，计算从权重日期驱动改为 daily_basic 驱动（n=5 → ~1200）；新增 --full-recalculate 参数
- 2026-05-07 — PE 改为 TTM 季度去累计法（中国会计准则累计利润 → 单季度 → TTM），PB/PS 保持年度法
- 2026-05-07 — PE/PB/PS 分位点修复 look-ahead bias：权重日期匹配对应财报期间，三项指标分位点不再趋同
- 2026-05-07 — 移除 1Y 分位窗口，仅保留 3Y/5Y/ALL
- 2026-05-07 — income 获取从年度改为季度（0331/0630/0930/1231），支撑 TTM PE 计算
- 2026-05-07 — income/balancesheet 改用 income_vip/balancesheet_vip 全市场批量接口，API 调用量降低 ~93%
- 2026-05-07 — income/balancesheet 增量缓存 + 预算检查点增强 + --rebuild-cache 参数
- 2026-05-04 — 修复 per-stock 去重 bug，PE 计算从 139→181（37 只股票被错误丢弃）
- 2026-04-30 — 从 ETF_Analysis/unified_valuation/ 移植，首次集成
