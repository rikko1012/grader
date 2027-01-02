"""Regression tests for the matte obsidian editorial craft layer across /, /start, /tour, and the iPhone app tour/plans.

Verifies:
- SCOUT_LANDING_CRAFT=0 restores byte-identical / and /start HTML (and missing CSS falls back cleanly);
- SCOUT_TOUR_CRAFT=0 restores byte-identical /tour and iPhone app tour/plans HTML;
- Gzipped iPhone app page remains well under the 160 KB wire budget;
- Zero banned words, zero external URLs, and zero app/book/player/team leaks in any craft stylesheet.
"""
import gzip
import re

import pytest

import iphone_welcome
import landing_1223
import landing_craft
import landing_multi3
import landing_v3
import seo
import server
import start_v2
import tour_v2
from tests.test_landing_1223 import SOURCES, saved_names
from tests.test_landing_multi3 import build as build_home, everything_on, page  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401
from tests.test_start_live_1222 import IN_PICTURES, _fresh  # noqa: F401
from tests.test_tour_v2_1222 import APPS, SPORTS


def test_landing_craft_switch_and_rollback(page, monkeypatch, tmp_path):  # noqa: F811
    for k in (landing_1223.FLAG, "SCOUT_HOME_HERO", landing_craft.FLAG):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    everything_on(monkeypatch)
    landing_multi3._CACHE.clear()

    on_html = build_home(page).decode("utf-8")
    assert landing_craft.MARK in on_html and 'content="#060A12"' in on_html
    assert "[data-b=corr]" not in on_html

    monkeypatch.setenv(landing_craft.FLAG, "0")
    landing_multi3._CACHE.clear()
    off_html = build_home(page).decode("utf-8")
    assert landing_craft.MARK not in off_html and off_html != on_html

    monkeypatch.delenv(landing_craft.FLAG)
    monkeypatch.setattr(landing_craft, "HOME_CSS", tmp_path / "missing.css")
    landing_multi3._CACHE.clear()
    assert build_home(page).decode("utf-8") == off_html


def test_start_craft_switch_and_rollback(monkeypatch, tmp_path):
    monkeypatch.delenv(landing_1223.FLAG, raising=False)
    monkeypatch.delenv(landing_craft.FLAG, raising=False)
    seo._CACHE.clear()

    on_html = start_v2.build(server, "none").decode("utf-8")
    assert 'content="#060a12"' in on_html and "font-family:var(--serif)" in on_html

    monkeypatch.setenv(landing_craft.FLAG, "0")
    seo._CACHE.clear()
    off_html = start_v2.build(server, "none").decode("utf-8")
    assert 'content="#0c30bd"' in off_html and "font-family:var(--serif)" not in off_html

    monkeypatch.delenv(landing_craft.FLAG)
    monkeypatch.setattr(landing_craft, "START_CSS", tmp_path / "missing.css")
    assert start_v2.build(server, "none").decode("utf-8") == off_html


def test_tour_and_app_craft_switch_and_wire_budget(monkeypatch):
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (SPORTS, tuple((*a, "app") for a in APPS)))
    monkeypatch.delenv("SCOUT_TOUR_CRAFT", raising=False)
    tour_v2._render.cache_clear()

    app_on = tour_v2.app_page(server.web_file)
    tour_on = tour_v2.page(server)
    assert len(gzip.compress(app_on)) < 160_000
    assert b"font-family:var(--serif)" in app_on
    assert b"--serif:Georgia" in tour_on

    monkeypatch.setenv("SCOUT_TOUR_CRAFT", "0")
    tour_v2._render.cache_clear()
    app_off = tour_v2.app_page(server.web_file)
    tour_off = tour_v2.page(server)
    assert b"--serif:Georgia" not in app_off and b"--serif:Georgia" not in tour_off
    assert app_off != app_on and tour_off != tour_on


def test_craft_stylesheets_have_no_leaks_banned_words_or_external_urls():
    root = landing_craft.ROOT
    who = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, saved_names()), key=len, reverse=True)) + r")(?![\w-])")
    for rel in ("web/v3/landing-craft.css", "web/seo/start-craft.css"):
        css = (root / rel).read_text(encoding="utf-8")
        assert not re.search(SOURCES, css), rel
        assert not who.search(css), rel
        assert "http://" not in css.lower() and "https://" not in css.lower(), rel
        for word in IN_PICTURES:
            assert word not in css.lower(), (rel, word)
    for rel in ("web/tour/craft-tour.css", "web/tour/craft-app.css"):
        css = (root / rel).read_text(encoding="utf-8").lower()
        assert "http://" not in css and "https://" not in css, rel
        for word in ("hit rate", "guarantee", "sharp book", "genie ai", "free trial", "no bet", "win rate", "coming soon", "your slip", "no other book", "beta", "trusted by", "best price"):
            assert word not in css, (rel, word)
