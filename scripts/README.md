# scripts/ — 运维与数据维护脚本

构建、CI、数据生成、AI 资产校验等工具脚本。

## 关键文件

| 文件 | 职责 |
|------|------|
| `ci_gate.sh` | CI 门控：Python 语法检查、flake8、确定性测试、离线测试套件 |
| `check_ai_assets.py` | 校验 AI 协作治理资产（CLAUDE.md 符号链接、copilot 指令、skill 文件、gitignore 规则） |
| `check_static_assets.py` | 校验 `index.html` 引用的 JS/CSS 文件存在于磁盘，防止白屏 bug |
| `fetch_tushare_stock_list.py` | 从 Tushare Pro API 拉取 A 股/港股/美股列表，保存为 CSV |
| `generate_index_from_csv.py` | 从 CSV 数据生成 `stocks.index.json`（支持 Tushare/AkShare 数据源，含拼音别名） |
| `generate_stock_index.py` | MVP 版索引生成器，仅从 `STOCK_NAME_MAP` 生成索引 |
| `profile_analysis.py` | 单股分析性能剖析：monkey-patch pipeline 阶段计时，输出 JSON 到 `reports/profile/` |
| `build-backend.ps1` | 构建 React UI + PyInstaller 打包后端可执行文件（Windows） |
| `build-backend-macos.sh` | macOS 版后端构建 |
| `build-desktop.ps1` | 构建 Electron 桌面端（Windows） |
| `build-desktop-macos.sh` | macOS 版桌面端构建 |
| `build-all.ps1` | 编排脚本：先 build-backend 再 build-desktop |
| `build-all-macos.sh` | macOS 版编排脚本 |
| `run-desktop.ps1` | 构建 React UI 后启动 Electron 开发模式 |

## 设计要点

- `ci_gate.sh` 分 4 阶段执行：syntax → flake8 → deterministic → offline-tests，可单独运行
- `generate_index_from_csv.py` 支持 `--source tushare` 和 `--source akshare` 双数据源
- `build-backend.ps1` 包含硬编码的 PyInstaller hidden-import 列表，API 结构变更时需手动更新
- `profile_analysis.py` 通过 monkey-patching 注入计时器，不修改生产代码

## 已知陷阱

- **两个索引生成器逻辑不一致**：`generate_stock_index.py` 和 `generate_index_from_csv.py` 的市场判断逻辑不同（数字前缀 vs Tushare 后缀），对 5 位代码中以 0/2 开头的股票可能给出不同结果
- **两个别名字典会漂移**：两脚本各自有硬编码的 `generate_aliases`，CSV 版本别名更多（含港股/美股），随时间会进一步分裂
- **`ci_gate.sh` 仅支持 bash**：Windows CI 需要其他机制，脚本无 `powershell` 等价物
- **`build-backend.ps1` 的 hidden-import 列表**：新增 API 端点或重命名模块后必须手动更新，否则 PyInstaller 打包后运行时 ImportError
- **`check_static_assets.py`** 的检查时机：应在 `npm run build` 之后、部署之前运行，CI 中已集成

## Changelog

- 2026-05-10 — 大幅扩展文件列表（13→14 个脚本），补充设计要点、已知陷阱
- 2026-04-30 — 初始版本