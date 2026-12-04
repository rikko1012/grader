"""cl-6 (2026-12-03): official champion / hero art on the layout-2 card. LoL: the champions he played in the series the chart shows
(strip, per-game detail, chart marking); Dota 2: the heroes of the newest maps the card lists. Fixture names; a name with no picture
on file shows initials (never another character's art); the Dota strip keeps 'Model estimate'. V3_SHOTS=<folder> keeps screenshots."""
import json

import pytest

import workspace_lol
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_ui_v3_player_browser import PHONE, DESK, setup, shot, vis, open_card
from tests.test_ui_v3_card_layout2_browser import l2_page
from tests import test_dota_cards_browser as dcb
from tests.test_dota_cards import entry

CHAMPS = ["Ahri", "Azir", "Zzyzx Unknown", "Kai'Sa", "Wukong"]
HEROES = ["Anti-Mage", "Keeper of the Light", "Zzyzx Unknown", "Nature's Prophet"]
LOADED = "[...document.querySelectorAll('#hub-detail %s img')].filter(i => i.complete && i.naturalWidth > 0).length"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def with_champs(route):
    resp = route.fetch()
    try:
        doc = resp.json()
    except Exception:                                        # noqa: BLE001
        return route.fulfill(response=resp)
    for i, g in enumerate(((doc.get("history") or {}).get("series") or []) if isinstance(doc, dict) else []):
        g["champs"] = [CHAMPS[(i + j) % len(CHAMPS)] for j in range(len(g.get("values") or [1]))]
    route.fulfill(response=resp, body=json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})


def test_lol_series_values_carry_the_champion_only_when_known():
    series = [{"date": "2026-11-01", "opponent": "T1", "best_of": 3,
               "games": {1: {"kills": 3, "deaths": 1, "assists": 2, "cs": 100, "champion": "Ahri"}, 2: {"kills": 4, "deaths": 1, "assists": 2, "cs": 100, "champion": None}}},
              {"date": "2026-10-01", "opponent": "GEN", "best_of": 3, "games": {1: {"kills": 2, "deaths": 1, "assists": 2, "cs": 90}, 2: {"kills": 2, "deaths": 1, "assists": 2, "cs": 90}}}]
    out = workspace_lol.series_values(series, "kills", "Maps 1-2")
    assert out[0]["champs"] == ["Ahri", None] and out[0]["value"] == 7
    assert "champs" not in out[1]                                                # no champion on file: the item is as before


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_lol_champion_strip(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = l2_page(browser, env, size, "dark")
    try:
        p.route("**/api/upgrade/line?*", with_champs)
        open_card(p, "lol", WANT["lol"][0])
        try:
            p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-pool2 .v3p-pool__chip", timeout=8000)
        except Exception:
            print("DEBUG", p.evaluate("({cls: document.querySelector('#hub-detail').className, kids: [...document.querySelectorAll('#hub-detail > *')].map(e => e.className), art: !!window.ScoutArt, bars: document.querySelectorAll('#hub-detail .v3p-c2__bar').length})"), p.errors)
            raise
        text = p.locator("#hub-detail .v3p-pool").inner_text()
        assert "Champions played" in text and "Past games only" in text
        p.wait_for_function(LOADED % ".v3p-pool" + " >= 3", timeout=10000)
        # the unknown name has no picture and keeps its initials; every chip has the same reserved tile
        unk = p.locator('#hub-detail [data-v3p-pool="Zzyzx Unknown"]')
        assert unk.locator("img").count() == 0 and unk.locator(".v3p-art em").inner_text() == "ZU"
        assert p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-pool__chip .v3p-art')].every(a => a.offsetWidth === 48 && a.offsetHeight === 48)")
        assert p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-pool__chip')].every(b => b.offsetHeight >= 44)")
        strip = p.evaluate("(() => { const s = document.querySelector('#hub-decision'); return s ? s.innerText : ''; })()")
        shot(p, f"l2-lol-champs-{size['width']}-a")
        chip = p.locator('#hub-detail [data-v3p-pool="Ahri"]')
        chip.click()
        assert p.locator('#hub-detail [data-v3p-pool="Ahri"]').get_attribute("aria-pressed") == "true"
        note = p.locator("#hub-detail .v3p-pool__note").inner_text()
        assert note.startswith("Ahri") and "game" in note and "average" in note
        n_pool = p.locator("#hub-detail .v3p-c2__bar.is-pool").count()
        assert 0 < n_pool < p.locator("#hub-detail .v3p-c2__bar").count()
        p.locator("#hub-detail .v3p-c2__bar.is-pool").first.click()
        p.wait_for_selector("#hub-detail .v3p-c2__games li")
        assert "Ahri" in p.locator("#hub-detail .v3p-c2__games").inner_text()
        shot(p, f"l2-lol-champs-{size['width']}-b")
        p.locator('#hub-detail [data-v3p-pool="Ahri"]').click()                   # tap again: filter off
        assert p.locator("#hub-detail .v3p-c2__bar.is-pool").count() == 0
        assert p.evaluate("(() => { const s = document.querySelector('#hub-decision'); return s ? s.innerText : ''; })()") == strip   # the pick is untouched
        p.keyboard.press("Tab")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [dcb.PHONE, dcb.DESK], ids=["390", "desk"])
def test_layout2_dota_hero_strip(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.delenv("SCOUT_DOTA_CARD_DATA", raising=False)
    ent = entry(series=8, early_days=3)
    ent["rows"] = [r[:6] + (HEROES[i % len(HEROES)],) + r[7:] for i, r in enumerate(ent["rows"])]
    dcb.board(monkeypatch, ent)
    c = context(browser, env, size)
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');localStorage.setItem('scout-card-layout','2')}catch(e){}")
    p = c.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        row = p.locator("#hub-table tr[data-record]").filter(has_text="Player")
        row.first.wait_for(timeout=15000)
        row.locator(".h-player").first.click()
        p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-pool2 .v3p-pool__chip", timeout=20000)
        text = p.locator("#hub-detail").inner_text()
        assert "heroes played" in text.casefold()
        assert "Grader chance" not in text                                        # the Dota strip keeps its owner-approved caption
        for words in ("Recent games", "Kill share", "Lane results"):              # the hub's Dota research stays
            assert words.casefold() in text.casefold(), words
        p.wait_for_function(LOADED % ".v3p-pool" + " >= 3", timeout=10000)
        unk = p.locator('#hub-detail [data-v3p-pool="Zzyzx Unknown"]')
        assert unk.locator("img").count() == 0
        p.locator('#hub-detail [data-v3p-pool="Anti-Mage"]').click()
        note = p.locator("#hub-detail .v3p-pool__note").inner_text()
        assert note.startswith("Anti-Mage") and "K/D/A" in note and " maps in the last " in note
        shot(p, f"l2-dota-heroes-{size['width']}")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 2")
        assert not errors, errors
    finally:
        c.close()
