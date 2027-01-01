# Changelog

本文件记录 AstraHumanity 自 2026-12-19 起的变更（基线为 AstrBot v4.30.5 / `83886cf` 加 NewHuman 动态人格层）。
按日期与主题分节，条目一行一条；括号内为合并 PR 编号，未标编号的条目来自当时的直推提交。
最近一节（#19–#24）的合并提交日期为 2027-01-02，内容截至 2027-01-01 的 main（`c8bfd41`）。

## 2027-01-01 — 上下文内模拟 Part 1 与五批修复（#19–#24）

### Added

- 上下文内模拟 Part 1（#19）：`newhuman.chat_context_mode` 默认 `memory`，人格对话记录 A 以 `_no_save` 前文轮次回放，系统提示词只保留舞台说明 + 输出格式（`render_chat_stage_instruction` / `render_chat_memory_turns`）；`prompt` 模式保留旧的 ①+②+A 渲染。
- 模拟台词边界与抽取：`astrbot/core/sim_boundary.py` 的 `<<<SIM:nonce>>>…<<<END:nonce>>>`、每轮 nonce（ContextVar + 事件 extra 兜底 `resolve_sim_nonce`）、`extract_simulated_line` 的 ok/unbounded/empty/meta_leak/unterminated 判定（#19）。
- 常开抽取守卫 `SimulationResponseGuard`（`newhuman/response_guard.py`）：先于人格审查守卫运行，抽取成功即清洗输出，抽取失败则拦截发布（fail-closed）；`newhuman/simulation.py::record_sim_fact` 写入 `sim_line` 事实（#19）。
- 场景式群聊注入 `newhuman.group_sync.scene_injection`：群聊行转为同窗口轮次（群友 `[HH:MM] 说话人：文本` 为 user 轮、机器人裸文本为 assistant 轮，均带 `_no_save`）（#19）。
- token 预算模块 `astrbot/core/context_budget.py`（`estimate_tokens` / `fit_text_to_tokens` / `fit_lines_to_tokens`，`keep="tail"` 默认）；群同步行 1600 token、人格回放 1200 token 上限（#23）。

### Changed

- `chat_context_mode=memory` 对所有人生效，包括无 A 行的系统默认人格；读取人格上下文失败时降级为空上下文并告警，不退回 `prompt` 模式（#20）。
- 配置迁移补齐 `group_sync` 下全部默认键（含 `scene_injection`）（#19 后续修复）。

### Fixed

- 批1（#20，模拟层）：收紧说话人前缀剥离与无边界回退，失败原因更清晰；场景注入按行 id 去重，并合并连续同 role 轮次。
- 批2（#21，安全 P0）：群管理权限在私聊中 fail-closed（仅全局管理员经 `SHARED_GROUP_ADMIN` 放行）；Telegram 群聊流式分片状态机在超过 `MAX_MESSAGE_LENGTH` 时只发增量；管理器未写 scheme 时默认补 `https://`，Android 仅在回环地址放开明文。
- 批3（#22，存储与工具）：备份导入分块流式解压附件并加大小上限，导出时校验附件 checksum；MCP 配置不再共享默认单例对象；`query_persona_data` 读取真实人格上下文并补齐测试。
- 批4（#23，内存与预算）：群同步按 umo 状态改为 LRU 上限 512，冷快照行精简（`_slim_row` / `_ColdRow`）；回复守卫探针任务持有强引用，长回复中的重复句折叠；字符预算替换为 token 预算。
- 批5（#24，观测层）：`plugin_handler` 探针解包被包装的 handler 并采样成功调用；`/api/v1/stats/usage-overview` 登记进 OpenAPI 契约并补错误边界测试；overview 热点查询列建索引；`sim_line` 探针进入 overview 与 Dashboard。

## 2027-01-01 — L0–L6 分层与可观测性（#2–#18）

### Added

- L0 事实账本：`fact_events` 表（ts/kind/stage/umo/platform_id/session_id/message_type/action/reason/trust/trace_id/payload）+ `astrbot/core/fact_ledger.py`，记录 `gateway_inbound` / `gateway_outbound` / `reply_guard` / `trust`（#2）。
- 事实账本保留期：`newhuman.facts_retention_days`（默认 30，0 = 不清理）、`cleanup_old_facts`、6 小时周期钩子（不登记进 `curr_tasks`，启动不等待循环）（#15）。
- L1 身份层：`split_umo` / `platform_id_of` / `umo_belongs_to_platform` 成为全仓统一的 UMO 解析（#3）。
- L2 渲染层：`astrbot/core/message/render.py`（`chain_to_parts` / `parts_to_text` / `describe_chain` / `render_history_row`），历史入库、群同步与审查上下文共用（#4）。
- L3 配置命名空间：`newhuman.chat_context_mode`、`newhuman.group_sync.*`（含 `scene_injection`）、`newhuman.reply_guard.*`、`newhuman.simulation`（无独立开关，靠 nonce）进入配置与元数据（#5）。
- L4 读模型：`astrbot/core/group_transcript.py::GroupTranscript`（`recent` / `window` / `lines`）（#6）。
- L5 策略层：回复守卫决策 `pass` / `collapse` / `drop`，带 `reason`、`source`、`dropped`；`echo_action` 默认 `pass`（只观察记录），`drop` 需显式配置（#7）。
- L6 观测层：`stat_service.get_usage_overview`（`/api/v1/stats/usage-overview`，已入 openspec），`probes` 块含 `tool_call` / `cron_run` / `kb_retrieval` / `sim_line` / `gateway`，`reply_guard` 块改读事实表（#8、#13）。
- 探针：`tool_call` 与 `cron_run`（#11）、`kb_retrieval`（#12）、`plugin_handler`（#17）。
- 旧配置迁移：`provider_ltm_settings.group_sync_*` 迁移到 `newhuman.group_sync.*`（#16）。
- Dashboard：首页探针活动面板（#14）、首页守卫面板（#9）；overview 聚合单测（#10）、趋势分桶断言去抖（#18）。

### Changed

- 回复守卫探针由纯日志改为「事实行 + 小时计数 `reply_guard_stats`」双写，聚合以事实表为准、旧计数表仅兜底（`source="counter"`）。
- 群聊热/冷快照统一经 `GroupTranscript` 读取同一份历史行。

### Fixed

- L2：审查上下文的文本摊平逻辑留在人格层内，宿主不再依赖 `newhuman` 内部实现（#4）。
- L5：未知 `echo_action` 回退 `pass`；`pass` 决策保留 flags 作为 `reason`（#7）。
- L0：`gateway_outbound` 的组件类型按枚举值序列化（#2）。

## 2026-12-31 — 群聊同步、回复守卫与平台加固

### Added

- 群聊上下文同步：冷同步每 10 分钟重建最近 50 条快照，热同步每请求拉最近 10 条并设 2 分钟连续性门槛（`newhuman.group_sync.*`）。
- 统计：`/api/v1/stats/overview` 聚合与首页用量面板；回复守卫探针落表并在 overview 展示。
- 人格层：移除外部长期记忆，审查器获得独立「审查上下文」，新增只读工具 `query_persona_data`（仅私聊可用）；回复去重与回显修复。
- 审查器失败策略可配置（`newhuman.postprocess.on_error` = `pass` / `refuse`）。

### Changed

- 出站回复守卫改为常开，并输出结构化探针；热同步排除触发本轮的当前消息。
- 人格创建改为原子操作并新增「已存在」错误类型与 schema 版本账本。

### Fixed

- Telegram 群聊流式超过 4096 字符时不再重发全文（后续在 #21 收敛为分片状态机）。
- 备份导出拒绝校验和被剥离的归档；附件删除限制在 attachments 目录内。
- MCP 配置原子写并深拷贝默认值、校验 URL scheme；知识库稀疏检索按库隔离失败。
- 默认配置加载失败时不再清空 provider 引用；损坏的子代理记录改为隔离而非中断服务启动；压缩器 `finally` 不再抛出掩盖原始异常。
- 前端：撤销 JWT 后再清 token、错误信封按失败处理、文件夹子项空值防护。

## 2026-12-26–29 — CI 质量门、命令与平台修复

### Added

- CI：`full-verification.yml` 完整域验证（unit + dashboard），随后拆为分层测试团队矩阵（unit+persona、功能组合矩阵、平台契约、插件/技能、多模态/提供商、lint、前端测试）并加合并门 `gate`。
- ruff lint/format 与 coverage 门（`--cov-fail-under=15`）；镜像推送前校验（验完再 push）与回滚 runbook 文档。
- 内置命令 `/version`、`/status`；`/help` 增加版本、版权与许可证信息；平台 bot 增加真实能力探针。

### Fixed

- QQ 官方默认流式路径不再提前消费生成器；WebChat 改为缓冲整条回复，不参与分段发送。
- Telegram 媒体群启动调度器；分段审查能看到前序分段与风格拒绝的修复重写。
- 测试：QQ 流式节流与断流测试注入时钟使其确定化；权限与多模态矩阵夹具修正；全仓 ruff 格式化。

## 2026-12-20–21 — 新人格层加固、配置整合与品牌

### Added

- P6：原生设置整合（场景模型、超时、提示词进配置 schema；每人格提示词覆盖；导入导出 v2 含 A/O；默认人格徽标；模型场景 usage）。
- P7：会话覆盖继承、提示词热重载、竞态保护、跨配置档案模板隔离。
- 品牌资产 P1–P7：品牌模块与测试、logo/wordmark/favicon/banner + `BRAND.md`、Dashboard 品牌面、各语言 README 页眉、包元数据与 CLI 帮助横幅、归属声明与 NEWHUMAN 品牌段。
- 镜像：多阶段 CI 构建（内嵌 dashboard 构建产物与 Python 依赖），容器内置 Chromium/ChromeDriver 并使用 zstd-9 分层压缩；端口备注文档。

### Fixed

- 人格创建对话端到端、审查分段与重试、重写保留非文本消息链、`send_message_to_user` 文本审查。
- 审查 fail-closed 覆盖所有投递路径（err 候选旁路、拒绝文案常量、重写长度上限）。
- 空客观要点直接放行、客观要点类型/长度守卫、按人格加锁的轮次追加以防并发。
- 插件依赖持久化到数据卷；旧数据库人格方法路由；清理 reasoning extra。

## 2026-12-19 — 基线、动态人格层 P1–P5 与品牌 P1–P7

### Added

- 基线：AstrBot v4.30.5（`83886cf`）+ NewHuman 人格治理层，产品名 AstraHumanity。
- 动态人格层核心：人格上下文 A（`nh_persona_messages`）+ 客观要点 O（`nh_persona_objectives`）+ 三段静态模板（① 创建/扮演基础、② 聊天前缀、③ 审查）。
- P1 SQLite 存储（`nh_*` 表）与测试、CI；P2 `NewPersonaManager` 兼容层并接入 `core_lifecycle`；P3 回复后处理钩子（pass/rewrite/refuse）；P4 人格创建对话轮次（回复 + 要点摘要）；P5 文档与旧原型插件清理。
- `NEWHUMAN.md` 动态人格层说明；品牌资产与 `brand/BRAND.md` 规范。

### Changed

- 品牌 P2–P7：Dashboard 标题/侧栏/登录页/语言包品牌化，favicon 与聊天 Logo 换成 AstraHumanity 标记；CI 路径扩展至 `persona_mgr` / `NEWHUMAN.md`。
