<img src="brand/banner.svg" alt="AstraHumanity" width="720">

# AstraHumanity

**人格，由对话而生 · Personas that grow through dialogue**

AstraHumanity 是一个以「对话生长」为核心的人格化 AI 助手与消息平台框架：人格不再是一段静态提示词，而是一段持续演进的对话记录（A）+ 客观要求要点（O），由后处理审查器按要点清洗回复。本项目基于 [AstrBot](https://github.com/AstrBotDevs/AstrBot)（AGPL-3.0-or-later）二次开发，上游归属与协议见 [NOTICE-NewHuman.md](NOTICE-NewHuman.md)。

- 项目架构：[ARCHITECTURE.md](ARCHITECTURE.md)
- 工程与开发指南：[ENGINEERING.md](ENGINEERING.md)
- 动态人格层说明与配置：[NEWHUMAN.md](NEWHUMAN.md)
- 品牌资源与规范：[brand/BRAND.md](brand/BRAND.md)
- 端口与部署备注：[docs/PORTS.md](docs/PORTS.md)
- 仓库：<https://github.com/yingo-server/AstraHumanity>

## 快速开始（Docker）

```bash
docker run -d --name astra-humanity --restart unless-stopped \
  -p 3005:3005 \
  -e DASHBOARD_PORT=3005 \
  -e ASTRBOT_ROOT=/AstraHumanity \
  -e ASTRBOT_PERSIST_PLUGIN_DEPS=1 \
  -v /path/AstraHumanity/data:/AstraHumanity/data \
  ghcr.io/yingo-server/astra-humanity:latest
```

首次启动后访问 `http://<host>:3005`，使用日志中的管理员账号登录（忘记密码：`docker exec -it astra-humanity astrbot password`）。

## 主要特性

- **动态人格**：对话式人格创建、客观要点（O）记录、第三方审查清洗回复、默认人格与会话级人格覆盖。
- **原生设置融合**：场景模型（人格对话 / 要求摘要 / 人格审查）、提示词覆盖、模型使用场景提示与删除告警。
- **多模型提供商**：对话 / Embedding / Rerank / TTS / STT / Decision 提供商模板，支持自定义 OpenAI 兼容端点。
- **插件生态**：兼容上游 AstrBot 插件（`astrbot.api` 保持兼容），支持本地与市场安装、配置与页面扩展。
- **消息平台**：QQ 官方机器人（WebSocket / Webhook）、OneBot v11、Telegram、Lark、Discord、微信等。
- **Android 管理器**：CI 构建 Tauri 内置 Web 资源 APK 与无 WebView 轻量 APK。

## 从源码运行

```bash
uv sync
uv run main.py
```

前端位于 `dashboard/`，使用 pnpm 构建：`cd dashboard && pnpm install && pnpm run build`。

## 许可

AGPL-3.0-or-later。AstraHumanity 是 AstrBot 的衍生作品，上游版权与许可声明见 [NOTICE-NewHuman.md](NOTICE-NewHuman.md)、[LICENSE-NewHuman.md](LICENSE-NewHuman.md) 与 [LICENSE](LICENSE)。
