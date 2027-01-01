# AstraHumanity 工程与开发指南

本文档覆盖本地开发环境、前端/后端构建、测试、CI、容器镜像、Android APK、OpenAPI 与品牌资源的工程约定。项目架构与模块说明见 [`ARCHITECTURE.md`](ARCHITECTURE.md)。

## 1. 环境要求

| 工具 | 版本/说明 |
|---|---|
| Python | ≥ 3.12（`main.py` 启动时强制检查） |
| 包管理 | `uv`（推荐，`pyproject.toml` 项目）或 `pip` |
| Node.js / pnpm | Node 22+（CI 使用 24.13.0），pnpm 10.28.2 |
| Rust（仅 Android/Tauri） | stable 工具链，Android 目标 `aarch64-linux-android`、`armv7-linux-androideabi`、`i686-linux-android`、`x86_64-linux-android` |
| Java / Android SDK | JDK 17，Android platform 34/35、build-tools 34/35、NDK 27（CI 自动安装） |
| Docker | 仅本地构建/运行镜像时需要 |

## 2. 本地开发

### 2.1 后端

```bash
uv sync                       # 创建虚拟环境并安装依赖
uv run astrahumanity init -y  # 初始化仓库根目录的 .astrbot 标记（CLI 命令需要）
uv run main.py                # 启动核心 + WebUI（默认 6185，可用 DASHBOARD_PORT / dashboard.port 覆盖）
# 或者使用 CLI
uv run astrahumanity run      # 项目入口：astrbot.cli.__main__:cli
```

- 首次启动创建 `data/`（`cmd_config.json`、`data_v4.db` 等）并在日志输出管理员初始密码。
- 常用环境变量见 `ARCHITECTURE.md` 第 2.1 节；`ASTRBOT_PERSIST_PLUGIN_DEPS=1` 让插件依赖写入 `data/site-packages`。
- 重置 Dashboard 密码：`uv run astrahumanity password`（交互式）或 `uv run astrahumanity conf set dashboard.password '<新密码>'`；容器内为 `docker exec -it astra-humanity astrbot password`。

### 2.2 前端 WebUI

```bash
cd dashboard
pnpm install
pnpm run dev          # Vite 开发服务器（默认代理/直连后端 6185）
pnpm run build        # vue-tsc 类型检查 + vite build → dashboard/dist
pnpm run typecheck    # 仅类型检查
pnpm run generate:api # 从 ../openspec/openapi-v1.yaml 重新生成 src/api/generated/openapi-v1
pnpm run i18n:check   # 检查多语言 key 对齐
```

构建产物位于 `dashboard/dist`。源码中的 OpenAPI 生成客户端位于 `dashboard/src/api/generated/openapi-v1/`（生成物随仓库提交）；修改 `openspec/openapi-v1.yaml` 后需重新运行生成命令并提交。

### 2.3 配置与人格调试

- `data/cmd_config.json`：主配置（`newhuman` 场景模型与提示词也在此）；WebUI「AI 与人格」「设置」写入该文件。
- 新人格创建流程：新建人格（允许空系统提示词）→「与人格对话」发送要求 → 后端写入 `nh_persona_messages` / `nh_persona_objectives`。
- 可通过 `pytest tests/newhuman -q` 快速验证动态人格层；API 端到端可启动服务后用默认用户名 `astrbot` 登录（可在账户页或 `astrbot password --username` 修改）调用 `/api/v1/personas*`。

## 3. 测试

### 3.1 常用命令

```bash
# 动态人格层核心测试（CI 必跑）
python -m pytest tests/newhuman -q

# Dashboard API 与其他测试（需要完整依赖）
python -m pytest tests/test_dashboard.py tests/test_fastapi_v1_dashboard.py -q
python -m pytest tests/test_api_key_open_api.py tests/test_chat_route.py tests/test_backup.py -q

# 公开 OpenAPI / scope 文档一致性（修改 openspec/openapi-v1.yaml 后必跑）
python -m pytest tests/unit/test_openapi_scope_docs.py -q
```

> 说明：`astra-humanity.yml` 只运行 `tests/newhuman`（轻量、依赖少）；完整分层矩阵由 `full-verification.yml` 负责（`tests/unit tests/newhuman` 带 coverage 门下限 15%、功能组合矩阵、平台契约、插件/技能、多模态/提供商、lint、前端测试，并汇总到 `gate` 合并门，见第 7 节）。容器构建中的 smoke test 会启动镜像并检查首页 HTTP 200；涉及 Dashboard/API 的较大回归也可在本地或容器内执行（镜像内已安装全部依赖，可用 `docker exec` 或挂载源码运行 pytest）。

### 3.2 测试目录

- `tests/newhuman/`：动态人格层（manager、service、conversation、render、postprocess hook、sqlite store、legacy migration、品牌测试）。
- `tests/unit/`：单元测试（OpenAPI scope 文档、会话覆盖、配置、工具等）。
- `tests/test_dashboard.py` / `test_fastapi_v1_dashboard.py` / `test_api_key_open_api.py` / `test_chat_route.py` / `test_backup.py`：Dashboard/API/鉴权/聊天/备份集成测试。
- `tests/agent/`、`tests/test_*`：Agent、平台适配器（Telegram/Lark/Discord/QQ 官方/微信等）、提供商适配器等。

### 3.3 常见环境问题

- 沙箱/精简环境缺少依赖（`sqlmodel`、`pyjwt`、`sqlalchemy`、`aiosqlite` 等）时先 `uv sync` 或安装对应包。
- 不允许执行 shell 的审查场景可用 `file_read`；本地正常开发直接使用终端。

## 4. OpenAPI 与 Scope 文档流

1. 修改 `openspec/openapi-v1.yaml`（契约源；包含路径、schema、`x-astrbot-scope`、`x-astrbot-sensitive-scopes` 与 scope 定义）。
2. 运行 `python docs/scripts/update_openapi_json.py`，生成/更新：
   - `docs/public/openapi.json`（按公开 scope 过滤后的公开契约）
   - `docs/zh/dev/openapi-scopes.md`（中文 scope 对照）
   - `docs/en/dev/openapi-scopes.md`（英文 scope 对照）
3. 运行 `tests/unit/test_openapi_scope_docs.py` 确保生成物与 YAML 同步。
4. 若接口签名变化：在 `dashboard/` 运行 `pnpm run generate:api` 更新前端 SDK 与类型。

Scope 约定：路由通过 FastAPI 依赖 `ScopeDependency("...")` 声明权限；子权限用 `ScopeDependency("parent", effective_scope="child")`（如 `plugin` + `plugin:install`、`mcp` + `mcp:exec`、`config` + `config:edit_admin`、`chat` + `chat:admin`）。`astrbot/dashboard/api/router.py` 会自动写入 OpenAPI 标注。API Key 权限校验在 `auth_service.py` 的 `ALL_OPEN_API_SCOPES` / `OPEN_API_SCOPE_INCLUDES` 中维护。

## 5. 容器镜像（Dockerfile + CI）

`Dockerfile` 为三阶段构建（由 `.github/workflows/astra-image.yml` 在 main push/tag 时自动构建并推送）：

1. **dashboard-builder**：`node:22-bookworm-slim` + corepack/pnpm，安装 `dashboard/` 依赖并 `pnpm run build`，写入 `dist/assets/version`。
2. **python-builder**：`python:3.12-slim` 安装编译依赖，创建 `/opt/venv`，`pip install .`（wheel 内含 `astrbot/dashboard/dist`），并补装 `socksio uv pilk certifi`。
3. **runtime**：精简 `python:3.12-slim`，包含 `/opt/venv`、源码、ffmpeg、CJK/DejaVu 字体、git、ripgrep、tini、curl、chromium 与 chromedriver；默认 `ASTRBOT_ROOT=/AstraHumanity`、`DASHBOARD_PORT=6185`、`ASTRBOT_PERSIST_PLUGIN_DEPS=1`，健康检查访问 `http://127.0.0.1:$DASHBOARD_PORT/`。

镜像标签（`ghcr.io/yingo-server/astra-humanity`）：`:latest`、`:sha-<12位>`、`:ci-<完整sha>`、版本 tag（`v*`）。构建使用 `zstd` level 9 压缩（`--output type=registry,compression=zstd,...`）。CI 构建后 smoke test：检查 Python 依赖 import、Chromium/ChromeDriver 版本与无头运行、启动容器检查首页 HTTP 200 与标题。

本地构建/运行：

```bash
docker build -t astra-humanity .
docker run -d --name astra-humanity -p 3005:3005 \
  -e DASHBOARD_PORT=3005 -v "$PWD/data:/AstraHumanity/data" astra-humanity
```

注意：镜像内数据卷挂载点为 `/AstraHumanity/data`；升级镜像时保留该卷即可保留配置、数据库与已安装插件。插件依赖持久化依赖 `ASTRBOT_PERSIST_PLUGIN_DEPS=1`（镜像默认已设置）。

## 6. Android 管理器 APK

CI 工作流 `.github/workflows/android-manager.yml`（路径触发：`manager/**`、`dashboard/**`、`brand/**`）构建两个 APK，并上传为 workflow artifacts：

| 产物 | 源码 | 说明 |
|---|---|---|
| `astra-humanity-manager-webview.apk` | `manager/src-tauri` | Tauri v2 + Android 系统 WebView；dashboard 资源由 `rust-embed` 内嵌，运行时在 `127.0.0.1:18845+` 起 axum 反代并提供设置页；**服务端地址由用户在 APP 内手动填写**（首次启动设置页，之后右下角 ⚙ 修改） |
| `astra-humanity-manager-lite.apk` | `manager/lite-android` | 纯 Java 原生 Activity，**无 WebView**；保存/复制服务端地址并用系统浏览器打开 |

流程要点：

- WebView 版：构建 dashboard 产物 → `pnpm install`（manager）→ `pnpm tauri icon app-icon.png` 生成图标 → `pnpm tauri android init --ci` → 写入 `app/src/main/res/xml/network_security_config.xml`（全局 `cleartextTrafficPermitted="false"`，仅 `127.0.0.1` / `localhost` 放开明文，用于访问本机反代）并在 `AndroidManifest.xml` 的 `<application>` 上引用 `android:networkSecurityConfig="@xml/network_security_config"`（不再使用全局 `usesCleartextTraffic="true"`） → `pnpm tauri android build --apk --ci`（对临时 Maven 429 有 3 次重试）→ 复制 APK 并校验包内含 `index.html` 与 `libastra_humanity_manager`。
- Lite 版：`manager/lite-android/build-lite-apk.sh` 调用 Android build-tools（`aapt2`、`d8`、`zipalign`、`apksigner`）纯命令行构建。
- 管理器不包含任何生产服务器地址；不得在仓库或模板中写入私有地址（CI 与本地模板均使用占位符 `your-server`）。
- 管理器（WebView 版与 Lite 版）在用户未写 scheme 时默认补齐 `https://`；用户显式填写 `http://` 时保留（可能是可信内网），仅提示其为明文传输。

本地构建：需要 Android SDK（`ANDROID_SDK_ROOT` 或 `ANDROID_HOME`）与 Rust Android targets；Lite 版可在具备 SDK/build-tools 的环境直接运行脚本。

## 7. CI 工作流一览

| 文件 | 触发 | 内容 |
|---|---|---|
| `.github/workflows/full-verification.yml` | main push / PR / 手动 | 分层测试矩阵 + 合并门（`gate`）：`python-unit`（`tests/unit tests/newhuman`，带 `--cov=astrbot` 与 `--cov-fail-under=15` 的 coverage 门，并跑 `tests/unit/test_functional_matrix.py` 功能组合矩阵）、`platform-contracts`（QQ 官方/Telegram/WeCom/WebChat 传输契约）、`plugin-and-skills`（插件管理器、命令权限/分组/激活、技能列表与沙箱缓存）、`multimodal-and-providers`（Anthropic/OpenAI/Gemini 适配器、图片处理、自定义工具配置）、`lint`（`ruff format --check` + `ruff check`，ruff 0.15.22）、`frontend-tests`（dashboard `node --test tests/*.test.mjs` 与 `pnpm run typecheck`）；`gate` 汇总以上六项作为合并门 |
| `.github/workflows/astra-humanity.yml` | main push / PR（路径过滤） | 运行 `tests/newhuman`（安装 pytest、pytest-asyncio、aiosqlite） |
| `.github/workflows/astra-image.yml` | main push、`v*` tag、手动 | 构建并推送 GHCR 镜像（zstd-9）+ 镜像 smoke test |
| `.github/workflows/android-manager.yml` | main push（`manager/dashboard/brand` 路径）、`v*` tag、手动 | 构建 WebView APK 与 Lite APK 并上传 artifacts |

无需在企业仓库中保存上游 AstrBot 的旧工作流（文档站、Wiki 同步、stale、project sync 等已移除）；如后续需要 Issue/PR 模版可重新添加本项目自己的。

## 8. 品牌与文案约定

- 品牌源：`brand/BRAND.md`、`brand/logo.svg`（透明无边框标记）、`brand/favicon.svg`（深色圆角底）、`wordmark.svg`、`banner.svg`、`astrbot/core/newhuman/brand.py`（代码常量）。
- 前端页面标题、登录页 Logo（`dashboard/src/views/authentication/auth/LoginPage.vue`、`SetupPage.vue`、`Logo.vue`）、关于页、侧栏标题使用 AstraHumanity；登录页使用 `/logo.svg`（透明标记），logo 资源在 `dashboard/public/logo.svg`。
- 多语言（zh-CN / en-US / ja-JP / ru-RU）同步修改：`dashboard/src/i18n/locales/*/features/*.json` 与 `core/*.json`；改动后运行 `pnpm run i18n:check` 与构建。
- 后端对用户可见的错误/提示文案与品牌替换注意**不要修改 Python 标识符**（如 `AstrBotConfig`、`AstrBotUpdater`、`AstrBotCoreLifecycle`、`astrbot.*` 导入路径），只改字符串与显示内容。
- 内置插件显示信息：`astrbot/builtin_stars/*/metadata.yaml` 与 `astrbot/builtin_stars/astrbot/.astrbot-plugin/i18n/*.json`（显示名可为 AstraHumanity，但插件名 `name` 保持兼容）。

## 9. 发布与运维

- 镜像发布：推送 `v*` tag 触发 `astra-image.yml` 构建版本标签；主分支每次 push 更新 `:latest` 与 `:sha-*`。
- 部署参考：`compose.yml` 或 `docs/PORTS.md` 的端口备注（本项目的 WebUI 端口与数据卷）。容器健康状态为 `healthy` 即表示 WebUI 存活。
- 备份/恢复：WebUI「设置 → 备份」可导出/导入 `backups`；数据卷 `/AstraHumanity/data` 是完整状态。
- Telegram/插件/平台配置在 WebUI 中维护；服务器部署时避免把生产地址、密钥写入仓库或文档（仓库必须保持可公开开源）。
- 插件兼容：保持 `astrbot.api` 接口与 `data/plugins` 目录结构；使用 `/api/v1/plugins/validate/repo` 校验上游插件仓库元数据与版本范围，市场接口为 `/api/v1/plugins/market`。

## 10. 常见问题排查

- **WebUI 无法登录**：确认默认用户名 `astrbot`（或你修改后的用户名）与密码；忘记密码用 CLI 重置（见 2.1）。
- **模型/embedding 不可用**：WebUI「提供商」选择对应 tab 创建来源与模型；自定义 OpenAI 兼容端点可选「自定义 Embedding / Rerank / TTS / STT」模板。删除仍被场景引用的模型会提示场景 usage。
- **人格对话无响应/报 502/503**：检查 `newhuman.creation/summary/postprocess.provider_id`（设置 → AI 与人格 → 人格场景模型）是否可用，`postprocess.enable` 是否误关；查看 `data/logs`。
- **插件安装失败**：确认 API Key 具备 `plugin:install`（或通过 WebUI 登录）；检查网络/代理；确认镜像 `ASTRBOT_PERSIST_PLUGIN_DEPS=1`。
- **容器启动失败**：查看 `docker logs`；确认数据卷权限与磁盘空间；旧数据可从 WebUI 备份恢复。
- **OpenAPI 检查失败**：重新运行 `python docs/scripts/update_openapi_json.py` 并检查 `tests/unit/test_openapi_scope_docs.py`。

## 11. 文档维护

- 架构变更时更新 `ARCHITECTURE.md`；工程流程变更时更新 `ENGINEERING.md`；动态人格模型变更时更新 `NEWHUMAN.md`；品牌变更时更新 `brand/BRAND.md`；每次合并后在根目录 `CHANGELOG.md` 按日期/主题补一行（标注 PR 号）。
- 本仓库不保留上游 AstrBot 的旧文档站/旧更新日志/旧多语言 README；如需查阅上游文档请访问上游仓库。

### 3.4 本地运行测试

```bash
scripts/run_tests_local.sh            # 只跑轻量集合，不安装任何东西
scripts/run_tests_local.sh --install  # 需要时先装 pytest / pytest-asyncio / aiosqlite
```

- 脚本固定 `TZ=UTC`：沙箱若导出 `TZ=LCL-8`，`tzlocal`（APScheduler / cron manager 使用）会抛 `ZoneInfoNotFoundError: tzlocal() does not support non-zoneinfo timezones like LCL-8`。
- 不需要完整依赖即可运行：`tests/newhuman`（纯动态人格层，CI 必跑）与 `tests/unit/test_context_budget.py` 等不触达 `mcp` 的单元测试；`test_fact_ledger.py` / `test_reply_guard.py` / `test_group_transcript.py` / `test_session_identity.py` 在缺少 `mcp` 时会在收集阶段失败，脚本用 `--continue-on-collection-errors` 跳过。
- 其余 `tests/unit`、`tests/test_*` 需要完整依赖，交给 `full-verification.yml` 的 CI 矩阵。
- `pytest-asyncio` 的 `asyncio_default_fixture_loop_scope` 尚未在 `pyproject.toml` 里声明（`PytestDeprecationWarning` 仍会出现）；实测 `function` 与 `module` 两种取值都会让 `tests/unit/test_wakeup_pipeline.py` 等 module 作用域 async fixture 触发 loop 作用域不匹配而超时，需要先逐个 fixture 补 `loop_scope` 再启用。
