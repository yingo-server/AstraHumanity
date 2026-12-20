# 端口备注（端口清单）

更新日期：2026-12-20。端口冲突时，以服务器当前监听状态为准。

## AstraHumanity（本项目）

| 端口 | 位置 | 状态 | 说明 |
|---|---|---|---|
| **3005** | 服务器 `0.0.0.0:3005` → 容器 `3005` | **当前使用** | AstraHumanity WebUI（`astra-humanity` 容器，`-e DASHBOARD_PORT=3005`）；对应账号 `admin`、模型 `freellm-auto` |
| 6185 | 容器内部 | 默认 | 镜像内 WebUI 默认端口；未设置 `DASHBOARD_PORT` / `dashboard.port` 时使用。当前容器未映射 6185 |
| 2999 | 服务器 → 容器 `3001` | 使用中 | FreeLLM OpenAI 兼容 API（`freellm-freellmapi-1`），AstraHumanity 的模型端点 |
| 3010 | 服务器 | 已释放 | 旧版 NewHuman v2 API 原端口，服务已停止并禁用；迁移期间曾临时使用，现已迁至 3005 |
| 3905 | 服务器 | 已关闭 | 旧版 NewHuman v1 staging（`nh-stage`）残留进程，已清理 |

## 服务器其它监听端口（`ss -lntp` 核对）

| 端口 | 进程 / 容器 | 说明 |
|---|---|---|
| 22 | sshd | SSH 远程登录（端口 222 → 22） |
| 53 | systemd-resolved（127.0.0.53） | 本机 DNS stub |
| 80 | caddy | 公网 HTTP，反代 UFOT（→ 127.0.0.1:3004） |
| 443 | xray | 公网 HTTPS / 代理 |
| 2019 | caddy（127.0.0.1） | Caddy 管理 API，仅本机 |
| 2998 | llama-server | 本地 LFM2.5 350M 模型（llama.cpp） |
| 2999 → 3001 | freellm-freellmapi-1（容器） | FreeLLM API，供 AstraHumanity 等调用 |
| 3000 | wb-balance-proxy | WorkBuddy 余额代理，后端 127.0.0.1:17863 |
| 3001 → 8000 | bge-embed（容器） | BGE embedding 服务 |
| 3002 | node（/root/ys/app/server.mjs） | ys Node 服务 |
| 3003 | python3 google-search-mcp | Google 搜索 MCP 服务 |
| 3004 | chatd-pg | UFOT / chatd 服务（Caddy 反代目标） |
| **3005** | astra-humanity（容器） | AstraHumanity WebUI（见上） |
| 3006 → 8787 | fanqie_api（容器） | fanqie_api 服务 |
| 3007 | wb-socks-relay（容器） | WorkBuddy SOCKS relay |
| 4000 / 7000 / 8999 / 9001 | frpp（frp-panel） | FRP 穿透服务端口 |
| 5432 | postgres 14（127.0.0.1） | PostgreSQL，仅本机 |
| 7780 / 7781 / 9090 | chatd-pg（127.0.0.1） | UFOT 内部端口，仅本机 |
| 17863 → 3000 | workbuddy-new（容器，127.0.0.1） | WorkBuddy 上游服务，仅本机 |
| 18099 | openai_stub.py（127.0.0.1） | 本地 OpenAI stub，仅本机 |

## 部署约定

- 容器运行参数：`-p 3005:3005 -e DASHBOARD_PORT=3005 -v /root/AstraHumanity/data:/AstraHumanity/data`
- 修改对外端口只需重建容器并同步 `-p`、`DASHBOARD_PORT` 以及 `data/cmd_config.json` 中 `dashboard.port`
- 数据目录 `/root/AstraHumanity/data` 独立于镜像，重建容器不丢配置
