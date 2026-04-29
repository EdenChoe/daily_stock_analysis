# QWEN.md

本文件为 Qwen Code 在此仓库中工作提供指令上下文。仓库 AI 协作规则以 `AGENTS.md` 为唯一真源，本文件在其基础上补充 Qwen 特化信息。

---

## 1. 项目概览

**项目名称：** 股票智能分析系统 (Daily Stock Analysis / DSA)

**定位：** 基于 AI 大模型的 A 股 / 港股 / 美股自选股智能分析系统，每日自动分析并推送「决策仪表盘」到多渠道。

**技术栈：**
- 语言：Python 3.10+
- 前端：React (TypeScript)，位于 `apps/dsa-web/`
- 桌面端：Electron，位于 `apps/dsa-desktop/`
- AI 模型：AIHubMix / Gemini / OpenAI 兼容 / DeepSeek / 通义千问 / Claude / Ollama 等
- 行情数据：TickFlow / AkShare / Tushare / Pytdx / Baostock / YFinance / Longbridge
- 通知渠道：企业微信 / 飞书 / Telegram / Discord / Slack / 邮件 / 钉钉 Stream / 飞书 Stream
- Web 服务：FastAPI + Uvicorn
- 打包/部署：Docker / GitHub Actions / pip

**仓库地址：** https://github.com/ZhuLinsen/daily_stock_analysis

---

## 2. 目录结构

```
.
├── main.py                  # 分析任务主入口（CLI）
├── server.py                # FastAPI 服务入口
├── analyzer_service.py      # 分析服务封装
├── webui.py                 # WebUI 启动入口
├── pyproject.toml           # 项目元数据与 black/isort/bandit 配置
├── setup.cfg                # flake8 / pytest / isort 配置
├── requirements.txt         # 运行时依赖
├── requirements-ci.txt      # CI 额外依赖
├── .env.example             # 环境变量模板
├── test.sh                  # 测试快捷脚本
├── test_env.py              # 环境验证脚本
├── litellm_config.example.yaml  # LiteLLM 配置模板
│
├── src/                     # 核心后端逻辑
│   ├── core/                # 主流程编排（pipeline, market_review, trading_calendar, backtest_engine, config_registry）
│   ├── agent/               # 多 Agent 策略问股系统（orchestrator, runner, executor, agents/）
│   ├── services/            # 业务服务层（backtest_service 等）
│   ├── repositories/        # 数据访问层
│   ├── schemas/             # Schema / 数据结构
│   ├── data/                # 数据处理
│   ├── notification_sender/ # 通知发送器
│   ├── utils/               # 工具函数
│   ├── config.py            # 配置管理
│   ├── analyzer.py          # 分析器
│   ├── stock_analyzer.py    # 个股分析
│   ├── market_analyzer.py   # 大盘分析
│   ├── market_context.py    # 市场上下文
│   ├── notification.py      # 通知服务
│   ├── search_service.py    # 搜索服务
│   ├── storage.py           # 存储层
│   ├── scheduler.py         # 定时调度
│   ├── formatters.py        # 格式化工具
│   ├── auth.py              # 认证
│   ├── enums.py             # 枚举定义
│   ├── feishu_doc.py        # 飞书云文档
│   ├── md2img.py            # Markdown 转图片
│   ├── report_language.py   # 报告语言
│   └── webui_frontend.py    # WebUI 前端资源
│
├── data_provider/           # 多数据源适配与 fallback
│   ├── base.py              # 基类与标准化
│   ├── tickflow_fetcher.py
│   ├── akshare_fetcher.py
│   ├── tushare_fetcher.py
│   ├── pytdx_fetcher.py
│   ├── baostock_fetcher.py
│   ├── yfinance_fetcher.py
│   ├── longbridge_fetcher.py
│   ├── efinance_fetcher.py
│   ├── fundamental_adapter.py
│   └── realtime_types.py
│
├── api/                     # FastAPI API
│   ├── app.py               # 应用工厂
│   ├── deps.py              # 依赖注入
│   ├── middlewares/         # 中间件
│   └── v1/                  # API v1 路由
│       └── endpoints/       # 端点实现
│
├── bot/                     # 机器人接入
│   ├── platforms/           # 各平台实现
│   └── commands/            # 命令处理
│
├── strategies/              # 策略文件
├── templates/               # 模板文件
│
├── apps/                    # 前端应用
│   ├── dsa-web/             # React Web 前端
│   └── dsa-desktop/         # Electron 桌面端
│
├── scripts/                 # 本地脚本
│   ├── ci_gate.sh           # CI 门禁脚本
│   ├── check_ai_assets.py   # AI 治理资产检查
│   └── ...
│
├── docker/                  # Docker 相关
├── docs/                    # 文档
├── tests/                   # pytest 测试
├── sources/                 # 静态资源（图片等）
└── patch/                   # 补丁文件
```

---

## 3. 常用命令

### 运行分析

```bash
python main.py                          # 正常运行
python main.py --debug                  # 调试模式
python main.py --dry-run                # 仅获取数据不分析
python main.py --stocks 600519,hk00700,AAPL  # 指定股票
python main.py --market-review          # 仅大盘复盘
python main.py --schedule               # 定时任务模式
python main.py --serve                  # API 服务 + 分析
python main.py --serve-only             # 仅 API 服务
python main.py --webui                  # 启动 Web 管理界面
python main.py --webui-only             # 仅 Web 服务
python main.py --force-run              # 跳过交易日检查
python main.py --backtest               # 运行回测
```

### 启动 API 服务

```bash
uvicorn server:app --reload --host 0.0.0.0 --port 8000
```

### 后端验证

```bash
pip install -r requirements.txt
pip install flake8 pytest
./scripts/ci_gate.sh                    # CI 门禁（推荐）
python -m pytest -m "not network"       # 离线测试
python -m py_compile <changed_files>    # 最低语法检查
```

### 前端验证

```bash
cd apps/dsa-web
npm ci
npm run lint
npm run build
```

### 桌面端验证

```bash
cd apps/dsa-desktop
npm install
npm run build
```

### AI 治理资产检查

```bash
python scripts/check_ai_assets.py
```

---

## 4. 开发约定

所有 AI 协作规则以 `AGENTS.md` 为唯一真源。以下为关键要点速览，完整规则请查阅 `AGENTS.md`：

### 硬规则
- 遵循目录边界：后端 → `src/`、`data_provider/`、`api/`、`bot/`；前端 → `apps/dsa-web/`；桌面端 → `apps/dsa-desktop/`
- 未确认不执行 `git commit` / `git tag` / `git push`
- **本仓库为本地 fork，禁止向任何远程仓库推送 (`git push`)，无需提醒用户配置 remote**
- commit message 使用英文，不加 `Co-Authored-By`
- 不写死密钥、账号、路径、模型名、端口或环境差异逻辑
- 优先复用现有模块，不新增平行实现
- 稳定性优先于"顺手优化"

### 配置变更
- 新增配置项必须同步更新 `.env.example` 和相关文档
- 配置优先做到"不配置也可运行，配置后增强能力"

### 文档变更
- 涉及用户可见能力、CLI/API 行为、部署方式变化时，必须同步更新相关文档与 `docs/CHANGELOG.md`
- `docs/CHANGELOG.md` 的 `[Unreleased]` 段使用扁平格式：`- [类型] 描述`
- `README.md` 只用于项目定位与核心能力总览，细节优先放 `docs/*.md`
- 变更中英双语文档之一时，需评估另一份是否需要同步

### 代码风格
- Python：Black (line-length=120)，isort (profile=black)，flake8 (max-line-length=120)
- 注释、docstring、日志文案以清晰准确为准，不强制英文，与文件语境保持一致

---

## 5. 测试

### 测试框架
- pytest，配置见 `setup.cfg` 的 `[tool:pytest]` 段
- 测试标记：`unit`（快速离线）、`integration`（服务级无网络）、`network`（需外部网络）

### 测试命令

```bash
# 运行所有离线测试
python -m pytest -m "not network"

# 仅运行单元测试
python -m pytest -m unit

# 运行网络测试（CI 中作为观测项）
python -m pytest -m network

# 快捷脚本
./test.sh quick
```

---

## 6. 验证矩阵

按改动面执行对应的验证，详见 `AGENTS.md` 第 6 节：

| 改动面 | 验证命令 |
|--------|----------|
| Python 后端 | `./scripts/ci_gate.sh`，最低 `python -m py_compile <files>` |
| Web 前端 | `cd apps/dsa-web && npm ci && npm run lint && npm run build` |
| 桌面端 | 先构建 Web，再构建桌面端 |
| AI 治理资产 | `python scripts/check_ai_assets.py` |
| 工作流/Docker | 运行最接近改动面的本地验证 |

---

## 7. 关键架构说明

### 主流程
```
数据抓取 → 技术分析/新闻检索 → LLM 分析 → 报告生成 → 通知推送
```

### 数据源优先级
多数据源适配在 `data_provider/` 中实现，有 fallback 机制。单一数据源失败不应拖垮整个分析流程。

### Agent 系统
- 多 Agent 编排：`src/agent/orchestrator.py`
- 单 Agent 执行：`src/agent/runner.py`
- 支持均线金叉、缠论、波浪理论等 11 种内置策略
- 会话历史默认 limit=20 条

### 配置系统
- `src/config.py`：Config 单例，读取环境变量
- `src/core/config_registry.py`：配置注册表，驱动 Web 设置页
- 配置项需同时存在于 Config 类和 config_registry 中

### 通知系统
- `src/notification.py`：NotificationService
- `src/notification_sender/`：各渠道发送器
- 单渠道失败不应影响主流程

---

## 8. 高风险区域

修改以下区域时需额外谨慎：

- **配置语义**：`.env` 默认值、CLI 参数、环境变量优先级
- **API / Schema**：字段增删、认证、CORS
- **数据源 fallback**：优先级、超时、降级路径
- **报告结构**：Prompt、提取器、通知模板
- **调度**：定时任务触发条件、交易日检查、时区
- **发布流程**：自动 tag、Docker 发布、桌面端打包

---

## 9. 相关资源

- 完整配置指南：`docs/full-guide.md`
- LLM 配置指南：`docs/LLM_CONFIG_GUIDE.md`
- 常见问题：`docs/FAQ.md`
- 更新日志：`docs/CHANGELOG.md`
- 贡献指南：`docs/CONTRIBUTING.md`
- 桌面端打包：`docs/desktop-package.md`
- 项目问题梳理：`review.md`
