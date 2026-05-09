# docs/ — 项目文档

项目使用指南、部署说明、FAQ、LLM 配置、架构设计等文档。

## 文件列表

| 文件/目录 | 说明 |
|-----------|------|
| `CHANGELOG.md` | 项目变更日志（所有版本记录） |
| `CONTRIBUTING.md` / `CONTRIBUTING_EN.md` | 贡献指南（中文/英文） |
| `DEPLOY.md` / `DEPLOY_EN.md` | 部署指南（中文/英文） |
| `FAQ.md` / `FAQ_EN.md` | 常见问题（中文/英文） |
| `README_EN.md` / `README_CHT.md` | 项目 README 英文/繁体中文版本 |
| `INDEX_EN.md` | 文档索引（英文） |
| `LLM_CONFIG_GUIDE.md` / `LLM_CONFIG_GUIDE_EN.md` | LLM 配置指南 |
| `TUSHARE_STOCK_LIST_GUIDE.md` | Tushare 股票列表获取指南 |
| `bot-command.md` / `bot-command_EN.md` | 机器人命令参考 |
| `architecture/` | 架构设计文档 |
| `bot/` | 机器人相关文档 |

## 设计要点

- **中英双语**：重要文档同时提供中文（`*.md`）和英文（`*_EN.md`）版本
- **变更同步**：代码改动涉及用户可见行为时，需同步更新对应文档
- **架构文档**：`architecture/` 下存放跨模块设计文档（如 Agent 系统、ETF 估值、策略回测），确保与代码实现一致
- **文档优先级**：`CHANGELOG.md` 是变更记录的真源；专题问题优先进入对应专题文档而非根 README

## Changelog

- 2026-05-08 — 新增 README，补充文档目录结构和设计要点
- 2026-05-08 — 新增 agent-system.md 和 strategy-backtest.md 架构文档
