"""tm-1 two-map BO3 history on the v3 CS2 player card (web/v3/player.js tmhHtml), in a real browser against the real Handler with
fixture data only (no network, no production data). SCOUT_UI_V3=1 + SCOUT_TWO_MAP_HISTORY=1, 1280x900 and 375x812.

- the block sits under the 2-map combine, separate from the hub's L10, titled "Last N BO3s containing A + B" (map names from the
  picks), and every row (opponent, date, result, each map's value with its map number, total, Over / Under / Push) and the summary
  (average, median, hit rate, pushes) equal two_map_history.qualify on the same HLTV answer;
- a new pick or a new line updates it with no new request (one player-series GET per player);
- an older answer never stands for a newer pick or another player's card;
- a Map 1 line shows totals with no Over / Under; a whole line shows pushes; small samples say the count; 0 says 0;
- the copy is exact, has no hedge word (card_grade_inputs.HEDGE) and no gendered word; no sideways scroll at 375 px;
- flag off: no block and no player-series request."""
import os
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

import card_grade_inputs
import two_map_history as T
from tests.test_ui_v3_player_browser import setup, page, open_card, close, search, DESK  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401

PHONE = {"width": 375, "height": 812}
SHOTS = Path(os.environ.get("TMH_SHOTS") or "")
NAMES = {"anubis": "Anubis", "dust2": "Dust 2", "mirage": "Mirage", "inferno": "Inferno", "ancient": "Ancient"}
P = ["Anubis", "Dust 2", "Mirage", "Inferno", "Ancient"]
WHY = "Selected-map history against today’s line — not closing-line performance and not a forecast. Informational only — not used in the grade."
GENDER = re.compile(r"\b(he|his|him|she|her|hers)\b", re.I)


def series_rows(nick, today=None):
    """HLTV-shaped rows (two_map_history._SQL) for one player: 60 BO3s rotating the pool, 2-0 every third series, plus the cases that
    must not count (missing kills, a duplicate row, a BO5, a forfeit, a BO1)."""
    today = today or date.today()
    tag = "O" if nick == "orlo" else "T"
    out = []
    for i in range(60):
        two = i % 3 == 0
        maps = [P[i % 5], P[(i + 1) % 5]] + ([] if two else [P[(i + 3) % 5]])
        if 50 <= i < 56:
            maps = ["Ancient", "Mirage"] + ([] if two else ["Dust 2"])      # a pair with a small sample (Ancient + Mirage)
        day = (today - timedelta(days=3 + i * 5)).isoformat()
        won, lost = (2, 0) if two else ((2, 1) if i % 2 else (1, 2))
        fmt = "bo5" if i == 9 else ("nuke" if i == 13 else (None if i % 4 == 0 else "bo3"))
        if i == 9:
            won, lost = 3, 0
        if i == 13:
            won, lost, maps = 13, 9, maps[:1]
        ff = 1 if i == 11 else 0
        nums = list(range(1, len(maps) + 1)) if i != 11 else [1, 3]
        for n, m in enumerate(maps, 1):
            k = 12 + (i * 7 + n * 5) % 14 if not (i == 4 and n == 1) else None
            if nick == "mika7":
                k = 18 if k is not None else None                     # every total 36 = a push at the whole line 36.0
            hs = None if k is None else (k * 4) // 10
            r = (900000 + i, day, nums[n - 1] if n - 1 < len(nums) else n, m, k, 15, hs, 13, 9, f"{tag}eam {i}", won, lost, fmt, ff, nums)
            out.append(r)
            if i == 7:
                out.append(r)                                          # a duplicate database row
    return out


def loader(nick, team, since):
    return 4242, [r for r in series_rows(nick) if r[1] >= since]


def want(nick, a, b, stat="kills", scope="12", line=38.5):
    doc = T.build(series_rows(nick), date.today(), 4242)
    return T.qualify(doc["series"], a, b, stat, scope, line)


@pytest.fixture
def on(env, monkeypatch):
    setup(env, monkeypatch, "dark")
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")
    monkeypatch.setattr(T, "LOADER", loader)
    return env


def tm(p):
    return p.locator("#hub-detail > .v3p-tmh")


def picks(p, a, b):
    p.locator("#hub-detail [data-v3p=clear]").click()
    p.locator(f'#hub-detail .v3p-map[data-v3p-map="{a}"]').click()
    p.locator(f'#hub-detail .v3p-map[data-v3p-map="{b}"]').click()


def read_block(p):
    return p.evaluate("""() => { const b = document.querySelector('#hub-detail > .v3p-tmh'); if (!b) return null;
      const t = b.querySelector('table');
      return {title: (b.querySelector('[data-v3p-tm-title]') || b.querySelector('h4')).textContent, pair: b.querySelector('[data-v3p-tm-pair]').dataset.v3pTmPair,
        notes: [...b.querySelectorAll('.v3p-tmh-note')].map(e => e.textContent), why: (b.querySelector('[data-v3p-tm-why]') || {}).textContent,
        head: t ? [...t.querySelectorAll('thead th')].map(e => e.textContent) : [],
        rows: t ? [...t.querySelectorAll('tbody tr')].map(tr => [...tr.cells].map(c => c.textContent)) : [],
        stats: [...b.querySelectorAll('[data-v3p-tm-stats] > div')].map(d => [d.querySelector('span').textContent, d.querySelector('b').textContent, (d.querySelector('small') || {}).textContent || '']),
        text: b.innerText}; }""")


def day_text(iso):
    return iso[:10]


def check_block(p, nick, a, b, line, period="Maps 1-2", stat="kills", scope="12"):
    w = want(nick, a, b, stat, scope, line)
    got = read_block(p)
    A, B = NAMES[a], NAMES[b]
    n = w["n"]
    assert got["pair"] == f"{a}+{b}"
    assert got["title"] == (f"Last {n} BO3s containing {A} + {B}" if n > 1 else f"Last 1 BO3 containing {A} + {B}" if n == 1 else f"BO3s containing {A} + {B}")
    notes = []
    if n == 0:
        notes.append("0 qualifying series in the last 12 months.")
    elif n < 10:
        notes.append(f"Only {n} qualifying series in the last 12 months.")
    notes.append({"12": f"Maps 1-2 line: a series counts when {A} and {B} were maps 1 and 2 (either order).",
                  "1": "Map 1 line: a two-map total is not compared with a one-map line, so no Over / Under is shown.",
                  "123": "Maps 1-3 line: a two-map total is not compared with a three-map line, so no Over / Under is shown."}[scope])
    assert got["notes"] == notes, got["notes"]
    assert got["why"] == WHY
    if n:
        assert got["head"] == ["Series", A, B, "Total"] + ([f"At {float(line):g}"] if w["comparable"] else [])
        rows = []
        for r in w["rows"]:
            res = f"{r['result']} {r['won']}–{r['lost']}"
            cells = [f"{r['opp']}{day_text(r['date'])} · {res}", f"{r['a']}Map {r['an']}", f"{r['b']}Map {r['bn']}", str(r["total"])]
            rows.append(cells + ([r["at"]] if w["comparable"] else []))
        assert got["rows"] == rows
        stats = [["Average", w["avg"], f"{n} series"], ["Median", w["median"], ""]]
        if w["comparable"]:
            stats.append(["Hit rate", (w["hit_rate"] + "%") if w["hit_rate"] is not None else "—", f"Over {w['over']} of {w['over'] + w['under']}"])
            stats.append(["Pushes", str(w["push"]), "counted apart" if w["push"] else ""])
        assert got["stats"] == stats
    else:
        assert not got["rows"]
    text = got["text"]
    assert not card_grade_inputs.HEDGE.search(text), card_grade_inputs.HEDGE.search(text)
    assert not GENDER.search(text), GENDER.search(text)
    for bad in ("undefined", "NaN", "null", "tonight"):
        assert bad not in text, bad
    return w


def wait_pair(p, a, b):
    p.wait_for_function(f"(() => {{ const b = document.querySelector('#hub-detail > .v3p-tmh [data-v3p-tm-pair]'); return b && b.dataset.v3pTmPair === '{a}+{b}' && b.querySelector('[data-v3p-tm-why]'); }})()", timeout=15000)


def fits(p):
    """no sideways scroll; the block and its table inside the card"""
    no_h_scroll(p)
    over = p.evaluate("""(() => { const box = document.getElementById('hub-detail').getBoundingClientRect();
      return [...document.querySelectorAll('#hub-detail > .v3p-tmh, #hub-detail > .v3p-tmh *')].filter(e => e.getBoundingClientRect().right > box.right + 1)
        .map(e => e.tagName + '.' + e.className); })()""")
    assert not over, over
    wrap = p.evaluate("(() => { const w = document.querySelector('#hub-detail > .v3p-tmh .v3p-tablewrap'); return w ? [w.scrollWidth, w.clientWidth] : null; })()")
    if wrap:
        assert wrap[0] <= wrap[1] + 1, wrap                                       # the table fits: no scroll inside its box either


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["375", "1280"])
def test_history_rows_summary_picks_and_line(browser, on, size):
    env = on
    c, p = page(browser, env, size, "dark")
    reqs = []
    p.on("request", lambda r: reqs.append(r.url) if "/api/upgrade/player-series" in r.url else None)
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        # under the combine, its own block (the hub's L10 untouched)
        assert p.evaluate("document.querySelector('#hub-detail > .v3p-tmh').previousElementSibling.classList.contains('v3p-maps')")
        assert p.locator("#hub-detail .v3p-maps .v3p-tmh-in").count() == 0
        sel = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-map[aria-pressed=true]')].map(b => b.dataset.v3pMap)")
        assert len(sel) == 2
        check_block(p, "vargo", sel[0], sel[1], 38.5)
        fits(p)
        # every pair: the page equals two_map_history.qualify; a small sample and a 10-series cap both occur
        ns = {}
        keys = ["anubis", "dust2", "mirage", "inferno", "ancient"]
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                picks(p, a, b)
                wait_pair(p, a, b)
                ns[(a, b)] = check_block(p, "vargo", a, b, 38.5)["n"]
        assert {10, 0} <= set(ns.values()) and any(0 < n < 10 for n in ns.values()), ns      # cap, zero and a small sample
        # the order of the picks is the order of the columns
        picks(p, "dust2", "anubis")
        wait_pair(p, "dust2", "anubis")
        check_block(p, "vargo", "dust2", "anubis", 38.5)
        fits(p)
        # a new line (the hub's line select: the goblin 34.5 row of the same player) - the block follows, same player, no new request
        opts = p.evaluate("[...document.querySelectorAll('#hub-card-line option')].map(o => [o.value, o.textContent])")
        gob = [v for v, t in opts if "34.5" in t]
        assert gob, opts
        p.select_option("#hub-card-line", gob[0])
        p.wait_for_function("document.querySelector('#hub-decision .v3p-lh b') && document.querySelector('#hub-decision .v3p-lh b').textContent === '34.5'", timeout=15000)
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=15000)
        sel = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-map[aria-pressed=true]')].map(b => b.dataset.v3pMap)")
        wait_pair(p, sel[0], sel[1])
        w = check_block(p, "vargo", sel[0], sel[1], 34.5)
        assert w["comparable"] and read_block(p)["head"][-1] == "At 34.5"
        assert len(reqs) == 1, reqs                                                # one GET for the player, whatever the picks / line
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            p.evaluate("document.querySelector('#hub-detail > .v3p-tmh').scrollIntoView()")
            p.wait_for_timeout(300)
            p.screenshot(path=str(SHOTS / f"tmh-{size['width']}.png"))
        assert p.locator("#hub-detail > .v3p-tmh").count() == 1
        assert not p.errors, p.errors
    finally:
        c.close()


def test_whole_line_pushes_and_map_1_line_has_no_over_under(browser, on):
    env = on
    c, p = page(browser, env, PHONE, "light")
    try:
        open_card(p, "cs2", "mika7")                                               # Maps 1-2 kills 36.0: every total is 36
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        picks(p, "mirage", "inferno")
        wait_pair(p, "mirage", "inferno")
        w = check_block(p, "mika7", "mirage", "inferno", 36.0)
        assert w["push"] == w["n"] > 0 and w["hit_rate"] is None
        assert all(r[-1] == "Push" for r in read_block(p)["rows"])
        fits(p)
        close(p)
        open_card(p, "cs2", "sable")                                               # Map 1 headshots 7.5: not compared
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        picks(p, "mirage", "inferno")
        wait_pair(p, "mirage", "inferno")
        w = check_block(p, "sable", "mirage", "inferno", 7.5, stat="hs", scope="1")
        assert not w["comparable"] and w["n"] > 0
        assert "At " not in " ".join(read_block(p)["head"]) and "Hit rate" not in read_block(p)["text"]
        assert "Over" not in " ".join(c for r in read_block(p)["rows"] for c in r)
        fits(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["375", "1280"])
def test_an_older_answer_never_replaces_a_newer_pick_or_another_card(browser, on, size):
    env = on
    c, p = page(browser, env, size, "dark")
    held = []
    p.route("**/api/upgrade/player-series*", lambda route: held.append(route))
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm=loading]", timeout=20000)
        assert len(held) == 1
        # the member changes the picks twice while the read is still running
        picks(p, "mirage", "ancient")
        picks(p, "inferno", "dust2")
        assert p.locator("#hub-detail > .v3p-tmh [data-v3p-tm=loading]").count() == 1
        held[0].continue_()
        wait_pair(p, "inferno", "dust2")
        check_block(p, "vargo", "inferno", "dust2", 38.5)
        # another player's card while the first player's answer is still out: the late answer never lands on it
        close(p)
        held.clear()
        open_card(p, "cs2", "orlo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm=loading]", timeout=20000)
        assert len(held) == 1 and "player-series" in held[0].request.url
        held[0].continue_()
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        sel = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-map[aria-pressed=true]')].map(b => b.dataset.v3pMap)")
        check_block(p, "orlo", sel[0], sel[1], float(p.locator("#hub-decision .v3p-lh b").inner_text()))
        assert read_block(p)["rows"] and all(r[0].startswith("Oeam ") for r in read_block(p)["rows"])   # orlo's opponents only, never vargo's
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_failed_read_shows_a_retry_never_zero(browser, on, monkeypatch):
    env = on
    calls = []

    def down(nick, team, since):
        calls.append(1)
        raise TimeoutError("timed out")
    monkeypatch.setattr(T, "LOADER", down)
    c, p = page(browser, env, PHONE, "dark")
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm=error]", timeout=20000)
        assert "0 qualifying" not in tm(p).inner_text() and "HLTV series did not load." in tm(p).inner_text()
        assert p.locator("#hub-detail > .v3p-tmh [data-v3p=tm-retry]").count() == 1
        assert not p.errors, p.errors
    finally:
        c.close()


def test_fewer_than_two_maps_shows_nothing_and_flag_off_makes_no_request(browser, env, monkeypatch):
    setup(env, monkeypatch, "dark")
    monkeypatch.setattr(T, "LOADER", loader)
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", "1")
    c, p = page(browser, env, PHONE, "dark")
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        p.locator("#hub-detail [data-v3p=clear]").click()
        assert tm(p).count() == 0
        p.locator('#hub-detail .v3p-map[data-v3p-map="mirage"]').click()
        assert tm(p).count() == 0
        p.locator('#hub-detail .v3p-map[data-v3p-map="inferno"]').click()
        wait_pair(p, "mirage", "inferno")
    finally:
        c.close()
    monkeypatch.delenv("SCOUT_TWO_MAP_HISTORY")
    import server
    server._RESULTS.clear()
    import hltv
    monkeypatch.setattr(hltv, "_CACHE", {})
    c, p = page(browser, env, PHONE, "dark")
    reqs = []
    p.on("request", lambda r: reqs.append(r.url) if "/api/upgrade/player-series" in r.url else None)
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail .v3p-pooled", timeout=20000)
        p.wait_for_timeout(500)
        assert tm(p).count() == 0 and not reqs
        assert "BO3s containing" not in p.locator("#hub-detail").inner_text()
    finally:
        c.close()


def test_page_rule_equals_the_server_rule_on_real_and_edge_series(browser, on):
    """ScoutV3.player.tmQualify (what the page draws) == two_map_history.qualify, on the real HLTV extract (player 284) plus edge
    series (no headshot row, 0 headshots with 12+ kills, a real 0, missing kills, a whole-line push), every pair of its maps, both
    stats, all three scopes, .5 and whole lines"""
    import itertools
    import json as _json
    from tests.test_two_map_history import REAL, bo3
    env = on
    real = T.build([tuple(r) for r in REAL["rows"]], date.fromisoformat(REAL["today"]), REAL["hltv_id"])["series"]
    edge = T.series_of(bo3(1, 1, [("Mirage", 20, None), ("Nuke", 18, 8)]) + bo3(2, 2, [("Mirage", 14, 0), ("Nuke", 18, 8), ("Dust 2", 9, 3)])
                       + bo3(3, 3, [("Nuke", 9, 0), ("Mirage", 18, 7)]) + bo3(4, 4, [("Mirage", None, None), ("Nuke", 18, 8)])
                       + bo3(5, 5, [("Mirage", 17, 6), ("Inferno", 9, 2), ("Nuke", 16, 7)]) + bo3(6, 6, [("Nuke", 16, 6), ("Mirage", 17, 7)]))[0]
    series = real + edge + edge                                     # the edge series twice: counted once
    keys = sorted({m["key"] for s in series for m in s["maps"]})
    cases = [(a, b, st, sc, ln) for a, b in itertools.permutations(keys, 2) for st in ("kills", "hs") for sc in ("1", "12", "123")
             for ln in ((33.5, 33, 12.5, 13) if sc == "12" else (33.5,))]
    c, p = page(browser, env, DESK, "dark")
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_function("window.ScoutV3 && ScoutV3.player && ScoutV3.player.tmQualify")
        got = p.evaluate("""([series, cases]) => cases.map(([a, b, st, sc, ln]) => ScoutV3.player.tmQualify(series, a, b, st, sc, ln, 10))""",
                         [series, cases])
        assert len(got) == len(cases) > 500
        n_push = n_hs = n_sc = 0
        for case, g in zip(cases, got):
            w = T.qualify(series, *case)
            assert _json.loads(_json.dumps(w)) == g, (case, w, g)
            n_push += bool(w["push"])
            n_hs += case[2] == "hs" and w["n"] > 0
            n_sc += case[3] != "12" and w["n"] > 0
        assert n_push and n_hs and n_sc
    finally:
        c.close()


def test_long_opponent_names_fit_at_375_on_a_whole_line(browser, on, monkeypatch):
    """review 2026-11-30: real HLTV team names run long ("Rhyno Esports Academy Club", "Nemiga Gaming International"); at 375 px
    with Dust 2 + Mirage and the whole line 36.0 the table still fits its box and the page has no sideways scroll."""
    long_names = ["Rhyno Esports Academy Club International", "Nemiga Gaming", "SuperLongOrganisationNameWithoutAnySpaces"]

    def long_loader(nick, team, since):
        rows = [r for r in series_rows(nick) if r[1] >= since]
        return 4242, [r[:9] + (long_names[r[0] % 3],) + r[10:] for r in rows]
    monkeypatch.setattr(T, "LOADER", long_loader)
    env = on
    c, p = page(browser, env, PHONE, "light")
    try:
        open_card(p, "cs2", "mika7")                                               # Maps 1-2 kills 36.0
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        picks(p, "dust2", "mirage")
        wait_pair(p, "dust2", "mirage")
        b = read_block(p)
        assert b["rows"] and any(r[0].startswith(long_names[2]) for r in b["rows"]), b["rows"]
        assert b["head"][-1] == "At 36", b["head"]
        fits(p)
        assert not p.errors, p.errors
    finally:
        c.close()
