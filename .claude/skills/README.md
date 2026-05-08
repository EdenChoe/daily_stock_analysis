# .claude/skills/ — Claude 协作 Skills

本目录存放仓库级协作 skills，属于版本库资产。

## Skill 列表

| 文件/目录 | 说明 |
|-----------|------|
| `analyze-issue/SKILL.md` | Issue 分析 skill |
| `analyze-pr/SKILL.md` | PR 分析 skill |
| `fix-issue/SKILL.md` | Issue 修复 skill |

## 设计要点

- **规则真源**：仓库根目录 `AGENTS.md` 是协作规则的唯一真源
- **兼容入口**：根目录 `CLAUDE.md` 应为指向 `AGENTS.md` 的软链接
- 本目录中的 skill 需要与 `AGENTS.md` 保持一致
- `.claude/reviews/` 属于本地分析产物，不作为规则真源
- 如果未来需要兼容其他 agent 目录（如 `.agents/skills/` 或 `.github/skills/`），应先明确单一真源，再通过脚本或镜像同步，而不是手工长期维护多份同义内容

## Changelog

- 2026-05-08 — 补充完整四部分结构：新增文件列表、设计要点、Changelog
- 2026-04-30 — 初始版本
