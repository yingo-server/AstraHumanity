# AstraHumanity 项目架构

AstraHumanity 是 [AstrBot](https://github.com/AstrBotDevs/AstrBot)（AGPL-3.0-or-later）的衍生项目，核心差异是用 **动态人格层（NewHuman）** 取代上游的静态人格提示词：人格是一段持续演进的对话记录（A）加一组客观要点（O），由后处理审查器按要点清洗模型回复。上游归属与许可见 `NOTICE-NewHuman.md`。

本文档描述仓库的整体结构、运行时组件、主要数据流与扩展点。工程规范、构建、测试、CI、部署见 [`ENGINEERING.md`](ENGINEERING.md)。

## 1. 目录结构

```
.
├── main.py                      # Python 启动入口（版本检查 → runtime bootstrap → CLI/CoreLifecycle）
├── runtime_bootstrap.py         # 运行时目录/环境初始化
├── pyproject.toml               # 包元数据、依赖、CLI 入口、构建配置
├── Dockerfile                   # 三阶段镜像：dashboard 构建 / Python venv / 精简运行时
├── compose.yml                  # 单容器部署示例
├── ARCHITECTURE.md              # 本文档
├── ENGINEERING.md               # 工程与开发指南
├── NEWHUMAN.md                  # 动态人格层说明与配置
├── CHANGELOG.md                 # 按日期/主题的变更记录
├── brand/                       # 品牌资产与规范（logo/favicon/wordmark/banner/BRAND.md）
├── openspec/
│   └── openapi-v1.yaml          # API v1 OpenAPI 契约源文件
├── docs/
│   ├── public/openapi.json      # 由 openspec 生成的公开 OpenAPI（含 scope 裁剪）
│   ├── en/dev/openapi-scopes.md # API Scope 对照（英文，生成）
│   ├── zh/dev/openapi-scopes.md # API Scope 对照（中文，生成）
│   ├── scripts/update_openapi_json.py
│   ├── PORTS.md                 # 端口备注
│   └── README.md                # 文档入口
├── astrbot/                     # 后端 Python 包（保持 astrbot.* 导入路径以兼容上游插件）
│   ├── api/                     # 对外插件 API（给插件使用的稳定接口）
│   ├── builtin_stars/           # 内置插件（astrbot、builtin_commands 等）
│   ├── cli/                     # `astrahumanity` / `astrbot` CLI 命令
│   ├── core/                    # 核心运行时（生命周期、管道、提供商、平台、插件等）
│   │   ├── newhuman/            # 动态人格层实现
│   │   ├── pipeline/            # 消息处理管道
│   │   ├── platform/            # IM 平台适配器
│   │   ├── provider/            # 模型提供商适配器与实例管理
│   │   ├── config/              # 默认配置、配置元数据、配置对象
│   │   ├── agent/               # Agent 运行时与 runner
│   │   ├── astr_agent_runtime/  # Agent 运行时钩子、工具、子代理
│   │   ├── knowledge_base/      # 知识库
│   │   ├── skills/              # 技能系统
│   │   ├── db/                  # SQLite / SQLModel 数据库
│   │   └── utils/               # 通用工具（路径、证书、更新、迁移等）
│   └── dashboard/
│       ├── server.py            # Dashboard HTTP 服务封装（FastAPI + uvicorn + 中间件）
│       ├── api/                 # FastAPI 路由模块（v1 与 legacy /api 兼容路由）
│       ├── services/            # 业务服务层（配置、人格、插件、对话、提供商等）
│       ├── schemas.py           # Pydantic 请求模型
│       ├── responses.py         # 统一响应信封与 ApiError
│       ├── async_utils.py       # 异步/同步调用适配
│       └── dist/                # 构建产物目录（由 hatch_build.py 打入包内）
├── dashboard/                   # 前端 Vue 3 + Vite + Vuetify WebUI
│   ├── src/
│   │   ├── api/                 # http.ts、v1.ts、generated/openapi-v1 SDK
│   │   ├── components/          # 通用与业务组件（chat/provider/persona/config/...）
│   │   ├── composables/         # 组合式逻辑
│   │   ├── views/               # 页面视图（含 persona、provider、knowledge-base 等）
│   │   ├── layouts/             # 布局（full/blank）
│   │   ├── router/              # 路由定义
│   │   ├── stores/              # Pinia 状态
│   │   ├── i18n/locales/        # zh-CN / en-US / ja-JP / ru-RU 四语文案
│   │   ├── utils/               # 错误处理、确认框等
│   │   └── theme/               # Vuetify 主题与样式
│   └── public/                  # favicon.svg、logo.svg、robots.txt
├── manager/                     # Android 管理器（CI 构建 APK）
│   ├── src-tauri/               # Tauri v2 (Rust) 管理器：内置 Web 资源 + 本地反代
│   ├── lite-android/            # 原生 Android 轻量版（无 WebView）
│   └── app-icon.png             # 应用图标源图
├── tests/                       # 后端测试（newhuman、unit、agent、平台/提供商适配器等）
└── .github/workflows/           # CI：测试、容器镜像、Android APK
```

## 2. 运行时架构

### 2.1 启动链路

1. `main.py` 检查 Python ≥ 3.12，调用 `runtime_bootstrap.initialize_runtime_bootstrap()` 设置路径与运行环境。
2. CLI 解析参数（`--reset-password`、`--port` 等）后进入 `astrbot.cli`。
3. `AstrBotCoreLifecycle`（`astrbot/core/core_lifecycle.py`）按顺序初始化：
   - 日志（`LogManager`）、数据库（`SQLiteDatabase`，默认 `data/data_v4.db`）、`SharedPreferences`；
   - 配置档案管理 `AstrBotConfigManager` 与路由 `UmopConfigRouter`；
   - 数据迁移（会话、配置等）；
   - **`NewPersonaManager`（动态人格层）**，挂载 `SQLitePersonaStore`；
   - `ProviderManager`（模型提供商）、`PlatformManager`（IM 适配器）、`ConversationManager`、`PlatformMessageHistoryManager`、`KnowledgeBaseManager`、`CronJobManager`、`SubAgentService`；
   - `star_context`（插件上下文）→ `PluginManager` 重载插件；
   - `AgentRuntime`（`astrbot` 本地运行时等）与子代理启动；
   - `EventBus` → `PipelineScheduler`（按配置档案/会话路由消息）；
   - Dashboard WebUI（FastAPI 应用，见第 4 节）。
4. `initialize()` 完成后服务开始监听；`stop()` 负责优雅关闭。

关键环境变量：

| 变量 | 作用 |
|---|---|
| `ASTRBOT_ROOT` | 运行根目录（默认项目/安装根）；数据目录为 `<root>/data` |
| `DASHBOARD_PORT` | WebUI 监听端口（镜像默认 `6185`，部署示例使用 `3005`） |
| `ASTRBOT_PERSIST_PLUGIN_DEPS` | 设为 `1` 时插件 pip 依赖持久化到 `data/site-packages`，重建容器不丢失 |
| `CHROME_BIN` / `CHROMIUM_EXECUTABLE_PATH` / `PUPPETEER_EXECUTABLE_PATH` / `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` | 浏览器可执行文件路径（容器内置 Chromium） |
| `ASTRBOT_RESET_DASHBOARD_PASSWORD` | 启动时重置 WebUI 密码（由 `--reset-password` 设置） |

### 2.2 消息处理管道

消息由平台适配器进入 `EventBus`，由 `PipelineScheduler` 调度到按阶段顺序执行的 `Pipeline`（见 `astrbot/core/pipeline/stage_order.py`）：

1. `WakingCheckStage`：判断是否需要唤醒（@、前缀、私聊等）
2. `WhitelistCheckStage`：白名单/黑名单
3. `SessionStatusCheckStage`：会话启用状态
4. `RateLimitStage`：频率限制
5. `ContentSafetyCheckStage`：内容安全
6. `PreProcessStage`：预处理
7. `ProcessStage`：交给插件（Star）处理，或走 Agent/LLM 调用
8. `ResultDecorateStage`：结果加工（前缀、TTS、T2I 等）
9. `RespondStage`：发送回复

### 2.3 人格后端扩展与动态人格层（`astrbot/core/persona_backends.py` + `astrbot/core/newhuman`）

宿主级公共契约位于 `persona_contract.py`（`PersonaManagerProtocol`、异常与长度限制）、`persona_defaults.py`（默认提示词）和 `brand.py`（品牌常量）；宿主及 Dashboard 不直接 import `newhuman` 内部模块。宿主通过 `persona_backends.create_persona_manager(backend, db_helper=..., acm=...)` 构造 `persona_mgr`，实现由顶层配置 `persona_backend` 选择（默认 `newhuman`，`legacy` 使用上游静态人格表）。`astrbot/core/persona_mgr.py` 保持上游原生 `PersonaManager` 不变；动态层实现放在独立后端模块中，`core_lifecycle` 不感知其存储与实现细节。

回复后处理同样通过宿主扩展点接入：`astrbot/core/astr_agent_runtime/response_guard.py` 提供通用 `ResponseGuard` 注册表（缓冲策略、响应审查、工具调用文本审查），`MainAgentHooks` / `tool_loop_agent_runner` / `internal` 只调用通用守卫接口，不直接依赖 `newhuman`。动态人格后端构造时注册 `PersonaResponseGuard`，且后处理默认关闭（`newhuman.postprocess.enable=false`）。


核心数据模型（详见 `NEWHUMAN.md`）：

- **A（对话记录）**：`nh_persona_messages`，保存人格创建对话与后续要求；
- **O（客观要点）**：`nh_persona_objectives`，每轮用户要求被摘要成一条第三人称客观说明；
- **人格元数据**：`nh_personas`（id、名称、基础提示词、对话记录相关字段、提示词覆盖等），迁移标记在 `nh_meta`；
- 数据库文件默认复用 `data_v4.db`，由 `SQLitePersonaStore` 读写。

模块分工：

| 文件 | 职责 |
|---|---|
| `models.py` | `PersonaContext`、消息/要点数据模型 |
| `service.py` | 领域用例：人格 CRUD、要求轮次追加、摘要、上下文替换、提示词渲染 |
| `sqlite_store.py` | SQLite 存储实现与 schema 迁移（`nh_*` 表） |
| `manager.py` | 运行时适配层：兼容上游 `PersonaManager` 接口、按配置档案/会话（umo）解析默认人格、模板覆盖、`resolve_selected_persona`、`append_requirement_with_llm` 等 |
| `conversation.py` | 人格创建对话：调用 LLM 生成回复与客观要点摘要 |
| `render.py` | 将人格上下文渲染为系统提示词（创建/聊天/审查）；`chat_context_mode=memory` 时另产出舞台说明与回放轮次（`render_chat_stage_instruction` / `render_chat_memory_turns`） |
| `prompts.py` | 引用宿主级默认提示词（`astrbot/core/persona_defaults.py`）并提供模板对象 |
| `postprocess_hook.py` | 可选回复审查实现：`pass` / `rewrite` / `refuse`（仅在显式启用时生效） |
| `response_guard.py` | 向宿主通用 `ResponseGuard` 扩展点注册常开的 `SimulationResponseGuard`（模拟台词抽取门）与可选的 `PersonaResponseGuard`（审查器） |
| `backend.py` | 动态人格后端工厂：装配 SQLite 存储与响应守卫，供 `persona_backends` 注册表调用 |
| `settings.py` | 读取 `newhuman` 配置命名空间（provider、超时、重试、分段、提示词） |
| `brand.py` / `_log.py` | `brand.py` 仅为宿主 `astrbot/core/brand.py` 的兼容转出；`_log.py` 为日志封装 |

人格生命周期：

- **创建对话**：用户在人格表单/详情中发送要求 → `append_requirement_with_llm` 加锁处理 → 追加 A 对话 → 生成 O 客观要点（可单独模型）→ 返回更新后的对话记录与要点。
- **聊天**：`PersonaSelector` 或会话覆盖（`session_overrides.py`）决定当前人格；`resolve_selected_persona` 读取当前配置档案；`render_chat_system_prompt` 渲染系统提示词注入 Agent（默认 `chat_context_mode=memory` 时系统提示词只保留舞台说明与输出格式、A 作为 `_no_save` 回放轮次，见 2.12；`prompt` 模式仍是该函数的 ①+②+A 渲染）；仅当显式开启 `newhuman.postprocess.enable` 时，才通过通用 `ResponseGuard` 在回复发送前审查（可使用独立的审查模型，按长度分段，重写/拒绝策略）。
- **多配置档案**：不同配置档案（profile）可以有自己的 `newhuman.*` 场景模型、超时、提示词；`templates_for(umo)` 按会话/档案读取，避免全局缓存互相污染。
- **默认人格**：配置路径优先 `agent.config.persona.persona_id`（追平上游语义，非 astrbot 运行时回退到 `agent.config.persona_id`），历史/会话覆盖会过滤无效值；默认人格有内置 `default`。
- **导入导出**：支持人格 JSON（v1 三字段兼容；v2 带 `schema_version: 2`、消息记录 A、客观要点 O、提示词覆盖）；后端创建/更新接口接受 A/O/提示词覆盖。

相关配置命名空间（`data/cmd_config.json` → `newhuman`，由设置页「AI 与人格」渲染）：

```json
{
  "creation": {"provider_id": "", "timeout_seconds": 60},
  "summary": {"provider_id": "", "timeout_seconds": 0},
  "postprocess": {"enable": false, "provider_id": "", "timeout_seconds": 20, "max_attempts": 2, "max_review_segments": 8},
  "prompts": {"base": "<默认>", "chat_prefix": "<默认>", "postprocess": "<默认>", "objective_summary": "<默认>"}
}
```

`DEFAULT_CONFIG` 中四段 prompts 默认填入内置常量；配置加载迁移会把旧空值补齐。该 JSON 只是人格场景相关的子集；`chat_context_mode`、`group_sync`、`reply_guard`、`facts_retention_days` 等完整命名空间清单见 2.11。

### 2.4 配置系统

- 默认配置与元数据：`astrbot/core/config/default.py` 的 `DEFAULT_CONFIG`、`CONFIG_METADATA_2`（及 `CONFIG_METADATA_3`）。
- 配置文件：`data/cmd_config.json`（UTF-8，兼容 BOM）；首次启动自动创建/校验完整性。
- 配置档案：`AstrBotConfigManager` 管理 `default` 及用户创建的档案（`data/config/` 下 `abconf_*` 文件），`UmopConfigRouter` 按 UMO 路由到档案；路由持久化到 SharedPreferences。
- 会话级覆盖：`session_overrides.py` 保存每会话的 provider/人格等覆盖，写入时只允许一条人格路径生效，空串表示继承、`[%None]` 表示显式禁用。
- 配置读写 API：`/api/v1/system-config`、`/api/v1/config-profiles*/`、`/api/v1/config-routes*`。PUT 支持局部更新语义；敏感字段（dashboard 密码/TOTP、provider key）按掩码脱敏并支持回写保留；修改 Dashboard 安全字段要求 `config:edit_admin` 范围；TOTP 保护字段需要二次验证。
- WebUI 配置项渲染：`CONFIG_METADATA_2` 定义分组/类型/默认值/条件显示，文案在 `dashboard/src/i18n/locales/*/features/config-metadata.json`。

### 2.5 存储与数据目录

`<ASTRBOT_ROOT>/data` 下主要目录/文件：

| 路径 | 说明 |
|---|---|
| `data_v4.db` | 主 SQLite 数据库（会话、人格等业务数据） |
| `data_v4_button_callbacks.db` | 交互按钮回调存储 |
| `knowledge_base/kb.db` | 知识库向量/文档元数据 |
| `config/` | 配置档案文件 |
| `plugins/`、`skills/` | 插件与技能数据 |
| `t2i_templates/`、`attachments/`、`webchat/`、`temp/` | 模板、附件与临时文件 |
| `site-packages/` | 持久化插件 pip 依赖（`ASTRBOT_PERSIST_PLUGIN_DEPS=1`） |
| `logs/` | 运行日志 |
| `legacy_newhuman/` | 从旧 NewHuman 迁移时归档的原始数据（如存在） |

### 2.6 模型提供商

- 适配器注册表位于 `astrbot/core/provider/sources/`，由 `ProviderManager` 按配置实例化与加载；提供商来源（provider source）保存连接信息，模型条目（provider）引用来源与模型名。
- 提供商类型（`provider_type`）覆盖：`chat_completion`、`embedding`、`rerank`、`speech_to_text`、`text_to_speech`、`decision` 等；模板定义在 `CONFIG_METADATA_2.provider_group.metadata.provider.config_template`，包含自定义 OpenAI 兼容模板（如「自定义 Embedding」「自定义 Rerank」「自定义 TTS」「自定义 STT」）。
- API：`/api/v1/provider-sources*`、`/api/v1/providers*`；列表响应按调用方（API Key）脱敏凭据，写入支持掩码回写；前端 `dashboard/src/views/ProviderPage.vue` 与 `composables/useProviderSources.ts` 负责来源/模型管理、场景使用提示与删除引用告警。
- 场景引用：`newhuman.creation/summary/postprocess.provider_id` 与 `agent.config.model.provider_id` 会被聚合为模型的场景使用标签。

### 2.7 插件、技能与工具

- **插件系统**：`PluginManager`（`astrbot/core/star/`）扫描 `data/plugins` 与内置插件 `astrbot/builtin_stars/`；插件通过 `astrbot.api` 注册事件处理器、命令、Web 页面等；WebUI 插件管理 API 在 `astrbot/dashboard/api/plugins.py`。
- **兼容性**：保留 `astrbot.*` 包名与 `astrbot.api` 导出；插件元数据与市场校验接口 `/api/v1/plugins/validate/repo` 会基于上游市场元数据检查版本范围，市场数据来自 `PLUGIN_DEFAULT_REGISTRY_URL`；API Key 安装/卸载/更新等敏感操作需要 `plugin:install` 子 scope。
- **技能/工具/MCP**：`astrbot/core/skills/`、`astrbot/core/astr_agent_runtime/tools`、MCP 服务配置与工具权限；Dashboard 对应 API 在 `skills.py`、`tools.py`、`extensions.py`，页面在「扩展」工作区（插件/市场/MCP/技能/组件）。

### 2.8 平台适配器

`astrbot/core/platform/sources/` 下按 `register_platform_adapter` 注册（`qqofficial`、`aiocqhttp`、`telegram`、`lark`、`discord`、`wecom`、`weixin` 等）。平台配置在 `data/cmd_config.json` 的 `platform` 列表；Dashboard 通过 `astrbot/dashboard/services/platform_service.py` 与 `api/platform.py` 展示/注册。QQ 官方机器人在配置里使用 `type: qq_official`，字段 `appid` / `secret`。

### 2.9 事实账本与观测（L0 / L6）

底层是一张只追加的事实表 `fact_events`（`astrbot/core/db/po.py::FactEvent`，`astrbot/core/fact_ledger.py` 负责写入）：所有网关边界、探针与信任判定都落一行不可变记录，聚合统计只是它的派生视图——需要回答「何时、对谁、发生了什么、为什么」时读事实表，而不是各自维护计数器。

`fact_events` 字段（与 `FactEvent` 定义一致）：

| 列 | 含义 |
|---|---|
| `id` | 自增主键 |
| `ts` | 事件时间（naive UTC） |
| `kind` | 事实类型（见下表，最长 32） |
| `stage` | 产生位置（如 `pipeline_ingress`、`pipeline_egress`、`simulation`） |
| `umo` / `platform_id` / `session_id` / `message_type` | 会话身份四元组，由 `session_fields(umo)` 经 `split_umo` 拆出（见 2.10） |
| `action` / `reason` | 结果与原因（如 `accept`/`sent`/`pass`/`drop`，`unbounded`/`meta_leak`） |
| `trust` | 来源信任级：`TRUST_OPERATOR`/`TRUST_ADMIN`/`TRUST_MEMBER`/`TRUST_PLUGIN`/`TRUST_SYSTEM`（`trust_of_event(event)` 推断） |
| `trace_id` | 取自事件 trace（`trace_id_of(event)`），可关联链路 |
| `payload` | JSON 扩展字段（组件类型、`bounded`/`raw_chars` 等） |

索引：`ix_fact_events_kind_ts (kind, ts)`、`ix_fact_events_umo_ts (umo, ts)`。写入入口为 `build_fact(...)` + `record_fact(db_helper, **fields)` / `record_event_fact(db_helper, ...)`，写失败只降级为 debug 日志，不阻塞业务。

事实类型（`fact_ledger` 常量）与写入点：

| kind | 写入点 | 说明 |
|---|---|---|
| `gateway_inbound` | `pipeline/scheduler.py::_record_gateway_ingress` | 每个进入管道的事件一行，`stage=pipeline_ingress`、`action=accept`，payload 含 `message_id`/`self_id`/`sender_id`/`wake`/`text_len` |
| `gateway_outbound` | `pipeline/scheduler.py::_record_gateway_egress` | 仅当事件确实发送过（`_has_send_oper`）时写一行，`stage=pipeline_egress`、`action=sent`，payload 含 `components`/`component_types` |
| `reply_guard` | `pipeline/reply_guard.py::record_reply_guard_probe` | 每次出站守卫决策一行（含 `action`/`flags`/`fingerprint`），同时写小时计数表 `reply_guard_stats`（派生视图） |
| `tool_call` | `astrbot/core/astr_agent_runtime/tool_executor.py` | 工具调用探针（成功/错误） |
| `cron_run` | `astrbot/core/cron/manager.py` | 定时任务执行探针（completed/failed/cancelled/dispatched） |
| `kb_retrieval` | `astrbot/core/knowledge_base/kb_mgr.py` | 每次知识库检索一行（ok/empty/error） |
| `plugin_handler` | `astrbot/core/pipeline/context_utils.py` | 插件事件处理器探针（解包被包装的 handler） |
| `sim_line` | `astrbot/core/newhuman/simulation.py::record_sim_fact` | 模拟台词抽取结果，`action=ok|fail`，`reason=unbounded|empty|meta_leak|unterminated`，`stage=simulation`、`trust=system`，payload 含 `bounded`/`raw_chars` |
| `trust` | 预留常量 `FACT_TRUST` | 信任判定类事实 |

保留期：`cleanup_old_facts(db_helper, days)` 执行 `DELETE FROM fact_events WHERE ts < :cutoff`；`run_fact_retention(...)` 按 `FACT_RETENTION_INTERVAL_SECONDS`（6 小时）周期调用，配置项 `newhuman.facts_retention_days`（默认 `30`，`0` 表示不清理、永久保留）。保留期循环不登记进 `curr_tasks`，`lifecycle.start()` 不会等待这个 6 小时循环。

观测读模型：`astrbot/dashboard/services/stat_service.py::get_usage_overview(range_key)` 支撑 `GET /api/v1/stats/usage-overview`（已登记进 `openspec/openapi-v1.yaml`）。响应除请求/Token/延迟/会话/模型排行/趋势外，还含两块与事实表相关的数据：

- `probes`（`_probe_overview`）：`tool_call`（total/ok/error）、`cron_run`（total/completed/failed/cancelled/dispatched）、`kb_retrieval`（total/ok/empty/error）、`sim_line`（total/ok/fail）、`gateway`（total/inbound/outbound）。
- `reply_guard`（`_guard_overview`）：从 `fact_events` 的 `reply_guard` 行聚合 `total`/`dup_removed`/`echo`/`empty`/`dropped`/`by_platform`；窗口内尚无 fact 行时回退到旧计数表 `reply_guard_stats`，并以 `source="counter"` 标记。

### 2.10 身份、渲染与群聊读模型（L1 / L2 / L4）

| 模块 | 主要导出 | 职责 |
|---|---|---|
| `astrbot/core/platform/message_session.py` | `MessageSession`（`from_str`）、`split_umo`、`platform_id_of`、`umo_belongs_to_platform` | **全仓唯一的 UMO 解析点**：`split_umo` 按 `split(":", 2)` 返回 `(platform_id, message_type, session_id)`（`session_id` 允许含冒号），空串/少于三段/平台 id 为空返回 `None`；`platform_id_of` 返回平台适配器实例 id（缺失为 `""`）。`fact_ledger`、`group_transcript`、`reply_guard`、`group_chat_context`、会话管理/清理服务都经它取平台 id，不再自己切字符串 |
| `astrbot/core/message/render.py` | `chain_to_parts`、`parts_to_text`、`describe_chain`、`render_chain`、`render_history_row` | 统一的消息链渲染：`chain_to_parts` 把消息链转成可序列化部件（`platform_message_history_mgr.py` 入库时使用），`parts_to_text` 摊平为纯文本（群聊场景轮次），`describe_chain`/`render_chain` 用于日志与历史行，`render_history_row` 产出 `#id [who]: text` 形式的历史行（群同步块与 `GroupTranscript.lines`） |
| `astrbot/core/group_transcript.py` | `GroupTranscript(history_manager)`：`available`、`recent(umo, limit=10)`、`window(umo, minutes=10, limit=50)`、静态 `lines(rows)` | **群聊历史唯一读模型**：`recent` 返回最近 N 条（最旧在前，单页上限 `MAX_PAGE_SIZE=200`）；`window` 在 `recent` 基础上按 `created_at` 过滤最近 N 分钟（无可用时间戳的行被丢弃）；`lines` 调 `render_history_row`。底表是 `platform_message_history`，群同步冷/热快照与审查上下文都读同一份、同一顺序 |

### 2.11 回复守卫策略与配置命名空间（L3 / L5）

`astrbot/core/pipeline/reply_guard.py` 是「对模型输出零信任」的确定性出站检查，始终挂在 `ResultDecorateStage`（`astrbot/core/pipeline/result_decorate/stage.py`）的回复定稿前：

| 符号 | 说明 |
|---|---|
| `ACTION_PASS` / `ACTION_COLLAPSE` / `ACTION_DROP` | 三种决策动作：原样放行 / 折叠重复句后放行 / 丢弃（清空 `result.chain`） |
| `ECHO_ACTION_PASS` / `ECHO_ACTION_DROP` | `echo_action` 两个合法取值，默认 `pass`（只观察并记录回显，`drop` 为显式选择） |
| `apply_reply_guard(event, result, *, echo_action="pass")` | 对最终文本做空回复/回显/重复检查，返回决策字典（`action`、`reason`、`source`、`dropped`、`flags`、`fingerprint`、`length`、`dup_removed`、`echo`、`empty`）；`source` 取 `rule:pass` / `rule:empty_drop` / `rule:echo_drop` / `rule:dup_collapse` |
| `reply_guard_settings(config)` / `reply_guard_enabled(config)` | 读取 `newhuman.reply_guard.enable`（默认 `True`）与 `newhuman.reply_guard.echo_action`；非法值一律回退默认，保证守卫「常开且非破坏性」 |
| `collapse_repeated_text(text)` | 句级去重对任意长度回复生效（只丢弃与紧邻前一句规范化后相同的句子）；整条回复重复的检测限制在固定尾部窗口（最多 80 字符），因此随回复长度保持 O(1) |
| `is_echo_of_user(reply, user_text)` | 判定回复是否只是复述用户消息（规范化后长度 ≥ 8 且相等，或包含且占比 ≥ 60%） |
| `schedule_reply_guard_probe(db_helper, event, probe)` / `pending_probe_tasks()` | 异步写事实行与小时计数，不阻塞管道；任务句柄保存在模块级强引用集合 `_REPLY_GUARD_PROBE_TASKS`，避免 asyncio 弱引用导致任务被 GC 而丢写 |

`newhuman` 配置命名空间（`data/cmd_config.json` 的 `newhuman` 段，`astrbot/core/config/default.py` 与设置页元数据同源；2.3 中的 JSON 只是其中的人格场景子集）：

| 键 | 默认 | 作用 |
|---|---|---|
| `newhuman.chat_context_mode` | `memory` | 人格进入聊天窗的方式：`memory`（A 作前文轮次回放）或 `prompt`（旧行为：整段渲染进系统提示词），见 2.12 |
| `newhuman.creation` / `summary` | `provider_id=""`、`timeout_seconds` 60 / 0 | 人格创建与客观要点摘要的场景模型 |
| `newhuman.postprocess` | `enable=false`、`timeout_seconds=20`、`max_attempts=2`、`max_review_segments=8`、`on_error="pass"` | 回复审查器（默认关闭） |
| `newhuman.group_sync.enable` | `true` | 群聊上下文同步总开关 |
| `newhuman.group_sync.scene_injection` | `true` | 场景式注入：同步行作为同窗口轮次注入（见 2.12）；`false` 时退回文本块注入 |
| `newhuman.group_sync.hot_enable` / `hot_cnt` / `hot_min_gap_sec` | `true` / `10` / `120` | 热同步：距上一条群消息超过 `hot_min_gap_sec` 才拉最近 `hot_cnt` 条 |
| `newhuman.group_sync.cold_enable` / `cold_cnt` / `cold_interval_sec` | `true` / `50` / `600` | 冷同步：每 `cold_interval_sec` 重建一次最近 `cold_cnt` 条的快照 |
| `newhuman.reply_guard.enable` / `echo_action` | `true` / `pass` | 出站回复守卫与回显策略 |
| `newhuman.facts_retention_days` | `30` | 事实账本保留天数（`0` = 不清理） |
| `newhuman.prompts.{base,chat_prefix,postprocess,objective_summary}` | 内置常量 | 全局提示词模板 |
| `newhuman.simulation` | 无 | **没有独立开关**：模拟边界/抽取随每轮 nonce 生效（见 2.12） |

旧配置 `provider_ltm_settings.group_sync_*` 会在加载配置时迁移到 `newhuman.group_sync.*`（迁移补齐全部默认键，包含 `scene_injection`）。

### 2.12 上下文内模拟（人格回放 / 模拟边界 / 发布门）

上下文内模拟把「人格的对话记录 A」当作同一对话窗口里已发生的前文轮次来回放，模型在同一窗口里续写人格台词（下称模拟台词 / simulated line），再由发布门抽取、清洗后才允许发送。

**1）`chat_context_mode` 的两种模式**

| 模式 | 系统提示词 | 对话窗口 | 进入方式 |
|---|---|---|---|
| `memory`（默认） | 只有舞台说明（`render_chat_stage_instruction`：`你在推演的是「<人格名>」。` + `STAGE_INSTRUCTION`）与输出格式（`sim_format_instruction(nonce)`）；不出现人格正文 | A 经 `render_chat_memory_turns(context)` 回放为同窗口轮次，全部带 `_no_save`，不进历史存储 | `NewPersonaManager._with_chat_context_mode` 改写 persona 字典：`prompt` 换成舞台说明、附带 `_chat_memory_turns` 与 `_sim_nonce`（返回副本，不污染缓存快照）；`astrbot/core/astr_agent_runtime/main_agent/persona.py` 在应用人格时 `set_sim_nonce(nonce)`、`event.set_extra("_sim_nonce", nonce)`，并把回放轮次放在 begin-dialogs 之前 |
| `prompt`（旧） | `render_chat_system_prompt`：① 基础模板 + ② 聊天前缀 + A 整段 | 无回放轮次 | 与改造前完全一致 |

`memory` 模式对所有人生效，包括没有 A 行的内置系统默认人格（用空 `PersonaContext` 渲染舞台说明，因此系统提示词形状不依赖 A 是否存在）；读取人格上下文失败时记 warning 并降级为空上下文，不会静默退回 `prompt` 模式。

**2）模拟边界与抽取（`astrbot/core/sim_boundary.py`，纯标准库、宿主无关）**

- 边界格式：`<<<SIM:nonce>>>…<<<END:nonce>>>`（`BOUNDARY_PREFIX`/`BOUNDARY_END_PREFIX`/`BOUNDARY_SUFFIX`，`begin_marker(nonce)`/`end_marker(nonce)`）。
- 每轮 nonce：`new_sim_nonce()`（`secrets.token_hex(4)`），经 ContextVar 传递：`set_sim_nonce`/`get_sim_nonce`/`clear_sim_nonce`；`resolve_sim_nonce(event)` 先读 ContextVar，再从事件 extra `_sim_nonce` 兜底（跨 asyncio 任务时用）。`apply_persona` 入口会先 `set_sim_nonce(None)`，保证不会继承上一轮的 nonce。
- 抽取：`extract_simulated_line(raw, nonce)` 返回 `SimExtraction(ok, text, reason, bounded)`，判定如下：
  1. 空输出 → `ok=False, reason="empty"`；
  2. 找到本轮起止标记 → 取中间文本、去掉包裹引号/空白；空则 `empty`，含元标记（`【舞台说明】`/`【输出格式】`/`【此前确定的人格对话】`）则 `meta_leak`，否则 `ok=True`（`bounded=True`）；
  3. 只有起始标记没有结束标记 → `ok=False, reason="unterminated"`（`bounded=True`）；
  4. 无边界 → 先剥掉任何 nonce 的残留标记（`_ANY_MARKER`），再取最后一个非空段落、去首行引导语、按 `strip_role_prefix` 剥说话人前缀（前缀须 ≤ `ROLE_PREFIX_MAX_CHARS`=8 个字符、不含标点、不在 `NON_ROLE_PREFIXES` 里，`注意：`/`回答：` 之类原样保留），成功则 `ok=True, reason="unbounded", bounded=False`（探针会把它标出来）；
  5. 回退结果含元标记或为空 → `meta_leak` / `empty`。
- `astrbot/core/newhuman/simulation.py` 只是把上述符号从 `astrbot.core.sim_boundary` 转出，并附加 `record_sim_fact(...)` 写 `sim_line` 事实（惰性导入宿主 db，无宿主时安全空操作）。

**3）发布门：`SimulationResponseGuard`**

`astrbot/core/newhuman/response_guard.py::SimulationResponseGuard`（`name="newhuman.simulation"`）是常开的抽取守卫：`is_active` 仅看本轮是否有 nonce（`resolve_sim_nonce(event) is not None`），因此**没有独立配置开关**，`prompt` 模式不产生 nonce 也就不会触发。`process_response` 抽取后先记 `sim_line` 事实，成功则把 `llm_response.completion_text` 替换为抽取后的台词；失败则把 `completion_text` 置空并返回 `blocked=True`、`reason="simulation:<reason>"`，绝不发布线格式或元标记；`role == "err"` 的响应直接放行。`process_tool_call` 对 `send_message_to_user` 工具参数里的文本同样抽取，失败返回 `False` 拦截。注册顺序上 `register_simulation_response_guard()` **先于** `register_persona_response_guard()`，所以回应审查器看到的是抽取后的台词，而不是带边界的原始输出。

**4）场景式注入（`astrbot/builtin_stars/astrbot/group_chat_context.py::GroupChatContext`）**

`group_sync.scene_injection=True` 时，冷/热同步得到的群聊行不再以临时 `TextPart` 文本块追加，而是转成同一对话窗口里的轮次：

- 轮次形态：群友消息 → `user` 轮，内容为 `[HH:MM] 说话人：文本`（无时间戳时省略 `[HH:MM] `，无发言人时用 `群友`）；机器人/人格自己的历史发言 → `assistant` 轮，裸文本；全部带 `_no_save`，不入库。
- 去重：每个 umo 的状态里保存已注入行的 `injected_ids`（`deque(maxlen=SCENE_INJECTED_ID_MAX)`，上限 1000），`_uninjected_rows` 只保留没注入过的行；无 id 的行无法去重，保持注入。
- 合并：`_merge_consecutive_turns` 把连续同 role 的轮次合并成一条（换行拼接纯文本），满足 Zhipu/GLM 等端点的严格交替要求；`_append_scene_turns` 在追加前若 `req.contexts` 末条与场景首条同 role，则合并进末条。
- 状态上限：每个 umo 的同步状态放在 `_UmoStateStore(OrderedDict)`（LRU）里，最多跟踪 `GROUP_SYNC_MAX_TRACKED_UMOS = 512` 个 umo；冷快照行用 `_slim_row`/`_ColdRow` 只保留渲染所需字段。
- `scene_injection=False` 时回到旧路径：行经 `_fit_sync_lines` 裁剪后拼成带表头尾注的临时文本块。

**5）token 预算（`astrbot/core/context_budget.py`）**

字符预算无法约束提示词长度（1 个 CJK 字符≈1 token，英文/代码≈4 字符 1 token），因此统一改用估算 token 预算，且只用标准库：`estimate_tokens(text)`（CJK 字符 1 token，其他按 4 字符 1 token，整数单位 `_UNITS_PER_TOKEN=4` 保证求和精确）、`fit_text_to_tokens(text, max_tokens, *, keep="tail")`、`fit_lines_to_tokens(lines, max_tokens, *, keep="tail")`（整行丢弃最旧行、保留最近行；只剩一行仍超预算时对该行调 `fit_text_to_tokens` 裁剪）。现有两个调用点：群同步行 `GROUP_SYNC_MAX_TOKENS = 1600`（`_fit_sync_lines`；常量 `GROUP_SYNC_MAX_CHARS = 1600 * 4` 保留为字符口径的等价参考值），人格回放 `MAX_MEMORY_TURNS_TOKENS = 1200`（`newhuman/render.py::_fit_memory_turns`，之前先取最后 `MAX_CONTEXT_MESSAGES` 条、单条裁剪到 `MAX_MESSAGE_CHARS`）。

## 3. 动态人格调用时序（简图）

```
用户要求(user requirement)
   │  PersonaForm / PersonaManager → POST /api/v1/personas/{id}/requirements
   ▼
PersonaService.add_persona_requirement
   ▼
NewPersonaManager.append_requirement_with_llm (按 persona 加锁)
   ├─ 调用 creation provider：生成人格回复（append A）
   ├─ 调用 summary provider：生成客观要点（append O）
   └─ 更新 nh_personas / nh_persona_messages / nh_persona_objectives
   ▼
返回人格详情（messages, objectives, rendered_prompt）

聊天消息
   ▼
Pipeline → ProcessStage → AgentRuntime（system prompt = 渲染(A, chat_prefix)）
   ▼
模型产出回复 → postprocess_hook.run_postprocess
   ├─ pass → 发送
   ├─ rewrite → 替换最终文本后发送（只替换 Plain 文本）
   └─ refuse / 审查失败 → 丢弃/替换为默认拒绝文案（fail-closed）
```

## 4. Dashboard 后端架构

- 入口与应用：`astrbot/dashboard/server.py`（`AstrBotDashboard`，基于 Hypercorn 的 ASGI 服务）+ `astrbot/dashboard/api/app.py`（`create_dashboard_asgi_app`）。
- 路由分层：
  - **/api/v1/***：新式 REST API（`astrbot/dashboard/api/*.py` 中的 `router`），通过 `router.py` 聚合；OpenAPI 契约源为 `openspec/openapi-v1.yaml`。
  - **legacy /api/***：兼容旧版 WebUI/插件的路由（`legacy_router`），不进入公开 OpenAPI；逐步只保留兼容用途。
- 响应信封：`astrbot/dashboard/responses.py` 统一 `{status: "ok"|"error", message, data}`；业务错误通过 `ApiError(message, status_code=...)` 返回真实 HTTP 状态码；参数校验错误统一 422 且不回显敏感输入；未捕获异常返回 500 通用文案。
- 鉴权：
  - Web 会话使用 JWT（HS256，携带 `username`、`exp`、`jti`、`token_version`），支持登出后按 jti 撤销；
  - TOTP 二步验证：受保护字段修改（如安全配置）要求二次验证码；
  - API Key：`/api/v1/api-keys` 管理，按 scope 授权；`ScopeDependency` 用于声明路由所需 scope（`effective_scope` 表示实际生效的子 scope），`router.py` 会将其写入 OpenAPI 的 `x-astrbot-scope` 与推导描述；
  - 关键 scope：`bot`、`provider`、`persona`、`im`、`config`（`config:edit_admin`）、`chat`（`chat:admin`）、`data`、`file`、`plugin`（`plugin:install`）、`mcp`（`mcp:exec`）、`skill`、`tool`、`system`（仅 dashboard 会话使用）；
  - `DEMO_MODE` 下全局拦截除登录/登出外的写请求；
  - 敏感凭据脱敏：`redact_provider_secrets` / `restore_provider_secrets` 用于配置和 provider/plugin 配置读取（API Key 请求）；UI 保存时可用掩码原样回写。
- 中间件：`AstrBotDashboard` 负责请求体大小限制、鉴权中间件、限流、静态文件与 WebUI SPA 回退；`api/app.py` 注册异常处理器（`ApiError`、`RequestValidationError`、`ValidationError`、HTTPException、兜底异常）。
- 业务服务层：`astrbot/dashboard/services/*.py` 与 API 路由分离，便于测试与复用（如 `config_service.py` 管配置/提供商/机器人，`persona_service.py` 管人格，`chat_service.py` 管聊天与附件，`plugin_service.py` 管插件等）。

## 5. 前端 WebUI 架构

- 技术栈：Vue 3 `<script setup>` + TypeScript + Vite 6 + Vuetify 3 + Pinia + vue-router + vue-i18n + Monaco/Shiki 等。
- 入口：`dashboard/index.html` → `dashboard/src/main.ts` → `App.vue` / 路由 / 布局（`layouts/full/FullLayout.vue`、`layouts/blank/BlankLayout.vue`）。
- 路由（`dashboard/src/router/MainRoutes.ts`）：登录/初始化（`views/authentication`）、欢迎/仪表盘、扩展（插件/市场/MCP/技能/组件）、平台、提供商、配置、会话管理、**人格（`/persona`）**、数据观测（统计/对话/控制台/Trace）、子代理、Cron、知识库等。
- API 客户端：
  - `src/api/http.ts`：axios 实例、JWT/语言头注入、401/429 处理、`fetchWithAuth`（SSE/插件页/上传）；
  - `src/api/v1.ts`：按领域分组的 API 封装（`providerApi`、`configProfileApi`、`systemConfigApi`、`personaApi`、`chatApi`、`pluginApi`、`knowledgeApi`、`statsApi`、`updatesApi`…），调用生成的 OpenAPI SDK；
  - `src/api/generated/openapi-v1/`：由 `@hey-api/openapi-ts` 从 `openspec/openapi-v1.yaml` 生成（`pnpm run generate:api`）。
- 状态与组合式：`stores/auth.ts`、`stores/personaStore.ts`、`composables/useMessages.ts`、`useProviderSources.ts`、`useSessions.ts` 等。
- UI 组件：`components/shared/`（Logo、PersonaForm、PersonaSelector、错误提示等）、`components/chat/`（聊天与流式渲染）、`components/provider/`（提供商与模型面板）、`components/extension/`、`components/config/` 等。
- 品牌与本地化：`brand/` 为品牌源（`BRAND.md`、logo/favicon/wordmark/banner），WebUI 通过 `dashboard/public/logo.svg`、`favicon.svg` 与 `ChatUILogo.vue` 等使用；四语 locale 位于 `src/i18n/locales/{zh-CN,en-US,ja-JP,ru-RU}`，模块键（config-metadata 等）随配置元数据同步。

## 6. Android 管理器

- **Tauri 版（`manager/src-tauri`）**：使用系统 WebView（不打包 Chromium），`rust-embed` 将构建后的 `dashboard/dist` 嵌入 Rust 库；启动后在 `127.0.0.1` 上取首个空闲端口（18845–18945）启动本地 axum 服务，提供静态资源、设置页与反向代理：`/api`、SSE、WebSocket 转发到用户在 APP 内手动填写的 AstrBot 服务端地址（保存在应用配置目录 `manager.json`）。首页右下角 ⚙ 可随时修改地址。
- **Lite 版（`manager/lite-android`）**：纯 Java 原生 Activity，无 WebView；仅保存/复制用户输入的服务器地址，并调用系统浏览器打开管理界面；APK 极小、内存占用低。
- CI：`.github/workflows/android-manager.yml` 构建两个 APK 并校验 WebView APK 内嵌 `index.html` 与 native 库；产物作为 workflow artifacts 提供。

## 7. 架构约束与兼容性

- **包名兼容**：Python 包与插件导入路径保持 `astrbot.*`（`astrbot.api` 稳定导出），以便上游插件与工具链继续工作；对外产品名、CLI 显示名、Dashboard 品牌与配置分发名为 `AstraHumanity`。
- **配置兼容**：`data/cmd_config.json` 与 `CONFIG_METADATA_2` 的结构保持上游兼容，新功能以 `newhuman.*` 等顶层命名空间扩展；旧配置通过 `migrate_config_on_load` 自动补齐。
- **API 兼容**：`/api/v1` 为新契约；legacy `/api/*` 保留兼容路由（不进入公开 OpenAPI）。公开 OpenAPI 只包含 `PUBLIC_OPEN_API_SCOPES` 允许的路径，并经过 `docs/scripts/update_openapi_json.py` 生成。
- **人格兼容**：`astrbot/core/persona_mgr.py` 保持上游静态实现，作为 `legacy` 后端可用；默认 `persona_backend=newhuman` 通过 `persona_backends` 注册表创建动态后端。旧人格数据由 `newhuman` 迁移流程导入（`nh_meta` 记录迁移标记）。

## 8. 相关文档

- 工程与开发：`ENGINEERING.md`
- 动态人格层：`NEWHUMAN.md`
- 变更记录：`CHANGELOG.md`
- 品牌规范：`brand/BRAND.md`
- API 契约：`openspec/openapi-v1.yaml`、`docs/public/openapi.json`、`docs/zh/dev/openapi-scopes.md`
- 端口与部署备注：`docs/PORTS.md`
