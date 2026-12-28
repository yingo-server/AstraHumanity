# 发布与回滚 Runbook

## 镜像发布

1. 合并到 `main` 后等待以下门禁全部成功：
   - `AstraHumanity Full Verification`（含 lint、python-unit、platform、plugin、multimodal、dashboard 与 merge gate）
   - `AstraHumanity (newhuman persona layer)`
   - `AstraHumanity Container Image`（release-gate → build → smoke → push）
2. 镜像工作流现在采用 **先构建并本地验证，再推送 registry** 的顺序；smoke 失败时不会更新 `latest`。
3. 拉取并重建线上容器（服务器 `47.245.176.226`）：
   ```bash
   docker pull ghcr.io/yingo-server/astra-humanity:latest
   docker rm -f astra-humanity
   docker run -d --name astra-humanity --restart unless-stopped \
     -p 3005:3005 -p 6185 -v /root/AstraHumanity/data:/AstraHumanity/data \
     -e DASHBOARD_PORT=3005 -e ASTRBOT_ROOT=/AstraHumanity \
     -e ASTRBOT_PERSIST_PLUGIN_DEPS=1 \
     -e CHROME_BIN=/usr/bin/chromium -e CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium \
     -e PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
     -e PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium \
     ghcr.io/yingo-server/astra-humanity:latest
   ```
4. 部署后验收（任一失败即回滚）：
   - `docker ps --filter name=astra-humanity` 状态为 `healthy`
   - `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3005/` 为 `200`
   - `docker logs --tail 100 astra-humanity | grep -E "WebUI is ready|AstrBot started|Websocket session starting"`
   - 日志中无 `Traceback` / `ERROR`
   - 管理员登录 + `/api/v1/personas`、`/api/v1/providers`、`/api/v1/configs` 返回 `status=ok`

## 镜像回滚

镜像按 `sha-<12位提交哈希>` 持久化，无需重构建即可回滚：

```bash
docker pull ghcr.io/yingo-server/astra-humanity:sha-<12>
docker rm -f astra-humanity
# 用同一组 docker run 参数启动，镜像改为 :sha-<12>
```

回滚后同样执行上面的部署后验收。`latest` 回到正确版本后，再在 GitHub 上打新的修复提交重新触发发布。

## 数据与迁移回滚

- 升级前先做 `/root/AstraHumanity/data` 备份（`tar czf /root/backups/data-$(date +%F).tgz /root/AstraHumanity/data`），备份完成后再重建容器。
- 数据库迁移只前进；回滚需同时回滚代码与数据目录中的 `data_v4.db`：
  ```bash
  docker rm -f astra-humanity
  rm -rf /root/AstraHumanity/data/data_v4.db
  tar xzf /root/backups/data-<日期>.tgz -C /
  # 再用回滚前镜像版本启动容器
  ```

## APK 回滚

`Android Manager APKs` 工作流保留每次构建的 artifact；回滚时重新发布上一个成功 run 的 APK artifact，不要覆盖旧版签名。

## 常见故障

| 现象 | 处理 |
|---|---|
| `no space left on device` | `docker image prune -af && docker builder prune -af`；确认 `df -h /` 仍有 > 10G |
| 容器反复 unhealthy | 看 `docker logs --tail 200 astra-humanity`，回滚到上一个 `sha-*` 镜像 |
| QQ/平台未连接 | 检查 `Websocket session starting` 日志与平台凭据配置 |
| SSH 失联 | 服务器有 `ssh-guard.timer` 每 30s 检查 222 端口并重启 ssh |
