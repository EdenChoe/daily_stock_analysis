# docker/ — Docker 部署配置

Docker 镜像构建和容器运行相关配置，支持容器化部署。

## 文件列表

| 文件 | 说明 |
|------|------|
| `Dockerfile` | 镜像构建文件：多阶段构建，先安装依赖再拷贝代码，利用缓存加速构建 |
| `docker-compose.yml` | 容器编排配置：定义服务、网络、卷、环境变量 |

## 构建与运行

```bash
# 构建镜像
docker build -t daily-stock-analysis -f docker/Dockerfile .

# 运行容器
docker run --env-file .env -p 8000:8000 daily-stock-analysis

# 使用 docker-compose 运行
docker compose -f docker/docker-compose.yml up -d
```

## 设计要点

- **多阶段构建**：减少最终镜像体积，只保留运行时必需的文件
- **分层缓存**：`pip install` 层独立于代码层，依赖不变时跳过重装
- **环境变量驱动**：所有配置通过 `.env` 或环境变量注入，镜像内不写死配置
- **非 root 运行**：容器内使用非特权用户运行应用，提升安全性

## 环境变量

必需的环境变量（在 `.env` 或 docker-compose 中配置）：
- `TUSHARE_TOKEN` — Tushare API 令牌
- `DEEPSEEK_API_KEY` — DeepSeek LLM API 密钥
- 其他可选变量参考根目录 `.env.example`

## Changelog

- 2026-04-30 — 初始版本
