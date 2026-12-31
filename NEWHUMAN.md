# AstraHumanity — NewHuman dynamic persona layer on AstrBot

Fork of AstrBot (upstream https://github.com/AstrBotDevs/AstrBot, base commit
`83886cf`, v4.30.5, license **AGPL-3.0-or-later**). NewHuman additions are
AGPL-3.0-or-later too (`LICENSE-NewHuman.md`, `NOTICE-NewHuman.md`).

The only thing replaced is AstrBot's **persona layer**: a persona used to be a
static prompt string (`personas` table); it is now a **conversation context**
plus objective notes, rendered through three static prompt templates.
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
* **Role-play (group/private chat)**: `resolve_selected_persona` → persona dict
  whose `prompt` is `chat_system_prompt` (①+②+A), injected by `apply_persona`
  as usual; the per-turn chat context is discarded after the round.
* **Post-processing** (opt-in, **disabled by default**): when
  `newhuman.postprocess.enable` is turned on, after plugin
  `OnLLMResponseEvent` hooks `MainAgentHooks.on_llm_response` calls
  `postprocess_agent_response` → LLM ③ + O + candidate → `pass` (send as-is) /
  `rewrite` (send cleaned text) / `refuse` (send nothing) → written back onto
  `llm_response.completion_text`. Disabled by default so persona objectives never
  block normal platform/group replies; config migration v7 switches older
  installs off once.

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

## Code map (`astrbot/core/newhuman/`)

| Module | Role |
|---|---|
| `prompts.py` | three static prompt templates + objective-summary prompt |
| `models.py` | `PersonaContext` (A + O), `PersonaMessage`, `PersonaObjective` |
| `render.py` | creation / chat / post-process prompts; objective-summary prompt |
| `service.py` | `PersonaContextService` — CRUD, `append_requirement`, rendering |
| `sqlite_store.py` | `SQLitePersonaStore` over `nh_*` tables in `data_v4.db` |
| `manager.py` | `NewPersonaManager` — legacy `PersonaManager` API over the new layer |
| `backend.py` | `build_newhuman_persona_manager` — backend factory registered in `astrbot/core/persona_backends.py` (selected by config `persona_backend`) |
| `response_guard.py` | registers the opt-in response reviewer with `astrbot/core/astr_agent_runtime/response_guard.py` |
| `postprocess.py` | decision parser (`pass` / `rewrite` / `refuse`) |
| `postprocess_hook.py` | post-processor wiring called from `MainAgentHooks.on_llm_response` |
| `conversation.py` | persona-creation round: reply + objective note + persist |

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

Run the layer's tests: `python -m pytest tests/newhuman -q` (CI:
`.github/workflows/astra-humanity.yml`).

## Brand

Name: **AstraHumanity** · licence: AGPL-3.0-or-later · repo: https://github.com/yingo-server/AstraHumanity

Assets and usage rules live in `brand/` (`logo.svg`, `wordmark.svg`, `favicon.svg`, `banner.svg`, `BRAND.md`); tokens (name, tagline, palette, locale titles) live in `astrbot/core/newhuman/brand.py`. See `NOTICE-NewHuman.md` for upstream attribution.
