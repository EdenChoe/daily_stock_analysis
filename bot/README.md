# bot/ — 多平台机器人接入

通过即时通讯平台接收用户指令、返回分析结果。

## 关键文件

| 文件 | 职责 |
|------|------|
| `dispatcher.py` | 消息分发：将用户消息路由到对应命令 |
| `handler.py` | 消息处理器 |
| `models.py` | 消息数据模型 |

## 目录结构

| 子目录 | 职责 |
|--------|------|
| `commands/` | 命令实现：analyze、ask、batch、market 等 |
| `platforms/` | 平台适配：钉钉、飞书、Discord |

## 命令列表

| 文件 | 命令 | 功能 |
|------|------|------|
| `analyze.py` | `/analyze` | 分析指定股票 |
| `ask.py` | `/ask` | 自由问答 |
| `batch.py` | `/batch` | 批量分析 |
| `market.py` | `/market` | 大盘分析 |
| `history.py` | `/history` | 历史记录查询 |
| `research.py` | `/research` | 深度研究 |
| `strategies.py` | `/strategies` | 策略查询 |
| `status.py` | `/status` | 系统状态 |
| `chat.py` | - | 对话交互 |
| `help.py` | `/help` | 帮助信息 |
| `base.py` | - | 命令基类 |

## 平台支持

| 文件 | 平台 |
|------|------|
| `dingtalk.py` + `dingtalk_stream.py` | 钉钉 |
| `feishu_stream.py` | 飞书 |
| `discord.py` | Discord |

## Changelog

- 2026-04-30 — 初始版本
