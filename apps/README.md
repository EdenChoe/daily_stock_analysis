# apps/ — 客户端应用

前端和桌面端应用代码。

## 子目录

| 目录 | 技术栈 | 说明 |
|------|--------|------|
| `dsa-web/` | Vite + React + TypeScript | Web 前端界面 |
| `dsa-desktop/` | Electron | 桌面端应用（Windows/Mac/Linux） |

## 设计要点

- 桌面端复用 Web 端的构建产物，通过 Electron 打包
- Web 端通过 REST API 与后端通信（`api/` 模块）

## Changelog

- 2026-04-30 — 初始版本
