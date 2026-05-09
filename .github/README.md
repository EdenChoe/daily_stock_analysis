# .github/ — GitHub 配置

CI/CD 工作流、Issue/PR 模板、AI 指令等。

## 子目录

| 目录/文件 | 职责 |
|-----------|------|
| `workflows/` | GitHub Actions CI/CD 工作流（ci.yml, network-smoke.yml, pr-review.yml 等） |
| `instructions/` | GitHub Copilot / Coding Agent 的分层指令 |
| `ISSUE_TEMPLATE/` | Issue 模板 |
| `scripts/` | GitHub Actions 中使用的辅助脚本 |
| `copilot-instructions.md` | GitHub Copilot 指令 |
| `PULL_REQUEST_TEMPLATE.md` | PR 模板 |

## 关键工作流

| 工作流 | 说明 | 阻断 |
|--------|------|------|
| `ci.yml` | 主 CI：ai-governance + backend-gate + docker-build + web-gate | 是 |
| `network-smoke.yml` | 网络相关冒烟测试 | 否 |
| `pr-review.yml` | PR 自动审查 | 否 |

## Changelog

- 2026-04-30 — 初始版本
