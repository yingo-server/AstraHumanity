# 端口与部署备注

> 本仓库为公开仓库，不记录任何真实服务器地址、账号、模型别名或内网拓扑。部署时按你的环境自行调整。

## 常用端口

| 端口 | 说明 |
|---|---|
| 3005 | 容器映射到宿主机的 WebUI 端口示例（`-p 3005:3005`，并设置 `DASHBOARD_PORT=3005`） |
| 6185 | 镜像默认 WebUI 端口（未设置 `DASHBOARD_PORT` 时使用） |
| 6185 / 6196 / 6199 等 | 部分平台适配器的默认回调/WebSocket 端口，按需映射 |

## 部署约定

- 数据卷：`-v /path/to/AstraHumanity/data:/AstraHumanity/data`，镜像重建不丢失配置、数据库与插件。
- 修改对外端口时同步修改容器 `-p` 映射、环境变量 `DASHBOARD_PORT` 以及 `data/cmd_config.json` 中的 `dashboard.port`。
- 不要在公开仓库、提交记录或镜像中写入真实服务器地址、密钥或管理员凭据。
