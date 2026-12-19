# NewHuman on AstrBot — incremental replacement plan

This repository is a **fork of AstrBot** (upstream:
https://github.com/AstrBotDevs/AstrBot, commit `83886cf`, v4.30.5, license
**AGPL-3.0-or-later**). It serves as the "base" (鸿蒙式) on which NewHuman's
own core is being progressively ported in — like HarmonyOS replacing Android
kernel components one by one — without ever breaking the host.

Licensing: AstrBot is AGPL-3.0-or-later; NewHuman additions are the same
(`LICENSE-NewHuman.md`, `NOTICE-NewHuman.md`). Any modified version that is
distributed or run as a network service must keep this license and publish
its corresponding source. Copyrights of upstream are preserved.

## Branch

`newhuman/base-v1` — fork of upstream commit `83886cf` + NewHuman layers.

## Replacement map (NewHuman core → AstrBot host)

| NewHuman core (source of truth in `NewHuman/v2`) | AstrBot host (this repo) | Status |
|---|---|---|
| `domain/persona.py` — per-turn PersonaState derivation (constraints / facts / style) | `data/plugins/newhuman_governance/persona.py` | ✅ ported |
| `domain/gate.py` — rule gate (injection → refuse + systemic memo, PASS sentinel) | `data/plugins/newhuman_governance/gate.py` | ✅ ported |
| Persona state injected each turn (I1/I2) | plugin `on_llm_request` → `req.system_prompt` | ✅ wired |
| Governance on candidate (I3/I11) | plugin `on_llm_response` → `rule_gate` | ✅ wired |
| Memo ledger (pending/systemic) | plugin `_Store` (JSON per-session ledger) | ✅ basic |
| Operator commands (`/nh_rule`, `/nh_fact`, `/nh_memos`) | plugin commands | ✅ basic |
| Platform adapters | AstrBot: 18+ adapters (QQ official / OneBot v11 / Telegram …) | 🔄 host-provided |
| LLM providers / context / agents / plugins store | AstrBot `core/` + `dashboard/` | 🔄 host-provided |
| Inbound/outbound turn ledger + outbox + lease/fencing (I5/I7/I9) | NewHuman v2 TurnService — **not yet ported** | ⏳ next |
| Web management UI (NewHuman 7 tabs) | AstrBot dashboard (host UI) | ⏳ future overlay |
| RFC-0001 conformance suite | `NewHuman/v2/spec/conformance` | ⏳ keep as external test |

## Rules of the incremental replacement

1. **Never break the host**: every NewHuman layer is added as a plugin or a
   clearly-owned module; upstream can be re-merged (`git remote upstream`).
2. **One concept at a time**: port a NewHuman domain module → wire it to a
   host hook → verify behaviour → move on.
3. **Keep the license and attribution** in every new file (AGPL-3.0-or-later).
4. **No silent divergence**: pure-logic ports stay byte-compatible with
   `NewHuman/v2/apps/api/src/app/domain/*` so both trees stay testable.
5. **Configuration lives where the user can see it** (AstrBot WebUI), not in
   scattered env switches.
