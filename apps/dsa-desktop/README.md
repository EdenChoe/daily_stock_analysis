# apps/dsa-desktop/ — Electron 桌面端

基于 Electron 的桌面应用，支持 Windows/macOS/Linux 平台。加载 `static/` 中的 Web 构建产物，内嵌 Python 后端服务。

## 文件列表

| 文件/目录 | 说明 |
|-----------|------|
| `main.js` | Electron 主进程：窗口管理、菜单、更新检查、内嵌 Python 后端启动 |
| `preload.js` | 预加载脚本：安全桥接主进程与渲染进程 |
| `renderer/` | 渲染进程辅助代码（如需） |
| `tests/` | 桌面端测试 |
| `installer.nsh` | NSIS 安装包脚本（Windows） |
| `package.json` | 依赖和 electron-builder 配置 |

## 设计要点

- **内嵌 Python 后端**：启动时通过 PyInstaller 或 Python 解释器运行后端服务，前端通过 `localhost` API 通信
- **复用 `static/` 构建产物**：不独立构建前端，直接加载 `static/index.html` 及 `assets/`
- **更新检查**：启动后向 GitHub Release 检查新版本，可在设置页手动检查
- **平台差异处理**：Windows 使用 NSIS 打包，macOS 使用 dmg，Linux 使用 AppImage
- **日志转抄**：子进程的 stdout/stderr 转抄到桌面窗口，Windows 上优先使用 UTF-8 编码

## 构建命令

```bash
# 先构建 Web 产物
cd apps/dsa-web && npm run build

# 构建桌面端
cd apps/dsa-desktop
npm install
npm run build       # electron-builder 打包
```

## Changelog

- 2026-05-08 — 新增 README，补充目录结构和构建说明
- 2026-04-30 — 初始版本，Electron 桌面端
