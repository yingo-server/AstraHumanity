"""Brand tokens (astrbot.core.newhuman.brand) — consistency checks."""

from __future__ import annotations

import re

from astrbot.core.newhuman import brand


def test_name_and_links():
    assert brand.NAME == "AstraHumanity"
    assert brand.SHORT_NAME
    assert brand.TAGLINE and brand.TAGLINE_ZH
    assert brand.REPO_URL.startswith("https://github.com/")
    assert brand.UPSTREAM_NAME == "AstrBot"
    assert brand.UPSTREAM_URL.startswith("https://github.com/")
    assert brand.LICENSE == "AGPL-3.0-or-later"


def test_colors_are_hex():
    assert brand.COLORS
    for name, value in brand.COLORS.items():
        assert re.fullmatch(r"#[0-9A-F]{6}", value.upper()), (name, value)


def test_dashboard_titles_carry_brand():
    assert brand.LOCALE_TITLES
    for locale, title in brand.LOCALE_TITLES.items():
        assert brand.NAME in title, (locale, title)
    assert brand.DEFAULT_TITLE == brand.LOCALE_TITLES["en-US"]


def test_dashboard_title_fallback():
    assert brand.dashboard_title("zh-CN") == brand.LOCALE_TITLES["zh-CN"]
    assert brand.dashboard_title("xx-XX") == brand.DEFAULT_TITLE
    assert brand.dashboard_title(None) == brand.DEFAULT_TITLE


def test_package_exports_brand():
    import astrbot.core.newhuman as newhuman

    assert newhuman.BRAND_NAME == brand.NAME
    assert newhuman.BRAND_LICENSE == brand.LICENSE
    assert newhuman.BRAND_REPO_URL == brand.REPO_URL
    assert newhuman.dashboard_title("en-US") == brand.LOCALE_TITLES["en-US"]


def _repo_root():
    from pathlib import Path

    return Path(__file__).resolve().parents[2]


def test_dashboard_favicon_is_brand_asset():
    root = _repo_root()
    assert (root / "dashboard/public/favicon.svg").read_text(
        encoding="utf-8"
    ).strip() == (root / "brand/favicon.svg").read_text(encoding="utf-8").strip()


def test_chat_ui_logo_uses_brand_symbol():
    root = _repo_root()
    text = (root / "dashboard/src/components/chat/ChatUILogo.vue").read_text(
        encoding="utf-8"
    )
    assert text.lstrip().startswith("<template>")
    assert text.count("<svg") == 1 and text.count("</svg>") == 1
    assert brand.UPSTREAM_NAME not in text


def test_readmes_carry_brand_header():
    root = _repo_root()
    readmes = sorted(root.glob("README*.md"))
    assert readmes, "expected README files"
    for path in readmes:
        text = path.read_text(encoding="utf-8")
        assert text.lstrip().startswith('<img src="brand/banner.svg"'), path.name
        assert f"# {brand.NAME}" in text, path.name
        assert "AstrBot-Logo-Simplified" not in text, path.name
        assert "yingo-server/AstraHumanity" in text, path.name


def test_pyproject_carries_brand():
    root = _repo_root()
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert f'name = "{brand.NAME}"' in text
    assert brand.REPO_URL in text
    assert '"AstraHumanity"' in text  # keywords
    assert 'astrahumanity = "astrbot.cli.__main__:cli"' in text


def test_cli_and_help_use_brand():
    root = _repo_root()
    cli = (root / "astrbot/cli/__main__.py").read_text(encoding="utf-8")
    assert 'prog_name="AstraHumanity"' in cli
    assert "Welcome to AstraHumanity CLI!" in cli
    help_py = (
        root / "astrbot/builtin_stars/builtin_commands/commands/help.py"
    ).read_text(encoding="utf-8")
    assert "_brand.NAME" in help_py


def test_notice_and_license_carry_brand():
    root = _repo_root()
    notice = (root / "NOTICE-NewHuman.md").read_text(encoding="utf-8")
    assert brand.NAME in notice
    assert brand.UPSTREAM_NAME in notice and brand.UPSTREAM_URL in notice
    assert brand.REPO_URL in notice
    assert "AGPL-3.0-or-later" in notice
    lic = (root / "LICENSE-NewHuman.md").read_text(encoding="utf-8")
    assert brand.NAME in lic
    assert "AGPL-3.0-or-later" in lic


def test_docs_and_newhuman_carry_brand():
    root = _repo_root()
    docs = (root / "docs/README.md").read_text(encoding="utf-8")
    assert brand.NAME in docs
    assert "brand/banner.svg" in docs
    nh = (root / "NEWHUMAN.md").read_text(encoding="utf-8")
    assert brand.NAME in nh and "## Brand" in nh and brand.REPO_URL in nh
