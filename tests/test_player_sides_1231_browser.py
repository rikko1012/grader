"""The CS2 card uses the existing maps and research reads, including on a small phone."""
from datetime import datetime, timezone

import pytest

import cs2_card_ctx
import hltv_maps
import player_research
from tests import hltv_maps_fixture as hf
from tests.test_ui_v3_card_layout3_browser import (  # noqa: F401
    WANT, browser, clean, env, flags, l3_page, open3, setup, tab3, tabs3, written,
)


def maps(nick, team, since):
    pid = sum(map(ord, nick))
    rows = hf.rows(datetime.now(timezone.utc).date())
    return pid, [r + (i + 1, 11, 12, 1.15, 1.13 if i else None, pid) for i, r in enumerate(rows)]


def research(srv, doc):
    rec = doc["record"]
    ident = player_research.identity(rec)
    p = rec["player"]
    rows = [
        dict(team=p["team"], name="de_dust2", vetoes=25, picked=14, banned=1),
        dict(team=p["opponent"], name="Dust 2", vetoes=19, picked=10, banned=3),
        dict(team="Other", name="Dust 2", vetoes=25, picked=25, banned=0),
        dict(team=p["team"], name="Mirage", vetoes=3, picked=0, banned=0),
        dict(team=p["opponent"], name="Mirage", vetoes=2, picked=2, banned=1),
        dict(team=p["team"], name="Nuke", vetoes=31, picked=0, banned=1),
        dict(team=p["opponent"], name="Nuke", vetoes=0, picked=0, banned=0),
        dict(team=p["team"], name="Inferno", vetoes=25, picked=1, banned=1),
        dict(team=p["team"], name="Inferno", vetoes=25, picked=24, banned=1),
    ]
    return dict(identity=ident, source="HLTV", history_scope=ident["period"], matchup=dict(maps=rows))


@pytest.mark.parametrize("width", [320, 1280])
def test_cached_sides_and_team_vetoes(browser, env, monkeypatch, width):
    setup(env, monkeypatch, "dark")
    monkeypatch.setattr(hltv_maps, "LOADER", maps)
    monkeypatch.setattr(player_research, "for_line", research)
    c, p = l3_page(browser, env, {"width": width, "height": 844})
    try:
        calls = []
        p.on("request", lambda req: calls.append(req.url))
        open3(p, "cs2", WANT["cs2"][0])
        tab3(p, "game")
        assert dict(tabs3(p))["game"] == "Sides & setting"
        facts = written(p, ".v3p-game3 .v3p-g3")
        # Six 13-12 scores are unfinished. One of the remaining 33 maps lacks a T rating.
        assert "CT side rating 1.15 HLTV · last 365 days · 33 maps" in facts
        assert "T side rating 1.13 HLTV · last 365 days · 32 maps" in facts
        assert "22 maps" not in facts
        clean(p)
        tab3(p, "maps")
        assert "up to 30 series per team in the last 120 days" in written(p, ".v3p-m3")
        tile = '.v3p-m3 [data-v3p-map="dust2"]'
        assert "Halcyon · 25 vetoes Picked 56% Banned 4%" in written(p, tile)
        assert "Norrland · 19 vetoes Picked 53% Banned 16%" in written(p, tile)
        assert "Other" not in written(p, tile)
        assert "picked 14 and banned 1 in 25 past vetoes" in p.locator(tile).get_attribute("aria-label")
        assert "Picked 0% Banned 0%" in written(p, '.v3p-m3 [data-v3p-map="mirage"]')
        assert p.locator(".v3p-t3__past").count() == 3
        assert p.locator(".v3p-t3__past").evaluate_all("""els => els.every(e => {
          const t = e.closest('button').getBoundingClientRect(), b = e.getBoundingClientRect();
          return e.scrollWidth <= e.clientWidth + 1 && b.left >= t.left - 1 && b.right <= t.right + 1 &&
                 t.left >= -1 && t.right <= innerWidth + 1;
        })""")
        before = p.locator(tile).get_attribute("aria-pressed")
        p.locator(tile).click()
        p.wait_for_function("([sel, was]) => document.querySelector(sel).getAttribute('aria-pressed') !== was",
                            arg=[tile, before])
        assert p.locator(".v3p-t3__past").count() == 3
        assert not any("/player-compare?" in url for url in calls)
        clean(p)
    finally:
        c.close()


@pytest.mark.parametrize("mismatch", ["player", "event", "since", "as_of"])
def test_unverified_sides_and_rejected_research_stay_hidden(browser, env, monkeypatch, mismatch):
    setup(env, monkeypatch, "dark")
    for row in env.rows:
        # The older forecast profile contains an overall rating alone.
        profile = cs2_card_ctx.get(row["id"])["hltv"]
        profile.pop("ct_rating", None)
        profile.pop("t_rating", None)
    original = hltv_maps.card_doc

    def wrong_card(*args, **kwargs):
        answer = original(*args, **kwargs)
        if "sides" in answer:
            if mismatch == "player":
                answer["hltv_id"] += 1
            else:
                answer["sides"][mismatch] = "hltv:901" if mismatch == "event" else "2020-01-01"
        return answer

    def wrong_offer(srv, doc):
        data = research(srv, doc)
        data["identity"]["player"] = "other-player"
        return data

    monkeypatch.setattr(hltv_maps, "LOADER", maps)
    monkeypatch.setattr(hltv_maps, "card_doc", wrong_card)
    monkeypatch.setattr(player_research, "for_line", wrong_offer)
    c, p = l3_page(browser, env, {"width": 320, "height": 844})
    try:
        open3(p, "cs2", WANT["cs2"][0])
        tab3(p, "game")
        assert dict(tabs3(p))["game"] == "Setting"
        facts = written(p, ".v3p-game3 .v3p-g3")
        assert "Tonight LAN" in facts and "side rating" not in facts
        tab3(p, "maps")
        assert p.locator(".v3p-m3 .v3p-t3").count() == 7
        assert p.locator(".v3p-t3__past").count() == 0
        assert "Past picks" not in written(p, ".v3p-m3")
        clean(p)
    finally:
        c.close()
