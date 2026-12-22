"""AstraHumanity brand identity — single source of truth.

Surfaces that need the brand (dashboard titles, docs, CLI banner, API headers)
should import the tokens from here instead of hard-coding literals.

AstraHumanity is a derivative of AstrBot (AGPL-3.0-or-later); see
``NOTICE-NewHuman.md`` for attribution.
"""

from __future__ import annotations

NAME = "AstraHumanity"
SHORT_NAME = "Astra"
TAGLINE = "Personas that grow through dialogue"
TAGLINE_ZH = "人格，由对话而生"
DESCRIPTION = (
    "AstraHumanity is an IM chatbot framework whose personas are living "
    "conversation contexts, derived and evolved through dialogue."
)

REPO_URL = "https://github.com/yingo-server/AstraHumanity"
ISSUES_URL = "https://github.com/yingo-server/AstraHumanity/issues"
DOCS_URL = "https://github.com/yingo-server/AstraHumanity#readme"

UPSTREAM_NAME = "AstrBot"
UPSTREAM_URL = "https://github.com/AstrBotDevs/AstrBot"

LICENSE = "AGPL-3.0-or-later"
LICENSE_URL = "https://www.gnu.org/licenses/agpl-3.0.html"

# Dashboard document / window titles per locale (BCP-47 tags used by the WebUI).
LOCALE_TITLES: dict[str, str] = {
    "en-US": f"{NAME} Dashboard",
    "zh-CN": f"{NAME} 控制台",
    "ja-JP": f"{NAME} ダッシュボード",
    "ru-RU": f"Панель управления {NAME}",
}
DEFAULT_TITLE = LOCALE_TITLES["en-US"]

# Brand palette (hex). "Void" is the night sky, "Star" the cold starlight,
# "Aurora" the persona's glow, "Ember" the human warmth.
COLORS: dict[str, str] = {
    "void": "#0A0E1A",
    "star": "#7DD3FC",
    "aurora": "#A78BFA",
    "ember": "#FBBF24",
    "paper": "#F8FAFC",
}
FONT_FAMILY = "Outfit"
FONT_STACK = '"Outfit", "Noto Sans", system-ui, sans-serif'


def dashboard_title(locale: str | None = None) -> str:
    """Return the dashboard title for *locale*, falling back to English."""
    if locale and locale in LOCALE_TITLES:
        return LOCALE_TITLES[locale]
    return DEFAULT_TITLE


__all__ = [
    "COLORS",
    "DEFAULT_TITLE",
    "DESCRIPTION",
    "DOCS_URL",
    "FONT_FAMILY",
    "FONT_STACK",
    "ISSUES_URL",
    "LICENSE",
    "LICENSE_URL",
    "LOCALE_TITLES",
    "NAME",
    "REPO_URL",
    "SHORT_NAME",
    "TAGLINE",
    "TAGLINE_ZH",
    "UPSTREAM_NAME",
    "UPSTREAM_URL",
    "dashboard_title",
]
