# src/notification_sender/ — 多通道通知发送器

将分析报告推送到不同通知渠道，每个渠道独立实现，单一渠道失败不影响其他渠道。

## 支持的渠道

| 文件 | 渠道 |
|------|------|
| `telegram_sender.py` | Telegram Bot |
| `feishu_sender.py` | 飞书自定义机器人 |
| `dingtalk.py` (in bot/) | 钉钉机器人 |
| `discord_sender.py` | Discord Webhook |
| `email_sender.py` | 邮件（SMTP） |
| `wechat_sender.py` | 微信（企业微信机器人） |
| `slack_sender.py` | Slack Webhook |
| `pushover_sender.py` | Pushover 推送 |
| `pushplus_sender.py` | PushPlus 推送 |
| `serverchan3_sender.py` | Server酱 |
| `astrbot_sender.py` | AstrBot |
| `custom_webhook_sender.py` | 自定义 Webhook |

## 接口

每个 Sender 实现统一接口：
```python
class BaseSender:
    def send(self, message: NotificationMessage) -> bool:
        """发送通知，返回是否成功"""
```

## Changelog

- 2026-04-30 — 初始版本
