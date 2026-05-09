# apps/dsa-web/ — Web 前端

基于 Vite + React + TypeScript 的前端应用，构建产物输出到根目录 `static/`。

## 文件列表

| 文件/目录 | 说明 |
|-----------|------|
| `src/` | React 组件和页面源码 |
| `public/` | 静态公共资源（不被 Vite 处理） |
| `index.html` | HTML 入口页面 |
| `vite.config.ts` | Vite 构建配置 |
| `tsconfig*.json` | TypeScript 配置（app + node） |
| `tailwind.config.js` | Tailwind CSS 配置 |
| `postcss.config.js` | PostCSS 配置 |
| `eslint.config.js` | ESLint 配置 |
| `playwright.config.ts` | Playwright E2E 测试配置 |
| `e2e/` | Playwright E2E 测试用例 |
| `tests/` | 单元测试 |
| `package.json` | 依赖和脚本定义 |

## 设计要点

- **构建产物输出到 `static/`**：`npm run build` 产物输出到项目根目录 `static/`，而非默认的 `dist/`，由后端 FastAPI 通过 `StaticFiles` 挂载
- **桌面端复用产物**：`apps/dsa-desktop/` Electron 应用直接加载 `static/` 中的构建产物，无需二次构建
- **Tailwind CSS**：样式通过 Tailwind 工具链生成，生产构建会 tree-shake 未使用的类
- **TypeScript 双配置**：`tsconfig.app.json`（应用代码）和 `tsconfig.node.json`（构建工具/Vite 配置）分离

## 开发命令

```bash
cd apps/dsa-web
npm ci              # 安装依赖
npm run dev         # 开发服务器（HMR）
npm run lint        # ESLint 检查
npm run build       # 构建到 static/
npm run test        # 单元测试
npx playwright test # E2E 测试
```

## Changelog

- 2026-05-08 — 新增 README，补充目录结构、构建流程和开发命令说明
- 2026-04-30 — 初始版本，Vite + React + TypeScript 前端
