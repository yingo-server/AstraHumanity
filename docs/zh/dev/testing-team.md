# 测试团队与质量门禁

本仓库采用分层测试团队模型，所有合并与发布都必须通过对应层级门禁。

## 角色与职责

| 团队 | 覆盖范围 | 对应测试 | 门禁 |
| --- | --- | --- | --- |
| 人格治理测试组 | `astrbot/core/newhuman`、响应守卫、人格 Dashboard 服务、后审查 | `tests/newhuman/**` | 所有 PR + push，必过 |
| 平台消息传输测试组 | QQ 官方（WebSocket/Webhook）、WebChat、Telegram、企业微信、Wake/发送流水线 | `tests/unit/test_*platform*`、`tests/test_qqofficial*`、`tests/test_telegram*`、`tests/test_webchat*` | 所有 PR + push，必过 |
| 插件与技能测试组 | 插件加载/卸载/重载、命令管理、服务契约、技能、权限 | `tests/test_plugin_manager.py`、`tests/unit/test_command_*`、`tests/test_skill_manager*` | 所有 PR + push，必过 |
| 多模态与 Provider 测试组 | 图像/音频/文件、工具图片缓存、各 Provider 请求/响应适配 | `tests/test_*source*`、`tests/unit/test_*provider*`、`tests/test_tool_loop_agent_runner.py` | 所有 PR + push，必过 |
| 功能组合矩阵组 | 平台 × 会话类型 × 流式 × 分段 × 后审查 × Provider 协议排列组合 | `tests/unit/test_functional_matrix.py` | 所有 PR + push，必过 |
| 前端测试组 | Dashboard node:test 套件 + TypeScript 类型检查 | `dashboard/tests/*.test.mjs`、`pnpm run typecheck` | 所有 PR + push，必过 |
| 发布与端到端测试组 | 容器镜像构建、依赖导入、Chromium 无头、HTTP 3005/6185 健康检查 | `astra-image.yml` smoke | 发布前 + 镜像构建 |

## 功能组合矩阵原则

所有功能判定必须写成“轴 × 轴”的参数化测试，禁止只测单一路径。至少覆盖：

- 平台：`qq_official`、`qq_official_webhook`、`webchat`、`telegram`、`lark`、`aiocqhttp`、`discord`、`wecom_ai_bot`、`slack`
- 会话类型：私聊 / 群聊
- 平台元数据异常、空值、异常抛出 → 默认按安全策略处理（流式 fail-closed）
- 流式开关 × 响应守卫（后审查缓冲） × 分段回复 × 工具调用/图片/文件
- Provider 协议：OpenAI Chat、OpenAI Responses、Gemini、Anthropic
- 人格状态：普通人格、默认人格、禁用人格、未知人格、无要求摘要人格、长回复分段
- 插件状态：启用 / 停用 / 卸载 / 重装 / 改名

矩阵测试文件：`tests/unit/test_functional_matrix.py`。新增平台或人格语义改动时，必须同步扩矩阵维度。

## 流水线门禁

1. `AstraHumanity Full Verification`（PR / push / 手动）：
   - Python 单元测试：`tests/unit` + `tests/newhuman` 全量
   - Dashboard：`tests/*.test.mjs` + `typecheck`
   - 任一失败即阻断合并。
2. `AstraHumanity (newhuman persona layer)`：人格层独立快速门禁，任何宿主或 Dashboard 改动都会触发。
3. `AstraHumanity Container Image`：镜像构建 + 镜像内依赖导入 + Chromium 无头 + HTTP 冒烟，镜像构建失败不可发布。
4. `Android Manager APKs`：Android 产物构建门禁。
5. 发布前人工/自动化检查：线上 `home=200`、健康状态、WebUI ready、平台 Websocket 启动、日志无 Traceback/ERROR。

## 测试编写约定

- 每个缺陷修复必须带回归测试，且测试名描述触发条件与期望结果。
- 涉及平台/能力判定的逻辑必须提供正例、反例、元数据异常三类用例。
- 不得依赖真实外部网络；使用 `httpx.MockTransport`、本地 fake provider 或 tmp_path。
- 测试中的时间、随机数、文件系统写入必须可控，不允许真实睡眠或向仓库外写文件。
- 需要本地进程隔离的测试在 CI 里通过 `bubblewrap` 提供，测试自身 Monkeypatch 沙箱状态时须显式声明。


## 工作流现状（与 CI 一致）

- PR / main 门禁：`AstraHumanity Full Verification`
  - `lint`：`ruff format --check .` + `ruff check .`
  - `python-unit`：`tests/unit` + `tests/newhuman`，带覆盖率门禁（`--cov-fail-under=15`）并上传 `coverage.xml`
  - `platform-contracts`、`plugin-and-skills`、`multimodal-and-providers`：按分级测试文件清单执行
  - `frontend-tests`：Dashboard node:test + typecheck
  - `gate`：以上全部通过后才算通过
- 发布门禁：`AstraHumanity Container Image` 先跑 `release-gate`，镜像本地构建 + smoke 通过后才 push registry
- 回滚与线上验收：见 `docs/zh/dev/runbook.md` / `docs/en/dev/runbook.md`
