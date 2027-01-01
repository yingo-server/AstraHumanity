# AstraHumanity — NewHuman dynamic persona layer on AstrBot

Fork of AstrBot (upstream https://github.com/AstrBotDevs/AstrBot, base commit
`83886cf`, v4.30.5, license **AGPL-3.0-or-later**). NewHuman additions are
AGPL-3.0-or-later too (`LICENSE-NewHuman.md`, `NOTICE-NewHuman.md`).

The only thing replaced is AstrBot's **persona layer**: a persona used to be a
static prompt string (`personas` table); it is now a **conversation context**
plus objective notes, rendered through static prompt templates. In chat, the
default `memory` mode (`newhuman.chat_context_mode`) maps A onto prior turns of
the same window — the system prompt keeps only the stage instruction and the
output format — while `prompt` mode keeps the old whole-persona rendering
(①+②+A); see "Chat context mode" below.
Everything else (platform adapters, LLM providers, pipeline, plugins, WebUI,
cron, KB) stays AstrBot's.

## Dynamic persona model

| Concept | Meaning | Storage |
|---|---|---|
| **A — persona context** | The conversation the operator has *with* the persona to shape it (requirements + persona replies). Written while shaping; **read-only** during role-play. | `nh_persona_messages` |
| **O — objective notes** | One short third-person statement per requirement round. Never in A; fed to the post-processor as review criteria. | `nh_persona_objectives` |
| **Templates ① ② ③** | ① creation/role-play base (“this is persona role-play & creation”), ② chat prefix (“this is a test of your persona …”), ③ post-processor (third-person review & clean). Global defaults, per-persona override. | `nh_personas.base_prompt / chat_prefix_prompt / postprocess_prompt` |

All tables live in AstrBot's own SQLite file (`data/data_v4.db`), created on
first use (`CREATE TABLE IF NOT EXISTS`).

### Two contexts per session, nothing injected from outside

Every session has exactly two contexts and no external long-term memory:

* **Main context** — AstrBot's normal conversation history used to generate the reply.
* **Review context** — built per turn from the recent turns of the main context
  and given only to the reviewer (and to the repair rewrite), so review and
  rewrite never judge a reply blindly. Its prompt section is `【审查上下文】`.

Plugin-injected `【长期记忆】` blocks are always dropped before the model call:
there is no setting to re-enable them. When the agent needs stored persona
data on demand it calls the read-only tool `query_persona_data`
(`kind=objectives|dialogue`, optional `keyword`/`limit`) instead.

### Flows

* **Persona creation / editing (WebUI)**: operator talks to the persona →
  each round the persona replies (chat prompt) and the model summarizes the
  requirement into one objective note O → A and O are persisted.
* **Role-play (group/private chat)**: `resolve_selected_persona` →
  `NewPersonaManager._with_chat_context_mode` rewrites the persona dict per
  `newhuman.chat_context_mode`: in `memory` (default) `prompt` is only the
  stage instruction plus the simulated-line output format, and A comes back as
  `_chat_memory_turns` replayed as prior turns by `apply_persona`
  (`astrbot/core/astr_agent_runtime/main_agent/persona.py`); in `prompt` it is
  the legacy `chat_system_prompt` (①+②+A) injected by `apply_persona` as
  before. In both modes the per-turn chat context is discarded after the
  round, and the replayed A turns carry `_no_save` so they never enter stored
  history.
* **Post-processing** (opt-in, **disabled by default**): when
  `newhuman.postprocess.enable` is turned on, after plugin
  `OnLLMResponseEvent` hooks `MainAgentHooks.on_llm_response` calls
  `postprocess_agent_response` → LLM ③ + O + candidate → `pass` (send as-is) /
  `rewrite` (send cleaned text) / `refuse` (send nothing) → written back onto
  `llm_response.completion_text`. Disabled by default so persona objectives never
  block normal platform/group replies; config migration v7 switches older
  installs off once.

## Chat context mode (`newhuman.chat_context_mode`)

| Value | System prompt | Conversation window | Notes |
|---|---|---|---|
| `memory` (default) | Stage instruction only: `render_chat_stage_instruction` (`你在推演的是「<persona>」。` + `STAGE_INSTRUCTION`) plus the output-format instruction `sim_format_instruction(nonce)`. The persona body never appears here. | A replayed as prior turns by `render_chat_memory_turns` — every turn flagged `_no_save` so it stays out of stored history, placed ahead of begin-dialogs by `apply_persona`. | Applies to every persona, including the built-in system default with no A row (stage instruction rendered from an empty `PersonaContext`); a store failure logs a warning and degrades to an empty context rather than falling back to `prompt` mode. |
| `prompt` (legacy) | `render_chat_system_prompt` — ① base + ② chat prefix + the whole of A. | No replayed turns. | Previous behaviour, unchanged. |

`_with_chat_context_mode` returns a copy (cached persona snapshots are not
mutated) and attaches `_chat_memory_turns` and the per-turn `_sim_nonce`.
Because `prompt` mode produces no nonce, nothing in the simulated-line path
below is active under it.

## Simulated line: boundary and publish gate

A **simulated line** is the candidate utterance the persona produces inside the
shared chat window; it is not a reply until it has been extracted through a
per-turn boundary and stripped of that boundary.

* **Boundary** (`astrbot/core/sim_boundary.py`, stdlib only, host-neutral):
  `<<<SIM:nonce>>>…<<<END:nonce>>>`. `new_sim_nonce()` makes the per-turn
  nonce (`secrets.token_hex(4)`); `set_sim_nonce` / `get_sim_nonce` /
  `clear_sim_nonce` hold it in a `ContextVar`, and `resolve_sim_nonce(event)`
  reads the ContextVar first and falls back to the event extra `_sim_nonce`
  (needed when extraction runs in another task). `apply_persona` clears the
  nonce at entry and binds this turn's nonce, so a turn never inherits the
  previous one. `sim_format_instruction(nonce)` is what the system prompt
  shows the model.
* **Extraction** — `extract_simulated_line(raw, nonce)` returns
  `SimExtraction(ok, text, reason, bounded)`:
  1. empty output → `empty`;
  2. text between this turn's markers → stripped; empty → `empty`, contains a
     meta marker (`【舞台说明】`, `【输出格式】`, `【此前确定的人格对话】`) →
     `meta_leak`, otherwise `ok=True` with `bounded=True`;
  3. opening marker but no closing marker → `unterminated`;
  4. no boundary → any stray marker of any nonce is removed, the last
     non-empty paragraph is taken, leading colon-ended guidance lines are
     dropped, and a speaker prefix is stripped by `strip_role_prefix` (prefix
     must be ≤ `ROLE_PREFIX_MAX_CHARS` = 8 chars, punctuation-free and not in
     `NON_ROLE_PREFIXES`, so `注意：…` stays intact) → `ok=True` with
     `reason="unbounded"`, `bounded=False`;
  5. fallback result that is meta-leaking or empty → `meta_leak` / `empty`.
* **Publish gate** — `newhuman/response_guard.py::SimulationResponseGuard`
  (`name="newhuman.simulation"`), registered always-on but active only while
  the turn carries a nonce (`resolve_sim_nonce(event) is not None`). It runs
  **before** `PersonaResponseGuard`, so the reviewer judges the extracted line
  rather than the wire format. `process_response` extracts the line, records a
  `sim_line` fact via `newhuman/simulation.py::record_sim_fact` (action
  `ok`/`fail`, reason `unbounded`/`empty`/`meta_leak`/`unterminated`, payload
  `bounded`/`raw_chars`), replaces `completion_text` with the extracted text,
  or on failure blanks it and blocks with `reason="simulation:<reason>"`
  (fail-closed). `role == "err"` responses pass through. `process_tool_call`
  applies the same extraction to `send_message_to_user` message texts and
  returns `False` to block when extraction fails.
* **No dedicated switch**: `newhuman.simulation` does not exist in config —
  the path is driven by the nonce alone.

## Group sync (`newhuman.group_sync`)

Group context lives in the builtin `astrbot` star
(`astrbot/builtin_stars/astrbot/group_chat_context.py`, `GroupChatContext`) and
reads its policy from the `newhuman.group_sync` namespace. Settings:

| Key | Default | Effect |
|---|---|---|
| `enable` | `true` | Master switch for group context sync. |
| `scene_injection` | `true` | Inject synced group rows as **turns of the same window** instead of a text block (see below). |
| `hot_enable` / `hot_cnt` / `hot_min_gap_sec` | `true` / `10` / `120` | Hot sync: only when the idle gap since the previous group message exceeds `hot_min_gap_sec`, pull the last `hot_cnt` rows (the message that triggered the turn is excluded). |
| `cold_enable` / `cold_cnt` / `cold_interval_sec` | `true` / `50` / `600` | Cold sync: rebuild a snapshot of the last `cold_cnt` rows every `cold_interval_sec`; when a cold snapshot is injected the hot block is skipped for that request. |

Scene-style injection (`scene_injection=True`):

* Each group row becomes a `user` turn `[HH:MM] speaker：text` (stamp omitted
  when missing, speaker falls back to `群友`); the bot's own past messages
  become `assistant` turns with bare text. All carry `_no_save`.
* Rows already injected for that umo are skipped: each umo state holds an
  `injected_ids` `deque(maxlen=1000)` and `_uninjected_rows` keeps only rows
  whose id is not in it (id-less rows cannot be deduplicated and are kept).
* Runs of same-role turns are merged first (`_merge_consecutive_turns`), and
  when the tail of `req.contexts` shares the role of the leading scene turn,
  `_append_scene_turns` merges into that tail entry so the list stays strictly
  alternating.
* Per-umo state lives in `_UmoStateStore(OrderedDict)`, an LRU capped at
  `GROUP_SYNC_MAX_TRACKED_UMOS = 512` origins; cold snapshot rows are slimmed
  (`_slim_row` / `_ColdRow`) to the fields rendering needs.
* With `scene_injection=False` the old path applies: rows are rendered with
  `render_history_row`, fitted by `_fit_sync_lines`, and appended as a
  temporary `TextPart` block.

Token budget (shared `astrbot/core/context_budget.py`, stdlib only):
`estimate_tokens` (1 token per CJK character, ~4 chars per token otherwise),
`fit_text_to_tokens`, `fit_lines_to_tokens` (drop whole oldest lines, keep
`keep="tail"`). Group sync lines are bounded to `GROUP_SYNC_MAX_TOKENS = 1600`;
the replayed persona memory turns to `MAX_MEMORY_TURNS_TOKENS = 1200`
(`newhuman/render.py::_fit_memory_turns`, after taking the last
`MAX_CONTEXT_MESSAGES` messages clipped to `MAX_MESSAGE_CHARS`).

## Reply guard policy

The outbound reply guard (`astrbot/core/pipeline/reply_guard.py`, wired in
`ResultDecorateStage`) is deterministic and always on; its policy lives in
`newhuman.reply_guard`:

* `newhuman.reply_guard.enable` (default `true`).
* `newhuman.reply_guard.echo_action` (default `pass`; the alternative is
  `drop`): `pass` only observes and records an echo of the user message,
  `drop` withholds it. Unknown values fall back to `pass`.

`apply_reply_guard(event, result, *, echo_action="pass")` returns a decision
dict (`action`, `reason`, `source`, `dropped`, `flags`, `fingerprint`,
`length`): an empty reply always drops (`rule:empty_drop`); an echo drops only
under `echo_action="drop"` (`rule:echo_drop`); repeated sentences collapse to
one (`collapse_repeated_text`, `rule:dup_collapse` — sentence dedupe applies at
any reply length, the whole-reply duplication check only looks at a fixed tail
window); otherwise it passes (`rule:pass`). The decision is persisted as a
`reply_guard` fact row and an hourly `reply_guard_stats` counter by
`schedule_reply_guard_probe` (fire-and-forget, strong task references kept in
`_REPLY_GUARD_PROBE_TASKS`).

## Configuration (WebUI)

The dynamic persona layer is configured like any native AstrBot feature in
**设置 → AI 与人格 / 人格** (Settings → AI & Persona / Persona):

* **AI → 人格场景模型**: `newhuman.creation.provider_id` (persona-creation chat),
  `newhuman.summary.provider_id` (objective summary), and
  `newhuman.postprocess.provider_id` (reviewer). Empty = follow the chat model.
  Timeouts, retries, segment limits and the post-processor enable switch live in
  the same group.
* **Reviewer failure policy** (native setting): `newhuman.postprocess.on_error` = `pass` (default; reviewer timeout/error sends the reply unchanged) or `refuse` (strict fail-closed). 
* **Global prompts**: `newhuman.prompts.{base,chat_prefix,postprocess,objective_summary}`;
  each persona can override `chat_prefix_prompt` / `postprocess_prompt` in its form.
* **Default persona**: set from the persona card menu ("设为默认") or
  `agent.config.persona.persona_id`; per-session overrides use
  `agent.config.persona.persona_id` (empty = inherit, `[%None]` = explicit none).
* **Import / export**: v2 JSON includes conversation history (A), objective notes
  (O) and prompt overrides; older three-field files remain importable.
* **Model usage**: the provider page shows which scenes use a model and warns
  before deleting a referenced model.
* **Context mode / simulation / group sync / reply guard**: `newhuman.chat_context_mode`
  (`memory` default / `prompt`), `newhuman.group_sync.*` (incl. `scene_injection`),
  `newhuman.reply_guard.{enable,echo_action}`, and `newhuman.facts_retention_days`
  (default 30, `0` = keep forever) live in the same `newhuman` namespace in
  `data/cmd_config.json` and in the settings page metadata
  (`astrbot/core/config/default.py`). Legacy `provider_ltm_settings.group_sync_*`
  keys migrate into `newhuman.group_sync.*` on load.

## Code map (`astrbot/core/newhuman/`)

| Module | Role |
|---|---|
| `prompts.py` | three static prompt templates + objective-summary prompt |
| `models.py` | `PersonaContext` (A + O), `PersonaMessage`, `PersonaObjective` |
| `render.py` | creation / chat / post-process prompts; objective-summary prompt; `render_chat_stage_instruction` + `render_chat_memory_turns` (memory mode); `MAX_MEMORY_TURNS_TOKENS` |
| `service.py` | `PersonaContextService` — CRUD, `append_requirement`, rendering |
| `sqlite_store.py` | `SQLitePersonaStore` over `nh_*` tables in `data_v4.db` |
| `manager.py` | `NewPersonaManager` — legacy `PersonaManager` API over the new layer; `_chat_context_mode` / `_with_chat_context_mode` |
| `settings.py` | reads the `newhuman` config namespace (incl. `chat_context_mode`, `group_sync`, `reply_guard`, `facts_retention_days`) |
| `backend.py` | `build_newhuman_persona_manager` — backend factory registered in `astrbot/core/persona_backends.py` (selected by config `persona_backend`) |
| `response_guard.py` | registers `SimulationResponseGuard` (`newhuman.simulation`, always on while the turn has a nonce) ahead of the opt-in `PersonaResponseGuard` with `astrbot/core/astr_agent_runtime/response_guard.py` |
| `simulation.py` | re-exports the boundary/extraction primitives from `astrbot.core.sim_boundary`; `record_sim_fact` writes the `sim_line` fact |
| `postprocess.py` | decision parser (`pass` / `rewrite` / `refuse`) |
| `postprocess_hook.py` | post-processor wiring called from `MainAgentHooks.on_llm_response` |
| `conversation.py` | persona-creation round: reply + objective note + persist |

Host modules the layer builds on (outside `newhuman/`):
`astrbot/core/sim_boundary.py` (boundary format, per-turn nonce,
`extract_simulated_line`), `astrbot/core/context_budget.py` (token estimates
and tail-keeping budgets), `astrbot/core/message/render.py` (chain / parts /
text rendering), `astrbot/core/group_transcript.py` (`GroupTranscript`),
`astrbot/core/platform/message_session.py` (`split_umo` / `platform_id_of`),
`astrbot/core/fact_ledger.py` (`fact_events` ledger),
`astrbot/builtin_stars/astrbot/group_chat_context.py` (`GroupChatContext`).

`astrbot/core/persona_mgr.py` is the upstream static persona manager, used when
`persona_backend` is set to `legacy`. `core_lifecycle` only calls the
`persona_backends.create_persona_manager()` factory; host hooks and the agent
runner call the generic `astr_agent_runtime.response_guard` extension point and
do not import `newhuman` directly.

## Phase log

* **P1** — SQLite store (`nh_*`) in `data_v4.db`, tests, CI workflow.
* **P2** — `NewPersonaManager` compatibility layer + `core_lifecycle` wiring.
* **P3** — post-processor hook (pass/rewrite/refuse) after `OnLLMResponseEvent`.
* **P4** — persona-creation conversation round (LLM reply + objective note O).
* **P5** — docs, cleanup of the prototype plugin, legacy note.
* **P6** — native settings integration: scenario models/timeouts/prompts in the
  config schema, per-persona prompt overrides, import/export v2 with A/O,
  default-persona badge, provider scene usage.
* **P7** — native integration hardening: session-override inheritance, prompt
  hot reload, race guards, template isolation across config profiles.
* **P8** — post-processor is opt-in (default off, migration v7); QQ group @
  resolves the real bot mention id for wake checks.
* **P9** — layered foundations: fact ledger L0 with retention
  (`newhuman.facts_retention_days`, PR #15), UMO identity L1 (#3), message
  rendering L2 (#4), `newhuman.*` config namespaces L3 (#5, legacy
  `provider_ltm_settings` migration #16), `GroupTranscript` L4 (#6), reply guard
  policy L5 (#7), observability L6 + probes (#8, #11–#14, #17).
* **P10** — in-context simulation Part 1 (PR #19): `chat_context_mode=memory`
  replays A as prior turns, simulated-line boundary/extraction with the
  always-on `SimulationResponseGuard`, scene-style group injection; hardening
  batches 1–5 (PR #20–#24) cover the simulated-line fallback, scene dedupe,
  memory mode for every persona, security P0s, token budgets and the
  `plugin_handler` / `sim_line` probes.

Run the layer's tests: `python -m pytest tests/newhuman -q` (CI:
`.github/workflows/astra-humanity.yml`; the full matrix incl. unit tests and
coverage gate runs in `.github/workflows/full-verification.yml`).

## Brand

Name: **AstraHumanity** · licence: AGPL-3.0-or-later · repo: https://github.com/yingo-server/AstraHumanity

Assets and usage rules live in `brand/` (`logo.svg`, `wordmark.svg`, `favicon.svg`, `banner.svg`, `BRAND.md`); tokens (name, tagline, palette, locale titles) live in `astrbot/core/newhuman/brand.py`. See `NOTICE-NewHuman.md` for upstream attribution.
