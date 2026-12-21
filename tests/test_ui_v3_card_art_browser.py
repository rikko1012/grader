"""cl-6 (2026-12-03): official champion / hero art on the layout-2 card. LoL: the champions he played in the series the chart shows
(strip, per-game detail, chart marking); Dota 2: the heroes of the newest maps the card lists. Fixture names; a name with no picture
on file shows initials (never another character's art); a Dota card with a real frozen estimate keeps 'Model estimate'. V3_SHOTS=<folder> keeps screenshots."""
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
    assert all("champs" not in g for g in workspace_lol.series_values(series, "kills", "Maps 1-2"))   # only the card's line doc asks
    out = workspace_lol.series_values(series, "kills", "Maps 1-2", champs=True)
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


def _lol_db(champion=True):
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("CREATE TABLE c_player_games (gid, pid, sid, game_n, start_utc, kills, deaths, assists, cs, opp_tid%s);"
                      "CREATE TABLE c_series (sid, best_of, status, ff); CREATE TABLE c_games (gid, remake, ff);"
                      "CREATE TABLE entities (eid, label, canonical);" % (", champion" if champion else ""))
    from datetime import datetime, timezone
    day = datetime.now(timezone.utc).strftime("%Y-%m-%dT10:00:00Z")
    con.execute("INSERT INTO c_series VALUES (1, 3, 'complete', 0)")
    for n, ch in ((1, "Ahri"), (2, "Azir")):
        con.execute("INSERT INTO c_games VALUES (?, 0, 0)", (n,))
        con.execute("INSERT INTO c_player_games VALUES (?, 7, 1, ?, ?, 3, 1, 2, 100, NULL%s)" % (", ?" if champion else ""), (n, n, day) + ((ch,) if champion else ()))
    return con


@pytest.mark.parametrize("champion", [True, False])
def test_read_series_reads_the_champion_and_survives_a_database_without_it(champion, monkeypatch):
    monkeypatch.setattr(workspace_lol, "_canonical", lambda con, eid: eid)
    ser = workspace_lol.read_series(_lol_db(champion), [7])[7]
    assert len(ser) == 1 and ser[0]["games"][1]["kills"] == 3
    out = workspace_lol.series_values(ser, "kills", "Maps 1-2", champs=True)
    assert out[0]["value"] == 6 and (out[0].get("champs") == ["Ahri", "Azir"] if champion else "champs" not in out[0])


from tests.test_dota_forecast_show import journal, EXPLANATION   # noqa: E402,F401 (module fixture: one real engine pass)


@pytest.mark.parametrize("size", [dcb.PHONE, dcb.DESK], ids=["390", "desk"])
def test_layout2_dota_estimate_card_keeps_model_estimate(browser, env, monkeypatch, size, journal):  # noqa: F811
    """A real frozen Dota forecast under layout 2: the strip says 'Model estimate' (never 'Grader chance'), the exact explanation
    and the hub's Dota research stay, and the heroes strip is drawn from the same per-map rows."""
    import time
    import dota_estimates as est
    import dota_history
    import dota_underdog as du
    import workspace_dota as dota
    from tests.test_workspace_dota_browser import _player_data
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(journal["dir"]))
    index, _ = est.load(journal["dir"] / "forecasts.db")
    monkeypatch.setattr(est, "current", lambda now=None: (index, False))
    now = time.time()
    records = dota.ud_normalize(du.parse(journal["body"], now), du.stamp(now))
    dota._pest().clear()
    dota._apply_estimates(records)
    monkeypatch.setattr(dota_history, "card", lambda rec, saved: _player_data(rec))
    feeds = {"underdog": {"state": "ok", "at": du.stamp(now), "error": None}}
    body = json.dumps({"sport": "dota", "records": records, "feeds": feeds, "platforms": {"underdog": {"label": "Underdog", "kind": "pickem"}}}).encode()
    snap = {"at": now, "body": body, "index": {(r["offer"]["platform"], r["offer"]["offer_id"]): r for r in records},
            "histories": {}, "feeds": feeds, "estimates": dict(dota._pest()), "player_src": {}}
    dota._SNAP = snap
    monkeypatch.setattr(dota, "snapshot", lambda *a: snap)
    c = context(browser, env, size)
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');localStorage.setItem('scout-card-layout','2')}catch(e){}")
    p = c.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        p.locator(".h-player").filter(has_text="11").first.click()
        p.wait_for_selector("#hub-detail.v3p-l2 .h-dota-est", timeout=20000)
        p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-top2 .v3p-c2:not(.is-loading)", timeout=20000)
        text = p.locator("#hub-detail").inner_text()
        assert "Model estimate" in text and EXPLANATION in text
        assert "Grader chance" not in text
        for words in ("Lane matchup", "Recent games", "Lane results", "Team early game"):
            assert words.casefold() in text.casefold(), words
        shot(p, f"l2-dota-estimate-{size['width']}")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 2")
        assert not errors, errors
    finally:
        c.close()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
