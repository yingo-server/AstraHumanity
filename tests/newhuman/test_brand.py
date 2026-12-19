"""Brand tokens (astrbot.core.newhuman.brand) — consistency checks."""

from __future__ import annotations

import re

from newhuman import brand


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
    import newhuman

    assert newhuman.BRAND_NAME == brand.NAME
    assert newhuman.BRAND_LICENSE == brand.LICENSE
    assert newhuman.BRAND_REPO_URL == brand.REPO_URL
    assert newhuman.dashboard_title("en-US") == brand.LOCALE_TITLES["en-US"]
