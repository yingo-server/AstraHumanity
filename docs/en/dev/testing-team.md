# Testing Team and Quality Gates

This repository uses a layered testing-team model. Every merge and release must pass the corresponding gates.

## Teams and responsibilities

| Team | Scope | Tests | Gate |
| --- | --- | --- | --- |
| Persona governance | `astrbot/core/newhuman`, response guards, persona Dashboard services, post-processor | `tests/newhuman/**` | Required on every PR/push |
| Platform message transport | QQ Official (WebSocket/Webhook), WebChat, Telegram, WeCom, wake/send pipeline | `tests/unit/test_*platform*`, `tests/test_qqofficial*`, `tests/test_telegram*`, `tests/test_webchat*` | Required on every PR/push |
| Plugins and skills | plugin load/unload/reload, command management, service contracts, skills, permissions | `tests/test_plugin_manager.py`, `tests/unit/test_command_*`, `tests/test_skill_manager*` | Required on every PR/push |
| Multimodal and providers | image/audio/file handling, tool image cache, provider adapters | `tests/test_*source*`, `tests/unit/test_*provider*`, `tests/test_tool_loop_agent_runner.py` | Required on every PR/push |
| Functional combination matrix | platform x conversation type x streaming x segmentation x postprocess x provider protocol | `tests/unit/test_functional_matrix.py` | Required on every PR/push |
| Dashboard | node:test suites + TypeScript typecheck | `dashboard/tests/*.test.mjs`, `pnpm run typecheck` | Required on every PR/push |
| Release and E2E | image build, dependency import, headless Chromium, HTTP health | `astra-image.yml` smoke | Release + image build |

## Combination-matrix principle

Functional decisions must be parameterized across axes, never single-path checks. At minimum cover:

- Platforms: `qq_official`, `qq_official_webhook`, `webchat`, `telegram`, `lark`, `aiocqhttp`, `discord`, `wecom_ai_bot`, `slack`
- Conversation type: private / group
- Missing or raising platform metadata must fail closed (buffered reply)
- Streaming switch x response guard (postprocess buffering) x segmented reply x tool calls/images/files
- Providers: OpenAI Chat, OpenAI Responses, Gemini, Anthropic
- Persona states: normal, default, disabled, unknown, no objectives, long segmented reply
- Plugin states: enabled / disabled / uninstalled / reinstalled / renamed

Matrix tests live in `tests/unit/test_functional_matrix.py`. New platforms or persona semantics must extend the matrix axes.

## Pipeline gates

1. `AstraHumanity Full Verification` (PR / push / manual): full Python `tests/unit` + `tests/newhuman`; Dashboard node:test + typecheck. Any failure blocks merge.
2. `AstraHumanity (newhuman persona layer)`: fast persona-layer gate triggered by every host/Dashboard change.
3. `AstraHumanity Container Image`: image build + dependency import + headless Chromium + HTTP smoke.
4. `Android Manager APKs`: Android artifact build gate.
5. Release checklist: `home=200`, healthy container, WebUI ready, platform WebSocket started, no Traceback/ERROR in logs.

## Test-writing conventions

- Every bug fix needs a regression test whose name states the trigger and expectation.
- Platform/capability decisions need positive, negative and metadata-failure cases.
- No real external network: use `httpx.MockTransport`, local fake providers or `tmp_path`.
- Time, randomness and filesystem writes must be deterministic and contained.
- Tests needing local process isolation get `bubblewrap` in CI and must explicitly monkeypatch sandbox state.


## Current workflow truth

- PR / main gate: `AstraHumanity Full Verification`
  - `lint`: `ruff format --check .` + `ruff check .`
  - `python-unit`: `tests/unit` + `tests/newhuman`, coverage gate (`--cov-fail-under=15`) and uploads `coverage.xml`
  - `platform-contracts`, `plugin-and-skills`, `multimodal-and-providers`: run the layered test file lists
  - `frontend-tests`: Dashboard node:test + typecheck
  - `gate`: required merge gate
- Release gate: `AstraHumanity Container Image` runs `release-gate`, builds locally and smoke-tests before pushing to the registry
- Rollback and post-deploy acceptance: see `docs/en/dev/runbook.md`
