# Release and Rollback Runbook

## Image release

1. After merging to `main`, wait until all gates succeed: `AstraHumanity Full Verification` (lint + python-unit + platform + plugin + multimodal + dashboard + merge gate), `newhuman persona layer`, and `Container Image` (release-gate -> build -> smoke -> push).
2. The image workflow now builds and validates locally **before** pushing to the registry; a failed smoke test never updates `latest`.
3. Pull and recreate the production container on `47.245.176.226` with the same `docker run` flags as documented in the Chinese runbook; never change the data volume `/root/AstraHumanity/data`.
4. Post-deploy acceptance: container `healthy`, `home=200`, logs contain `WebUI is ready` / `AstrBot started` / `Websocket session starting`, no `Traceback`/`ERROR`, admin login works and `/api/v1/personas|providers|configs` return `status=ok`.

## Image rollback

Images are published with immutable tags `sha-<12-char commit>`:

```bash
docker pull ghcr.io/yingo-server/astra-humanity:sha-<12>
docker rm -f astra-humanity
# recreate with the same flags and the :sha-<12> image tag
```

Run the same post-deploy acceptance after rollback, then fix forward with a new commit.

## Data and migration rollback

- Back up `/root/AstraHumanity/data` before upgrading.
- Migrations are forward-only; to roll back, stop the container, restore the backed-up data directory, then start the previous image tag.

## APK rollback

The `Android Manager APKs` workflow keeps artifacts per run; redeploy the previous successful run artifact instead of overwriting signatures.

## Common issues

| Symptom | Action |
| --- | --- |
| `no space left on device` | `docker image prune -af && docker builder prune -af`; verify `df -h /` has > 10G free |
| Container repeatedly unhealthy | Inspect `docker logs --tail 200 astra-humanity`; roll back to the previous `sha-*` image |
| Platform disconnected | Check `Websocket session starting` logs and platform credentials |
| SSH unreachable | Server runs `ssh-guard.timer` every 30s to check port 222 and restart ssh |
