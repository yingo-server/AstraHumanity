# AstraHumanity — Brand Identity

> **人格，由对话而生** · *Personas that grow through dialogue*

All tokens below are also exported as code from
`astrbot/core/newhuman/brand.py` (single source of truth). When a surface
needs the brand, import from there rather than hard-coding literals.

## 1. Name

| Field | Value |
|---|---|
| Full name | **AstraHumanity** (one word, capital `A` and `H`; never `Astra Humanity`, `AstraHumanity` in all-caps, or `AH`) |
| Short form | **Astra** (only where space is truly constrained, e.g. favicon tooltip) |
| Chinese tagline | 人格，由对话而生 |
| Upstream attribution | a derivative of **AstrBot** (AGPL-3.0-or-later) — see `NOTICE-NewHuman.md` |

Do not rename the upstream project; when both names appear, put
AstraHumanity first and AstrBot as "based on".

## 2. Mark

The mark is a **four-point star** (the persona) sitting inside a tilted
**orbit** (the ongoing conversation), with a single **ember dot** (the human
warmth) riding the orbit.

- **The star** must always point up/down; never rotate the mark beyond the
  orbit's built-in tilt.
- **The orbit** is part of the mark; don't detach it into a decoration.
- **The ember** is the only warm colour in the mark; don't recolour it blue.

## 3. Palette

| Token | Hex | Role |
|---|---|---|
| `void` | `#0A0E1A` | Background — night sky |
| `star` | `#7DD3FC` | Primary accent — starlight (links, highlights) |
| `aurora` | `#A78BFA` | Secondary accent — persona glow (gradients) |
| `ember` | `#FBBF24` | Warm accent — human touch (the orbit dot, alerts) |
| `paper` | `#F8FAFC` | Text on dark surfaces |

Gradients run `star → aurora`. Keep the background dark (`void`); the brand
does not ship a light-theme variant of the mark.

## 4. Typography

- Latin: **Outfit** (600 for the wordmark), fallback `Noto Sans`, `system-ui`, `sans-serif`.
- CJK: `Noto Sans` / system CJK stack.
- Wordmark letter-spacing is slightly tight (`-1` at 88px); don't add tracking.

## 5. Assets

| File | Use |
|---|---|
| `logo.svg` | Mark only, transparent background — app icon, about pages |
| `favicon.svg` | Mark on a `void` rounded square — browser tab, sidebar logo |
| `wordmark.svg` | Mark + "AstraHumanity" + English tagline — README banner, docs header |
| `banner.svg` | 1280×320 wide banner with bilingual tagline — README, social preview |
| `BRAND.md` | This guideline |

## 6. Clear space & minimum size

- Clear space around the mark: at least **¼ of the mark's width** on every side.
- Minimum sizes: mark **16 px** (favicon), wordmark **96 px** wide.
- Never place the mark on a busy photo without the `void` rounded-square plate.

## 7. Don'ts

- Don't stretch, skew, outline, or add drop shadows to the mark.
- Don't put the ember dot anywhere except on the orbit.
- Don't recolour the star to a single flat blue when a gradient is available;
  flat `star` or flat `aurora` is acceptable only for 16 px favicons.
- Don't use "AstrBot" as the product name; it is the upstream project only.

## 8. Where the brand appears

| Surface | Location |
|---|---|
| Dashboard document title & meta | `dashboard/index.html` 静态标题 `AstraHumanity Dashboard`（需多语言动态标题时在 `main.ts` 按 locale 覆盖 `document.title` 与 `lang`） |
| Dashboard sidebar / logo | `dashboard/src/layouts/full/vertical-sidebar/VerticalSidebar.vue`, `dashboard/src/components/shared/Logo.vue` |
| Dashboard favicon | `dashboard/public/favicon.svg` |
| Locale header titles | `dashboard/src/i18n/locales/*/core/header.json` (`logoTitle`) |
| Backend identity | `astrbot/core/newhuman/brand.py` |
| Docs | `README.md`, `README_zh.md`, `NEWHUMAN.md` |
| Packaging metadata | `pyproject.toml` (`description`, `keywords`, `urls`) |

## 9. Licence

Brand assets are released under the same licence as the project:
**AGPL-3.0-or-later**. The AstrBot name and its original logo remain the
property of their authors.
