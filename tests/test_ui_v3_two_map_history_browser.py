"""tm-1 two-map BO3 history on the v3 CS2 player card (web/v3/player.js tmhHtml), in a real browser against the real Handler with
fixture data only (no network, no production data). SCOUT_UI_V3=1 + SCOUT_TWO_MAP_HISTORY=1, 1280x900 and 375x812.

- the block sits under the 2-map combine, separate from the hub's L10, titled "Last N BO3s containing A + B" (map names from the
  picks), and every row (opponent, date, result, each map's value with its map number, total, Over / Under / Push) and the summary
  (average, median, hit rate, pushes) equal two_map_history.qualify on the same HLTV answer;
- a new pick or a new line updates it with no new request (one player-series GET per player);
- an older answer never stands for a newer pick or another player's card;
- a Map 1 line shows totals with no Over / Under; a whole line shows pushes; small samples say the count; 0 says 0;
- r5b: a Maps 1-2 row with the pair at maps 1 + 3 / 2 + 3 is shown as research context ('—' + screen-reader text, never in the hit
  rate / counts / pushes), the block says "K compared with the Maps 1-2 line, J at other map positions (research context)";
- the copy is exact, has no hedge word (card_grade_inputs.HEDGE) and no gendered word; no sideways scroll at 375 px;
- flag off: no block and no player-series request."""
import json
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
    must not count (missing kills, a duplicate row, a BO5, a BO1) and a BO3 with map 2 forfeited (maps 1 + 3 count without a
    Maps 1-2 line; a pair with the forfeited map is left out by reason)."""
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
        veto = list(maps) if i == 11 else None                         # r5: map 2 forfeited, the veto names it
        for n, m in enumerate(maps, 1):
            if i == 11 and n == 2:
                continue
            k = 12 + (i * 5 + n * 3) % 14 if not (i == 4 and n == 1) else None
            if nick == "mika7":
                k = 18 if k is not None else None                     # every total 36 = a push at the whole line 36.0
            hs = None if k is None else (k * 4) // 10
            r = (900000 + i, day, n, m, k, 15, hs, 13, 9, f"{tag}eam {i}", won, lost, fmt, ff, nums, veto)
            out.append(r)
            if i == 7:
                out.append(r)                                          # a duplicate database row
    return out


def loader(nick, team, since):
    return 4242, [r for r in series_rows(nick) if r[1] >= since]


def want(nick, a, b, stat="kills", scope="12", line=38.5):
    doc = T.build(series_rows(nick), date.today(), 4242)
    return T.qualify(doc["series"], a, b, stat, scope, line, excluded=doc["excluded"])


WHY_TEXT = {"selected_map_forfeited": "a selected map was forfeited", "not_bo3": "not a BO3", "cancelled": "the series was not completed",
            "incomplete": "a played map is missing from HLTV’s map list", "forfeit_ambiguous": "HLTV’s veto does not name the forfeited map"}


def left_text(lo, word):
    parts = [f"{lo[k]} series — " + (f"a selected map has no verified HLTV {word}" if k == "selected_map_missing_stats" else WHY_TEXT[k])
             for k in T.REASONS if lo.get(k)]
    return ("Left out of the last 12 months: " + " · ".join(parts) + ".") if parts else None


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
        ctx: [...b.querySelectorAll('[data-v3p-tm-ctx-stats] > div')].map(d => [d.querySelector('span').textContent, d.querySelector('b').textContent, (d.querySelector('small') || {}).textContent || '']),
        ctxRows: [...b.querySelectorAll('tbody tr[data-v3p-tm-ctx]')].map(tr => tr.dataset.v3pTmRow),
        split: (b.querySelector('[data-v3p-tm-split]') || {}).textContent || null,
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
    split = None
    if n and scope == "12":
        split = f"{w['prop_maps']} compared with the Maps 1-2 line, {w['other_positions']} at other map positions (research context)."
        notes.append(split)
    notes.append({"12": f"Maps 1-2 line: a series is compared when {A} and {B} were maps 1 and 2 (either order); a series where they were at other map positions is research context, never compared. A forfeited map that is not selected never leaves a series out; a forfeited selected map always does.",
                  "1": "Map 1 line: the selected-map total is never compared with a one-map line, so every row is research context: no Over / Under and no share over the line.",
                  "123": "Maps 1-3 line: the selected-map total is never compared with a three-map line, so every row is research context: no Over / Under and no share over the line."}[scope])
    lt = left_text(w["left_out"], "headshots" if stat == "hs" else "kills")
    if lt:
        notes.append(lt)
    assert got["notes"] == notes, got["notes"]
    assert got["split"] == split
    assert got["why"] == WHY
    if n:
        assert got["head"] == ["Series", A, B, "Selected-map total"] + ([f"At {float(line):g}"] if w["comparable"] else [])
        rows = []
        for r in w["rows"]:
            res = f"{r['result']} {r['won']}–{r['lost']}"
            cells = [f"{r['opp']}{day_text(r['date'])} · {res}", f"{r['a']}Map {r['an']}", f"{r['b']}Map {r['bn']}", str(r["total"])]
            lo_n, hi_n = sorted((r["an"], r["bn"]))
            ctx = f"—Maps {lo_n} and {hi_n}: not the prop’s maps, not compared"
            rows.append(cells + ([r["at"] or ctx] if w["comparable"] else []))
        assert got["rows"] == rows
        assert got["ctxRows"] == ([str(r["id"]) for r in w["rows"] if not r["prop_maps"]] if scope == "12" else [])
        if scope == "12":
            of = f"Selected-map total · {w['prop_maps']} compared series"
            stats = [["Average", w["avg"] or "—", of], ["Median", w["median"] or "—", of]]
        else:
            stats = [["Average", w["avg"], f"Selected-map total · {n} series"], ["Median", w["median"], "Selected-map total"]]
        if w["comparable"]:
            stats.append(["Over share", (w["hit_rate"] + "%") if w["hit_rate"] is not None else "—", f"Over {w['over']} of {w['over'] + w['under']} compared"])
            stats.append(["Pushes", str(w["push"]), "counted apart" if w["push"] else ""])
        assert got["stats"] == stats
        if scope == "12" and w["other_positions"]:
            oc = f"Research context · {w['other_positions']} series at other map positions, not compared"
            assert got["ctx"] == [["Context average", w["ctx_avg"], oc], ["Context median", w["ctx_median"], oc]]
        else:
            assert got["ctx"] == []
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
                w = check_block(p, "vargo", a, b, 38.5)
                ns[(a, b)] = (w["n"], w["prop_maps"], w["other_positions"])
        # cap, a small sample, and (r5b) every split: all compared, all research context, mixed (0 rows: test_no_series_says_0)
        assert 10 in {n for n, _, _ in ns.values()} and any(0 < n < 10 for n, _, _ in ns.values()), ns
        assert any(k == n for n, k, _ in ns.values()) and any(j == n for n, _, j in ns.values()) and any(k and j for _, k, j in ns.values()), ns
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
        assert w["push"] == w["prop_maps"] > 0 and w["hit_rate"] is None
        assert [r[-1] == "Push" for r in read_block(p)["rows"]] == [x["prop_maps"] for x in w["rows"]]   # r5b: a context 36 is no push
        fits(p)
        close(p)
        open_card(p, "cs2", "sable")                                               # Map 1 headshots 7.5: not compared
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        picks(p, "mirage", "inferno")
        wait_pair(p, "mirage", "inferno")
        w = check_block(p, "sable", "mirage", "inferno", 7.5, stat="hs", scope="1")
        assert not w["comparable"] and w["n"] > 0
        assert "At " not in " ".join(read_block(p)["head"]) and "Over share" not in read_block(p)["text"]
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
    from tests.test_two_map_history import REAL, TODAY, bo3
    env = on
    real = T.build([tuple(r) for r in REAL["rows"]], date.fromisoformat(REAL["today"]), REAL["hltv_id"])["series"]
    edge = T.series_of(bo3(1, 1, [("Mirage", 20, None), ("Nuke", 18, 8)]) + bo3(2, 2, [("Mirage", 14, 0), ("Nuke", 18, 8), ("Dust 2", 9, 3)])
                       + bo3(3, 3, [("Nuke", 9, 0), ("Mirage", 18, 7)]) + bo3(4, 4, [("Mirage", None, None), ("Nuke", 18, 8)])
                       + bo3(5, 5, [("Mirage", 17, 6), ("Inferno", 9, 2), ("Nuke", 16, 7)]) + bo3(6, 6, [("Nuke", 16, 6), ("Mirage", 17, 7)]))[0]
    ffx = json.loads((Path(__file__).parent / "fixtures" / "tmh_forfeits_extract.json").read_text())
    ex = []
    forfeits = T.series_of([tuple(r) for r in ffx["rows"]], excluded=ex)[0]          # r5: 280 forfeited series + 2 ambiguous
    real_doc = T.build([tuple(r) for r in REAL["rows"]], date.fromisoformat(REAL["today"]), REAL["hltv_id"])
    excluded = real_doc["excluded"] + ex + T.build(bo3(7, 7, [("Mirage", 20, 9), ("Nuke", 18, 8)], fmt="bo5", won=3, lost=0), TODAY, 1)["excluded"]
    pos = T.series_of([tuple(r) for r in json.loads((Path(__file__).parent / "fixtures" / "tmh_positions_extract.json").read_text())["rows"]])[0]
    series = real + edge + edge + forfeits + pos                    # the edge series twice: counted once; r5b: 205 real 2-1 BO3s
    keys = sorted({m["key"] for s in series for m in s["maps"]})
    cases = [(a, b, st, sc, ln) for a, b in itertools.permutations(keys, 2) for st in ("kills", "hs") for sc in ("1", "12", "123")
             for ln in ((33.5, 33, 12.5, 13) if sc == "12" else (33.5,))]
    c, p = page(browser, env, DESK, "dark")
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_function("window.ScoutV3 && ScoutV3.player && ScoutV3.player.tmQualify")
        got = p.evaluate("""([series, cases, ex]) => cases.map(([a, b, st, sc, ln]) => ScoutV3.player.tmQualify(series, a, b, st, sc, ln, 10, ex))""",
                         [series, cases, excluded])
        assert len(got) == len(cases) > 500
        n_push = n_hs = n_sc = n_lo = n_mixed = n_ctx_only = 0
        for case, g in zip(cases, got):
            w = T.qualify(series, *case, excluded=excluded)
            assert _json.loads(_json.dumps(w)) == g, (case, w, g)
            n_push += bool(w["push"])
            n_hs += case[2] == "hs" and w["n"] > 0
            n_sc += case[3] != "12" and w["n"] > 0
            n_lo += bool(w["left_out"])
            n_mixed += case[3] == "12" and w["prop_maps"] > 0 and w["other_positions"] > 0
            n_ctx_only += case[3] == "12" and w["prop_maps"] == 0 and w["other_positions"] > 0
        assert n_push and n_hs and n_sc and n_lo and n_mixed > 50 and n_ctx_only, (n_mixed, n_ctx_only)
        print("parity cases", len(cases), "mixed", n_mixed, "context only", n_ctx_only)
        assert any(set(g["left_out"]) & {"selected_map_forfeited"} for g in got) and any("forfeit_ambiguous" in g["left_out"] for g in got)
    finally:
        c.close()


# ---------------------------------------------------------------- r5: contrast (WCAG AA 4.5:1) of every text in the block
CONTRAST_JS = """() => {
  const parse = c => { const m = /rgba?\\(([^)]+)\\)/.exec(c || ''); if (!m) return null; const v = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number);
    return [v[0], v[1], v[2], v.length > 3 ? v[3] : 1]; };
  const over = (top, bot) => { const a = top[3] + bot[3] * (1 - top[3]); if (!a) return [0, 0, 0, 0];
    return [0, 1, 2].map(i => (top[i] * top[3] + bot[i] * bot[3] * (1 - top[3])) / a).concat([a]); };
  const bgOf = el => { let layers = []; for (let e = el; e; e = e.parentElement) { const b = parse(getComputedStyle(e).backgroundColor); if (b && b[3] > 0) { layers.push(b); if (b[3] >= 1) break; } }
    let c = [255, 255, 255, 1]; for (let i = layers.length - 1; i >= 0; i--) c = over(layers[i], c); return c; };
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const out = [];
  const root = document.querySelector('#hub-detail > .v3p-tmh');
  for (const el of root.querySelectorAll('*')) {
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!own) continue;
    const cs = getComputedStyle(el); if (cs.visibility === 'hidden' || cs.display === 'none' || el.closest('.sc-sr')) continue;
    const bg = bgOf(el), fg = over(parse(cs.color), bg);
    const L1 = lum(fg), L2 = lum(bg), r = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    out.push({tag: el.tagName, cls: el.className, text: [...el.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim().slice(0, 30),
      ratio: Math.round(r * 100) / 100, fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')'});
  }
  return out;
}"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["375", "1280"])
def test_every_text_in_the_block_meets_aa_contrast(browser, on, size, theme):
    """WCAG AA: every text node of the block (title, notes, header, cells, the Over / Under / Push cells, the stats, the 11 px
    small text, the source lines) is at least 4.5:1 against its composited background, dark and light, 1280 and 375 px"""
    env = on
    c, p = page(browser, env, size, theme)
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        seen = set()
        keys = ["anubis", "dust2", "mirage", "inferno", "ancient"]
        low_by, fg_by = {}, {}
        for a, b in [(x, y) for i, x in enumerate(keys) for y in keys[i + 1:]]:            # every pair: Over, Under, Push, notes
            picks(p, a, b)
            wait_pair(p, a, b)
            got = p.evaluate(CONTRAST_JS)
            assert got
            low = [g for g in got if g["ratio"] < 4.5]
            dark_bg = all(sum(int(x) for x in g["bg"][4:-1].split(",")) < 3 * 128 for g in got)
            assert dark_bg is (theme == "dark"), (theme, got[0])               # the theme under test is the one drawn
            assert not low, (theme, size["width"], low)
            seen |= {g["cls"] for g in got}
            for g in got:
                low_by[g["cls"]] = min(low_by.get(g["cls"], 99), g["ratio"])
                fg_by.setdefault(g["cls"], set()).add(g["fg"])
        close(p)
        open_card(p, "cs2", "mika7")                                               # Maps 1-2 kills 36.0: every total is a push
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        picks(p, "mirage", "inferno")
        wait_pair(p, "mirage", "inferno")
        got = p.evaluate(CONTRAST_JS)
        low = [g for g in got if g["ratio"] < 4.5]
        assert not low, (theme, size["width"], low)
        for g in got:
            seen.add(g["cls"])
            low_by[g["cls"]] = min(low_by.get(g["cls"], 99), g["ratio"])
            fg_by.setdefault(g["cls"], set()).add(g["fg"])
        assert {"sc-num h-at-over", "sc-num h-at-under", "sc-num h-at-push", "sc-num h-at-ctx"} <= seen, seen
        push = fg_by["sc-num h-at-push"]
        assert len(push) == 1 and not push & (fg_by["sc-num h-at-over"] | fg_by["sc-num h-at-under"] | fg_by["sc-num"]), push
        # the defect (RELEASES_1130): Over / Under read as the plain near-white text; each now has its own colour
        over, under, plain = fg_by["sc-num h-at-over"], fg_by["sc-num h-at-under"], fg_by["sc-num"]
        assert len(over) == len(under) == 1 and over != under and not (over | under) & plain, (over, under, plain)
        print(theme, size["width"], "lowest ratio by class", sorted(low_by.items(), key=lambda t: t[1]))
    finally:
        c.close()


# ---------------------------------------------------------------- r5b (owner 2026-11-30): selected-map positions on the page
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["375", "1280"])
def test_other_positions_are_shown_as_context_never_compared(browser, on, size, theme):
    """a Maps 1-2 card: a row with the pair at maps 1 + 3 or 2 + 3 shows its map numbers and total, '—' with the screen-reader
    text in the At column, and is outside the hit rate, the Over / Under counts and the pushes; the block says K compared, J
    context; the table fits (no sideways scroll) at 375 and 1280, light and dark"""
    env = on
    c, p = page(browser, env, size, theme)
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        keys = ["anubis", "dust2", "mirage", "inferno", "ancient"]
        mixed = 0
        for a, b in [(x, y) for i, x in enumerate(keys) for y in keys[i + 1:]]:
            w = want("vargo", a, b)
            if not (w["prop_maps"] and w["other_positions"]):
                continue
            picks(p, a, b)
            wait_pair(p, a, b)
            check_block(p, "vargo", a, b, 38.5)
            got = p.evaluate("""() => { const b = document.querySelector('#hub-detail > .v3p-tmh');
              return {ctx: [...b.querySelectorAll('tbody tr[data-v3p-tm-ctx]')].map(tr => ({at: tr.cells[4].className, vis: tr.cells[4].firstChild.textContent,
                       sr: tr.cells[4].querySelector('.sc-sr').textContent, maps: [tr.cells[1].querySelector('small').textContent, tr.cells[2].querySelector('small').textContent]})),
                      results: [...b.querySelectorAll('tbody td.h-at-over, tbody td.h-at-under, tbody td.h-at-push')].length}; }""")
            assert len(got["ctx"]) == w["other_positions"] and got["results"] == w["prop_maps"]
            for x in got["ctx"]:
                assert x["at"] == "sc-num h-at-ctx" and x["vis"] == "—" and x["sr"].endswith(": not the prop’s maps, not compared")
                assert sorted(x["maps"]) != ["Map 1", "Map 2"]
            assert w["over"] + w["under"] + w["push"] == w["prop_maps"] < w["n"]
            fits(p)
            mixed += 1
        assert mixed >= 1
        # a pair only ever at other positions: every row research context, no Over / Under / Push anywhere, hit rate '—'
        w = want("vargo", "anubis", "mirage")
        assert w["n"] == w["other_positions"] == 10 and w["prop_maps"] == 0
        picks(p, "anubis", "mirage")
        wait_pair(p, "anubis", "mirage")
        check_block(p, "vargo", "anubis", "mirage", 38.5)
        blk = read_block(p)
        assert len(blk["ctxRows"]) == 10 and not any(r[-1] in ("Over", "Under", "Push") for r in blk["rows"])
        assert blk["stats"][2] == ["Over share", "—", "Over 0 of 0 compared"] and blk["stats"][0][1] == "—"
        fits(p)
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            p.evaluate("document.querySelector('#hub-detail > .v3p-tmh').scrollIntoView()")
            p.wait_for_timeout(300)
            p.screenshot(path=str(SHOTS / f"tmh-ctx-{theme}-{size['width']}.png"))
        assert not p.errors, p.errors
    finally:
        c.close()


def test_no_series_says_0_and_draws_no_table(browser, on, monkeypatch):
    """no HLTV BO3 for the player: '0 qualifying series', no table, no stats, no split line"""
    monkeypatch.setattr(T, "LOADER", lambda nick, team, since: (4242, []))
    env = on
    c, p = page(browser, env, PHONE, "dark")
    try:
        open_card(p, "cs2", "vargo")
        p.wait_for_selector("#hub-detail > .v3p-tmh [data-v3p-tm-why]", timeout=20000)
        blk = read_block(p)
        assert blk["title"].startswith("BO3s containing ") and blk["notes"][0] == "0 qualifying series in the last 12 months."
        assert not blk["rows"] and not blk["stats"] and not blk["ctx"] and blk["split"] is None
        fits(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [360, 375])
def test_member_layout_table_fits_the_phone(browser, on, monkeypatch, width):
    """bugfix-1216: layout 3 (what members see; the tests above run the rollback layout): the table needs no sideways scroll"""
    from tests.test_ui_v3_card_layout3_browser import open3, tab3
    monkeypatch.delenv("SCOUT_CARD_LAYOUT", raising=False)
    c, p = page(browser, on, {"width": width, "height": 812}, "dark")
    try:
        open3(p, "cs2", "vargo")
        tab3(p, "maps")
        p.wait_for_selector("#hub-detail > .v3p-tmh .v3p-tmhtable", timeout=20000)
        p.wait_for_timeout(400)
        if os.environ.get("TMH_SHOTS"):
            p.locator("#hub-detail > .v3p-tmh").screenshot(path=str(SHOTS / f"tmh-l3-{width}.png"))
        fits(p)
    finally:
        c.close()
