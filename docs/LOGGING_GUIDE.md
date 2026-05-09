# 日志级别指南

## 三层日志架构

系统输出三份独立的日志流：

| 日志流 | 文件 | 级别 | 用途 |
|--------|------|------|------|
| 控制台 | 终端 | 由 `DEBUG` 控制 | 实时查看 |
| 常规日志 | `logs/stock_analysis_YYYYMMDD.log` | **固定 INFO+** | 审计/回顾 |
| 调试日志 | `logs/stock_analysis_debug_YYYYMMDD.log` | 由 `LOG_LEVEL` 控制 | 排错/诊断 |

关键：常规日志文件 **始终只写 INFO+**，不受 `.env` 配置影响。

## 各级别输出内容

### DEBUG — 调试细节（最详细）

**输出到**：控制台（`DEBUG=true` 时）+ 调试日志文件

**典型内容**：
- 速率限制计数器（`Tushare 当前分钟调用次数: 1/500`）
- 预取跳过原因（`[预取] PREFETCH_REALTIME_QUOTES=false，跳过批量预取`）
- 内部状态转储（TickFlow 实例切换、资源释放）
- 第三方库详细交互（litellm 完整 messages、API 请求/响应细节）
- 情报搜索原始结果内容

**文件体积**：6 只 ETF 约 5MB+，主要来自 litellm 的完整 prompt 和 API 交互日志

### INFO — 运行进度（推荐使用）

**输出到**：所有三个日志流

**典型内容**：
- 股票分析开始/完成（`[517770] 分析完成: 观望, 评分 65`）
- 数据源初始化与切换（`已初始化 7 个数据源`）
- ETF 估值计算进度（`[ETF估值] daily_basic 批量获取: 108只`）
- Agent 各阶段完成（`[ORCH-STAGE-DONE] agent=technical ok=True duration=77.2s`）
- 策略回测摘要（`[STRATEGY-BACKTEST] 517770: 11 strategies, 256 signals`）
- 文件写入（`日报已保存到: reports/report_20260508.md`）

**文件体积**：6 只 ETF 约 100-200KB

### WARNING — 异常但可恢复

**输出到**：所有三个日志流

**典型内容**：
- 单个数据源失败但已切换（`[筹码分布] 517770 所有数据源均失败`）
- 降级通知（`实时行情数据源均不可用，已降级为历史收盘价`）
- API 限流/余额不足（`Anspire 搜索失败：可用余额不足`）
- Pipeline timeout 但结果已保存（`pipeline timed out after stage 'decision'`）
- ETF 估值覆盖率不足警告

### ERROR — 严重错误

**输出到**：所有三个日志流

**典型内容**：
- 数据源全部失败（`[数据源终止] 517770 获取失败`）
- 股票分析失败（`[517770] 分析失败: connection timeout`）
- 端口冲突（`[Errno 10048] 套接字地址已被使用`）
- Pipeline 超时且无结果

## .env 配置说明

```env
# 调试日志文件的级别（不影响常规日志文件）
LOG_LEVEL=DEBUG

# 控制台是否输出 DEBUG
DEBUG=true

# 最大并发数
MAX_WORKERS=1
```

### 推荐配置

| 场景 | LOG_LEVEL | DEBUG | 说明 |
|------|-----------|-------|------|
| **日常运行** | `INFO` | `false` | 日志最小，只保留进度和结果 |
| **排错诊断** | `DEBUG` | `true` | 完整日志，包含 API 交互和内部状态 |
| **折中方案** | `DEBUG` | `false` | 调试日志文件保留详细信息，但控制台只显示 INFO |

### 日常运行改为 INFO 的效果

`LOG_LEVEL=INFO` + `DEBUG=false` 后：
- 调试日志文件：仅写入 INFO+，**体积从 5MB 降到 ~200KB**
- 控制台：仅显示 INFO+，不会被刷屏
- 常规日志文件：**无变化**（始终是 INFO+）
