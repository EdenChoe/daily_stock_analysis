# 通知分发系统 — 设计文档

## 概述

通知分发系统将分析报告通过多个渠道（Telegram、飞书、企业微信、Discord、Slack、邮件、Pushover、PushPlus、Server-chan 3、AstrBot、自定义 Webhook）推送给用户。采用多继承 Mixer 模式，所有 Sender 类汇聚到 `NotificationService` 统一调度。

核心代码：
- `src/notification.py` — `NotificationService` 编排器（多继承所有 Sender）
- `src/notification_sender/` — 各渠道 Sender 实现（11 个）
- `src/formatters/` — 内容格式化工具（分块、Markdown 转换等）
- `src/md2img/` — Markdown 转图片渲染

## 架构

```
Pipeline 完成分析
        ↓
NotificationService.send(report, source_message=None)
        ↓  1. send_to_context() → 会话式渠道（钉钉 Stream、飞书 Stream）
        ↓  2. 确定 markdown_to_image_channels → 图片渲染
        ↓  3. 遍历 _available_channels → 各渠道发送
        ├─ TelegramSender.send_to_telegram()
        ├─ FeishuSender.send_to_feishu()
        ├─ WechatSender.send_to_wechat()
        ├─ DiscordSender.send_to_discord()
        ├─ SlackSender.send_to_slack()
        ├─ EmailSender.send_to_email()
        ├─ PushoverSender.send_to_pushover()
        ├─ PushplusSender.send_to_pushplus()
        ├─ Serverchan3Sender.send_to_serverchan3()
        ├─ AstrbotSender.send_to_astrbot()
        └─ CustomWebhookSender.send_to_custom()
```

## 通知渠道详情

| Sender | 配置键前缀 | 分块策略 | 特殊能力 |
|--------|-----------|---------|---------|
| TelegramSender | `telegram_` | 按 `\n---\n` 分段，4096 字符限制 | 图片发送（sendPhoto）、指数退避重试、429 限流处理 |
| FeishuSender | `feishu_` | 字节分块含页码标记 | HMAC 签名、webhook 关键词校验、交互卡片(lark_md) |
| WechatSender | `wechat_` | 字节分块（2000/4000 字节） | Markdown/文本双模式、图片发送（base64+md5） |
| DiscordSender | `discord_` | 词语分块 | Webhook 优先于 Bot API |
| SlackSender | `slack_` | 字节分块（39KB 限制） | Block Kit 富文本、新文件上传 API |
| EmailSender | `email_` | 不分块（单封邮件） | SMTP 自动检测、按股票路由收件人、内联图片 |
| PushoverSender | `pushover_` | 按段落分块，1024 字符 | 纯文本转换 |
| PushplusSender | `pushplus_` | 字节分块（1500 字节保留） | 主题推送 |
| Serverchan3Sender | `serverchan3_` | 不分块 | SCTP 密钥自动检测 |
| AstrbotSender | `astrbot_` | 不分块 | HMAC 签名认证、HTML 转换 |
| CustomWebhookSender | `custom_webhook_` | 字节分块 | 自动识别钉钉/Discord/Slack/Bark URL |

## 关键设计细节

### 多继承 Mixer 模式

```python
class NotificationService(
    AstrbotSender, CustomWebhookSender, DiscordSender, EmailSender,
    FeishuSender, PushoverSender, PushplusSender, Serverchan3Sender,
    SlackSender, TelegramSender, WechatSender
):
```

每个 Sender 的 `__init__` 被 `NotificationService.__init__()` 显式调用，传入 `config`。`NotificationService` 继承所有 `send_to_X()` 方法。

### 渠道检测

初始化时 `_detect_all_channels()` 遍历每个 Sender 的 `_is_X_configured()` 方法/属性，构建 `NotificationChannel` 枚举列表标识可用渠道。

### 会话式渠道（Context Channels）

除了静态配置的渠道，系统还从触发分析的 `BotMessage` 中提取会话信息：
- 钉钉 Stream webhook（`_extract_dingtalk_session_webhook()`）
- 飞书 chat ID（`_extract_feishu_reply_info()`）

这些允许直接在触发分析的聊天会话中回复。

### 图片模式

`markdown_to_image_channels` 配置决定哪些渠道接收渲染的 PNG 图片（而非 Markdown 文本）。图片转换失败时自动降级为 Markdown 文本发送。

### 内容分块

各渠道有不同的字符/字节限制。`src/formatters/` 提供：
- `chunk_content_by_max_bytes()` — 按字节分块
- `chunk_content_by_max_words()` — 按词语分块
- `chunk_content_by_max_chars()` — 按字符分块
- `slice_at_max_bytes()` — 硬截断

## 已知陷阱

- **单一渠道失败不阻塞主流程**：每个渠道的发送异常被 `try/except` 捕获并记录日志，不影响其他渠道。但如果需要 fail-fast 行为，必须显式配置
- **邮件路由（stock_email_groups）**：可为不同股票配置不同的收件人组。`get_receivers_for_stocks()` 按股票匹配，`get_all_email_receivers()` 发送给所有人。配置变更需重启服务生效
- **飞书 webhook 关键词校验**：飞书机器人 webhook 可能配置了关键词过滤，发送内容必须包含配置的关键词（`feishu_webhook_keyword`），否则飞书会拒绝消息
- **企业微信消息大小限制（2MB）**：`wechat_max_bytes` 默认设置需考虑图片 base64 编码后的大小膨胀（约 1.37 倍）
- **Telegram 429 限流**：指数退避重试最多 3 次，如果持续 429 则跳过该渠道
- **CustomWebhookSender 自动识别**：根据 URL 模式自动判断钉钉/Discord/Slack/Bark 的 payload 格式，新增平台需更新 URL 匹配逻辑

## Changelog

- 2026-05-10 — 初始版本：覆盖架构、渠道详情、Mixer 模式、会话渠道、已知陷阱