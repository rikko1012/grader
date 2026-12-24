"""ar-1130 finding D (owner brief 2026-11-30): a player card never overstates its sample.

In a real browser against the real Handler with fixture data only (no network), SCOUT_UI_V3=1:
- the v3 stat grid says "Recent games shown" (series for CS2 / LoL, matches for tennis), never "Games on file", and every window
  label carries its real count when fewer results exist ("Average L20 · 16 games", never a bare L20 over 16);
- the summary row names each count separately: recent results shown, matching results of this stat and period since a date (the
  server's history.matching), the model sample (grade_inputs.sample, or the soccer / tennis forecast's sample, only when the block
  belongs to this record) and the latest result's date - a field the doc does not carry is left out;
- L5 / L10 / L20 on the v3 strip and the hub's Overview tiles, H2H and season tiles count hits out of DECIDED results, with pushes
  noted, the classic board's rule (tests/test_hit_rate_push_display.py), plus the window's real count when it is short.
The line doc is patched in the browser (page.route) to hold pushes and short windows; the numbers the card prints are compared with
that doc. Screens: AR_SHOTS=<folder> keeps one per check (fixture data, named so)."""
import json
import os
import re
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import FLAGS
from tests.test_ui_v3_player_browser import setup, page, open_card, PHONE, DESK

SHOTS = Path(os.environ.get("AR_SHOTS") or "")


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(250)
        p.screenshot(path=str(SHOTS / f"fixture-{name}.png"))


def patch_line(p, sport, fn):
    """page.route over /api/upgrade/line for this sport: fn(doc) edits the doc the hub (and player.js) read"""
    def handle(route):
        resp = route.fetch()
        try:
            doc = resp.json()
        except Exception:
            return route.fulfill(response=resp)
        if (doc.get("record") or {}).get("sport") == sport:
            fn(doc)
        route.fulfill(response=resp, body=json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
    p.route(re.compile(r".*/api/upgrade/line\?.*"), handle)


def games(n, line, pushes=(), start=28):
    """n newest-first results: values alternate above / below the line; the indexes in pushes sit exactly on it"""
    out = []
    for i in range(n):
        v = line if i in pushes else (line + 3 if i % 3 else line - 2)
        out.append({"date": f"2026-{10 + (start - i <= 0)}-{(start - i - 1) % 28 + 1:02d}", "opponent": f"Opp{i}", "value": v})
    return out


def reopen(p, sport, q):
    """the hub keeps a loaded doc per row: a fresh page reads the (re-patched) doc again"""
    p.reload()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    open_card(p, sport, q)


def side_of(p):
    return p.locator("#hub-decision .h-side-toggle [aria-pressed=true]").get_attribute("data-id")


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_grid_names_the_shown_list_and_real_window_counts(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        state = {"n": 16}

        def fn(doc):
            line = doc["record"]["offer"]["line"]
            doc["history"]["series"] = games(state["n"], line)
        patch_line(p, "nba", fn)
        open_card(p, "nba", "Karl")
        p.wait_for_selector("#hub-detail .v3p-grid", timeout=15000)
        g = p.locator("#hub-detail .v3p-grid").inner_text()
        assert "Games on file" not in g, g
        assert re.search(r"Recent games shown\s*16", g), g
        assert "Average L20 · 16 games" in g, g                   # never a bare "Average L20" over 16 results
        assert not re.search(r"Average L20\s*\n", g.replace("Average L20 · 16 games", "")), g
        assert "Average L10 · " not in g and "Average L5 · " not in g   # full windows keep their plain label
        shot(p, f"cards-nba-grid16-{size['width']}")
        state["n"] = 4
        reopen(p, "nba", "Karl")
        p.wait_for_selector("#hub-detail .v3p-grid", timeout=15000)
        g = p.locator("#hub-detail .v3p-grid").inner_text()
        for w in ("Average L5 · 4 games", "Average L10 · 4 games", "Median L10 · 4 games", "Range L10 · 4 games"):
            assert w in g, (w, g)
        assert "Average L20" not in g, g
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_summary_names_shown_matching_model_sample_and_latest(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        state = {"same": True}

        def fn(doc):
            r = doc["record"]
            line = r["offer"]["line"]
            doc["history"]["series"] = games(16, line)
            doc["history"]["matching"] = {"n": 45, "since": "2025-10-22"}
            g = doc.setdefault("grade_inputs", {"v": 1, "sport": "nba"})
            sc = r["scout"]
            g.update(side=sc.get("side"), chance=sc.get("p_side"), projection=sc.get("projection"), line=line, sample={"n": 102, "unit": "games"})
            if not state["same"]:
                g["projection"] = (sc.get("projection") or 0) + 1.0      # a block of another forecast: its sample is not this card's
        patch_line(p, "nba", fn)
        open_card(p, "nba", "Karl")
        p.wait_for_selector("#hub-detail .v3p-sum", timeout=15000)
        s = p.locator("#hub-detail .v3p-sum").inner_text()
        assert re.search(r"Recent games shown\s*16", s), s
        assert re.search(r"Matching games\s*45\s*Same stat and period since Oct 22, 2025", s), s
        assert re.search(r"Model sample\s*102 games", s), s
        assert re.search(r"Latest result\s*Oct 28(, 2026)?", s), s
        info = p.evaluate("ScoutV3.player.sample()")
        assert info["shown"] == 16 and info["model"] == {"n": 102, "unit": "games"} and info["matching"] == {"n": 45, "since": "2025-10-22"}
        shot(p, f"cards-nba-summary-{size['width']}")
        no_h_scroll(p)
        state["same"] = False
        reopen(p, "nba", "Karl")
        p.wait_for_selector("#hub-detail .v3p-sum", timeout=15000)
        s = p.locator("#hub-detail .v3p-sum").inner_text()
        assert "Model sample" not in s, s                       # never another forecast's count
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_v3_strip_and_hub_tiles_count_decided_results_and_note_pushes(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        def fn(doc):
            r = doc["record"]
            line = r["offer"]["line"]
            r["history"].update(l5={"n": 5, "over": 3, "under": 1, "push": 1}, l10={"n": 10, "over": 7, "under": 2, "push": 1},
                                l20={"n": 16, "over": 10, "under": 5, "push": 1})
            doc["history"]["series"] = games(16, line)
        patch_line(p, "nba", fn)
        open_card(p, "nba", "Karl")
        p.wait_for_selector("#hub-decision .v3p-hits", timeout=15000)
        side = side_of(p)
        want = {"over": ["3/4", "7/9", "10/15"], "under": ["1/4", "2/9", "5/15"]}[side]
        cells = p.evaluate("[...document.querySelectorAll('#hub-decision .v3p-hits > div')].map(d => d.innerText)")
        assert [x.split("\n")[0].replace(" ", "") for x in cells] == want, cells
        assert all("1 push" in x for x in cells), cells
        assert "16 games" in cells[2] and "games" not in cells[1], cells    # the short window says its real count
        shot(p, f"cards-nba-hits-push-{size['width']}")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_hub_overview_tiles_count_decided_results(browser, env, monkeypatch, size):
    """the hub's own Overview tiles (web/upgrade-hub.js) over the card's list: an integer line with pushes in the list"""
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        def fn2(doc):
            line = doc["record"]["offer"]["line"]
            ser = games(20, line)
            ser[1]["value"] = line
            ser[7]["value"] = line
            doc["history"]["series"] = ser
        patch_line(p, "nba", fn2)
        open_card(p, "nba", "Karl")
        p.wait_for_selector("#hub-detail .h-history-summary .h-tile", timeout=15000)
        tiles = p.evaluate("[...document.querySelectorAll('#hub-detail .h-history-summary .h-tile')].slice(0, 3).map(t => [t.querySelector('b').innerText.replace(/\\s+/g, ''), (t.querySelector('small') || {}).innerText || ''])")
        # L5: 1 push in the newest 5; L10: 2 pushes; L20: 2 pushes (indexes 1 and 7)
        dec = {5: 4, 10: 8, 20: 18}
        for (val, small), n in zip(tiles, (5, 10, 20)):
            assert val.endswith(f"/{dec[n]}"), (n, val, tiles)
            assert ("1 push" if n == 5 else "2 pushes") in small, (n, small)
        ks = p.locator("#hub-detail .h-insight-stats").inner_text()
        assert p.evaluate("ScoutV3.player.sample()")["shown"] == 20
        assert re.search(r"(Over|Under) [\d.]+\s*\d+/8", ks), ks
        shot(p, f"cards-nba-hubtiles-push-{size['width']}")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()
