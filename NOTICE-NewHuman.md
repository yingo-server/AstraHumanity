# AstraHumanity — upstream attribution notice

AstraHumanity (https://github.com/yingo-server/AstraHumanity) is a derivative
work based on AstrBot (https://github.com/AstrBotDevs/AstrBot), base commit
`83886cf` (v4.30.5), licensed under the GNU Affero General Public License
v3.0 **or later** (AGPL-3.0-or-later).

AstrBot is copyright (c) Soulter and the AstrBot contributors. All original
AstrBot code remains under AGPL-3.0-or-later and is redistributed here under
the same licence. The complete upstream source is available at the URL above.

AstraHumanity additions are copyright (c) 2026 AstraHumanity contributors and
are licensed under the same AGPL-3.0-or-later. See `LICENSE-NewHuman.md` for
the short form and `LICENSE` for the full licence text.

## Modifications relative to upstream

- New package `astrbot/core/newhuman/` — dynamic persona layer: persona
  context A (`nh_persona_messages`), objective notes O (`nh_persona_objectives`),
  three static prompt templates, post-processing decision parsing, SQLite store
  (`nh_*` tables inside `data/data_v4.db`), `NewPersonaManager` adapter
  (same `PersonaManager` method signatures), post-process hook on
  `MainAgentHooks.on_llm_response`, requirement-round orchestration.
- `astrbot/core/core_lifecycle.py` now builds `NewPersonaManager` instead of the
  upstream `PersonaManager` (upstream `persona_mgr.py` kept as deprecated shim).
- Brand: `brand/` assets (logo, wordmark, favicon, banner, `BRAND.md`),
  `astrbot/core/newhuman/brand.py` tokens, dashboard titles / sidebar / auth
  pages / locale `logoTitle`, dashboard favicon and `ChatUILogo`, README
  headers, `pyproject.toml` metadata, CLI banner/help.
- Docs: `NEWHUMAN.md` (persona model + replacement plan), this notice,
  `LICENSE-NewHuman.md`.
- CI: `.github/workflows/astra-humanity.yml` runs `tests/newhuman`.

All other functionality (platform adapters, LLM providers, pipeline stages,
plugin system, WebUI, cron, knowledge base) is AstrBot's, unchanged.
