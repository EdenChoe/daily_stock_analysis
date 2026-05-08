# templates/ — 模板文件

存放报告、邮件、通知等内容的 Jinja2/Markdown 模板。

## 模板文件

| 文件 | 类型 | 用途 |
|------|------|------|
| `_macros.j2` | Jinja2 宏 | 通用模板宏定义（格式化工具函数、通用组件） |
| `report_brief.j2` | Jinja2 | 简报格式模板：用于飞书/钉钉等即时通讯平台的精简报告 |
| `report_markdown.j2` | Jinja2 | 完整 Markdown 报告：用于邮件、Web 页面、文件存档 |
| `report_wechat.j2` | Jinja2 | 微信格式模板：适配企业微信/公众号的排版约束 |

## 模板设计规范

- 使用 `.j2` 后缀标识 Jinja2 模板
- 以 `_` 开头的文件为内部模板（宏、局部片段），不直接渲染
- 每个模板通过 `report_renderer.py` 加载，由 `src/services/report_renderer.py` 统一处理
- 模板中不写业务逻辑，只做展示格式化；复杂判断应在渲染前由 Python 代码完成

## 使用方式

```python
from src.services.report_renderer import render_report
render_report(template_name="report_markdown", data=analysis_result)
```

## Changelog

- 2026-05-07 — 新增 report_brief.j2，支持精简报告格式
- 2026-04-30 — 初始版本
