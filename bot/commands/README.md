# bot/commands/ — 机器人命令实现

每个命令一个文件，由 `bot/dispatcher.py` 根据用户消息路由。

## 命令列表

| 文件 | 命令 | 功能 |
|------|------|------|
| `analyze.py` | `/analyze <code>` | 分析指定股票 |
| `ask.py` | `/ask <question>` | 自由问答 |
| `batch.py` | `/batch <codes>` | 批量分析 |
| `market.py` | `/market` | 大盘分析 |
| `history.py` | `/history` | 历史记录查询 |
| `research.py` | `/research <topic>` | 深度研究 |
| `strategies.py` | `/strategies` | 策略查询 |
| `status.py` | `/status` | 系统状态 |
| `chat.py` | 自然语言 | 对话交互 |
| `help.py` | `/help` | 帮助信息 |
| `base.py` | - | 命令基类 |

## 设计模式

- 所有命令继承 `BaseCommand`
- 命令通过 `dispatcher.py` 注册和路由
- 命令可跨平台复用（钉钉、飞书、Discord 共用同一套命令）

## Changelog

- 2026-04-30 — 初始版本
