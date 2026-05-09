# bot/platforms/ — 即时通讯平台适配

每个平台一个适配器，将平台特定的消息格式转换为内部统一格式。

## 平台列表

| 文件 | 平台 | 协议 |
|------|------|------|
| `dingtalk.py` | 钉钉 | HTTP Webhook |
| `dingtalk_stream.py` | 钉钉 | Stream 模式 |
| `feishu_stream.py` | 飞书 | Stream 模式 |
| `discord.py` | Discord | WebSocket/HTTP |
| `base.py` | - | 平台适配器基类 |

## 设计模式

- 所有适配器继承 `BasePlatform`
- 统一的消息格式：`BotMessage`（定义在 `bot/models.py`）
- 平台适配器负责：接收消息 → 格式转换 → 调用 `dispatcher` → 发送回复

## Changelog

- 2026-04-30 — 初始版本
