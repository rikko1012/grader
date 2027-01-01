"""cl-7 / cl-8 card layout 3 (web/v3/player.js, web/v3/player3.css; owner structural brief 2026-12-03 + "each card catered to its
game"): the selection beside one research view at a time, with a research tab made of each game's own measures. Display only, off by
default (?card=3 / localStorage 'scout-card-layout'). Real Handler, fixture data only, 390x844 and 1280x900.

Checks: off by default; every control, panel and section heading of the default card is still reachable on some layout-3 tab (the
old-to-new checklist, written to V3_SHOTS as JSON); one view at a time; the game tab per sport (CS2 sides and setting, LoL lane and
team, Dota heroes and lanes, NBA minutes, NFL workload; soccer and tennis get the profile under Results); numbers on the game tab
equal the doc's; no status words; no sideways scroll; no script errors."""
import json
import os
import re

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, DESK, setup, page, open_card, close, tab, shot, vis, search
from tests import test_dota_cards_browser as dcb
from tests.test_dota_cards import entry

L3_ON = "localStorage.setItem('scout-card-layout', '3')"
INIT = "try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-card-layout','3')}catch(e){}"
HEDGE = ("questionable", "day-to-day", "day_to_day", "unconfirmed", "uncertain", "not validated", "undefined", "nan%", "null")
SIZES = [PHONE, DESK]
IDS = ["390", "1280"]
VIEWS = {"results": "#hub-detail > .v3p-top2", "maps": "#hub-detail > .v3p-maps", "game": "#hub-detail > .v3p-game3", "evidence": "#hub-detail > .v3p-evfull3"}


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def l3_page(browser, env, size, theme="dark"):
    # Seed the returning member before navigation. Reloading an active board
    # cancels its queued reads while WebKit is tearing down the first page.
    c = context(browser, env, size)
    p = c.new_page()
    p.add_init_script(f"localStorage.setItem('scout-theme',{json.dumps(theme)});"
                      f"{L3_ON};localStorage.setItem('scout-tour-v1','seen')")
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def ready3(p):
    p.wait_for_selector("#hub-detail.v3p-l3 .v3p-c2:not(.is-loading)", timeout=20000)
    p.wait_for_timeout(500)


def open3(p, sport, q):
    """open one card under layout 3 (the shared open_card waits for a block the Results view does not show)"""
    search(p, "")
    p.wait_for_timeout(200)
    p.locator(f"#hub-sports [data-id={sport}]").click()
    p.wait_for_function(f"[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('{sport}'))")
    search(p, q)
    p.wait_for_timeout(300)
    p.locator("#hub-rows tr[data-record] .h-player").first.click()
    ready3(p)


def tabs3(p):
    return p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => [b.dataset.v3pTab, b.textContent.trim()])")


def tab3(p, name):
    p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{name}"]').click()
    p.wait_for_function(f"document.querySelector('#hub-detail').dataset.v3tab === '{name}'", timeout=20000)
    p.wait_for_timeout(350)


def doc_of(p):
    """the line doc the card is drawn from, re-read from the same URL (the server answers from its snapshot)"""
    return p.evaluate("""(async () => { const id = document.getElementById('hub-detail').dataset.id || '';   /* the open card's own read: its nearest props are read ahead after it */
      const all = performance.getEntriesByType('resource').map(e => e.name).filter(n => n.includes('/api/upgrade/line?'));
      const u = all.filter(n => id.includes(new URL(n).searchParams.get('id'))).pop() || all[0];
      return u ? await (await fetch(u)).json() : null; })()""")


def text(p, sel="#hub-detail"):
    return p.locator(sel).first.inner_text()


def written(p, sel="#hub-detail"):
    """The text as it is written and as a screen reader gets it (textContent), one space between pieces: a label the
    style sheet draws in capitals is still checked for its real wording. Same guard as text(), not a looser one."""
    return " ".join(p.locator(sel).first.evaluate("""e => { const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), out = [];
      while (w.nextNode()) { const el = w.currentNode.parentElement;
        if (el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden' && w.currentNode.textContent.trim()) out.push(w.currentNode.textContent.trim()); }
      return out.join(' '); }""").split())


def clean(p):
    low = text(p).casefold()
    for w in HEDGE:
        assert w not in low, w
    no_h_scroll(p)
    assert not p.errors, p.errors


# ---------------------------------------------------------------- the default and its rollback
def test_layout3_is_the_member_default_and_env_1_is_the_rollback(browser, env, monkeypatch):
    """Owner 2026-12-04 "Deploy the update": with no switch set and nothing stored in the browser a card opens in layout 3;
    SCOUT_CARD_LAYOUT=1 sends the earlier head byte for byte; ?card=1 still picks the earlier card for one browser."""
    import ui_v3
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "1")
    old = ui_v3.head("cs2")[0]
    assert b"scoutCardDefault" not in old
    monkeypatch.delenv("SCOUT_CARD_LAYOUT")
    # ct-1204: layout 3 also preloads its two card fonts after the stylesheet (tests/test_card_speed_1204.py)
    pre = (b'<link rel="preload" href="/v3/font/manrope-latin.woff2" as="font" type="font/woff2" crossorigin>'
           b'<link rel="preload" href="/v3/font/inter-latin.woff2" as="font" type="font/woff2" crossorigin>')
    first = b"window.scoutV3=true;window.scoutCardUI={firstBoard:true};"
    assert old.count(first) == 1
    assert ui_v3.card_layout() == "3" and ui_v3.head("cs2")[0] == old.replace(first, first + b"window.scoutCardDefault='3';") + pre
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "9")
    assert ui_v3.card_layout() == "3"
    monkeypatch.delenv("SCOUT_CARD_LAYOUT")
    setup(env, monkeypatch, "dark")
    monkeypatch.delenv("SCOUT_CARD_LAYOUT", raising=False)
    c, p = page(browser, env, DESK, "dark")
    try:
        assert p.evaluate("localStorage.getItem('scout-card-layout')") is None
        open3(p, "cs2", WANT["cs2"][0])
        assert p.locator("#hub-detail.v3p-l3 .v3p-tabs3").count() == 1
        clean(p)
        p.goto(env.url + "/?card=1#all-sports")
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        open_card(p, "cs2", WANT["cs2"][0])
        assert p.locator("#hub-detail.v3p-l3").count() == 0
    finally:
        c.close()


def test_layout3_is_off_by_default(browser, env, monkeypatch):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, DESK, "dark")
    try:
        open_card(p, "cs2", WANT["cs2"][0])
        assert p.locator("#hub-detail.v3p-l3").count() == 0
        assert p.locator("#hub-detail .v3p-tabs3, #hub-detail .v3p-game3, #hub-detail .v3p-g3").count() == 0
        assert vis(p, "#hub-detail .h-card-tabs")
    finally:
        c.close()


# ---------------------------------------------------------------- old-to-new checklist
SIG = """(() => { const box = document.getElementById('hub-detail'), out = new Set();
  for (const e of box.querySelectorAll('*')) {
    if (!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')) continue;
    if (e.closest('.v3p-dock')) continue;
    if (e.dataset && e.dataset.hub) out.add('control:' + e.dataset.hub + (e.dataset.hub === 'card-tab' ? ':' + e.dataset.id : ''));
    if (e.matches('details.h-fx[data-fx]')) out.add('panel:' + e.dataset.fx);
    if (e.tagName === 'SELECT') out.add('select:' + e.id);
    if (e.tagName === 'SUMMARY') out.add('fold:' + e.textContent.trim().replace(/[0-9.]+/g, '#').slice(0, 36));
    if (/^H[45]$/.test(e.tagName) && e.closest('#hub-card-body')) out.add('section:' + e.textContent.trim().replace(/[0-9.]+/g, '#').slice(0, 36));
  }
  return [...out].sort(); })()"""
# a default-card feature that layout 3 answers with its own block: {feature: selector that must exist under layout 3}
MOVED = {
    "control:card-tab:overview": '#hub-detail .v3p-tabs3 [data-v3p-tab="results"]', "control:card-tab:lines": '#hub-detail .v3p-tabs3 [data-v3p-tab="lines"]',
    "control:card-tab:stats": '#hub-detail .v3p-tabs3 [data-v3p-tab="stats"]', "control:card-tab:ask": '#hub-detail .v3p-tabs3 [data-v3p-tab="ask"]',
    "control:history-n": "#hub-detail .v3p-c2__seg [data-v3p-n]",                 # L5 / L10 / L20 on the results chart
    # cl-9: the hub's own results panel no longer repeats under Evidence; the Results chart answers each part of it
    "control:history-window": "#hub-detail .v3p-c2__seg [data-v3p-n]",
    "fold:View dates and results": "#hub-detail .v3p-c2 details.v3p-c2__tbl > summary",
}
MOVED_PREFIX = {"section:Last # ": "#hub-detail .v3p-c2 h4"}                       # 'Last N results / games · side line' = 'Recent results'


def signatures(p, tabs, click):
    out = set()
    for t in tabs:
        click(p, t)
        p.wait_for_timeout(250)
        out |= set(p.evaluate(SIG))
    return out


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_layout3_keeps_every_feature(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    report = {}
    try:
        before = {}
        for sport, (q, _) in WANT.items():
            open_card(p, sport, q)
            before[sport] = signatures(p, ("overview", "lines", "stats", "ask"), tab)
            tab(p, "overview")
            close(p)
        p.evaluate(L3_ON)
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        for sport, (q, _) in WANT.items():
            open3(p, sport, q)
            names = [t for t, _ in tabs3(p)]
            after = signatures(p, names, tab3)
            lost, moved = [], []
            for s in sorted(before[sport] - after):
                now = MOVED.get(s) or next((v for k, v in MOVED_PREFIX.items() if s.startswith(k)), None)
                if now and p.locator(now).count() > 0:
                    moved.append({"feature": s, "now": now})
                else:
                    lost.append(s)
            report[sport] = {"kept": len(before[sport] & after), "moved": moved, "lost": lost, "tabs": names}
            assert not lost, (sport, lost)
            tab3(p, "results")
            assert p.locator("#hub-card-line option").count() >= 1
            assert p.locator("#hub-decision .h-side-toggle button").count() == 2
            for sel in ("#hub-detail .h-card-head .h-star", "#hub-detail [data-hub=card-close]"):
                assert vis(p, sel), (sport, sel)
            assert p.locator("#hub-decision [data-hub=detail-add]").count() or p.locator("#hub-decision .h-dec-act small, #hub-decision .h-dec-note").count(), sport
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()
        if os.environ.get("V3_SHOTS"):
            os.makedirs(os.environ["V3_SHOTS"], exist_ok=True)
            with open(os.path.join(os.environ["V3_SHOTS"], f"l3-feature-checklist-{size['width']}.json"), "w", encoding="utf-8") as f:
                json.dump(report, f, indent=1)


# ---------------------------------------------------------------- one view at a time + the game tab, per sport
GAME = {"cs2": "Sides & setting", "lol": "Lane & team", "nba": "Minutes"}
PANELS = {"cs2": ("cs2-hltv", "cs2-env", "cs2-rank-band", "cs2-mates"), "lol": ("lol-model",), "nba": ("sp-usage", "sp-splits", "sp-matchup"), "nfl": ("sp-usage", "sp-splits", "sp-matchup")}


@pytest.mark.parametrize("size", SIZES, ids=IDS)
@pytest.mark.parametrize("sport", ["cs2", "lol", "nba", "nfl"])
def test_layout3_views_and_game_tab(browser, env, monkeypatch, sport, size):
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, size)
    try:
        open3(p, sport, WANT[sport][0])
        doc = doc_of(p)
        r = doc["record"]
        names = dict(tabs3(p))
        assert list(names)[0] == "results" and "evidence" in names and {"lines", "stats", "ask"} <= set(names)
        assert ("maps" in names) == (sport == "cs2")
        assert ("duo" in names) == (sport == "cs2")
        assert "game" in names, names
        if sport in GAME:
            assert names["game"] == GAME[sport]
        # the selection leads with the side and the line; the hub's own controls are the controls
        lead = text(p, "#hub-decision .v3p-sel3 h4")
        assert str(r["offer"]["line"]) in lead and lead.split()[0] in ("Over", "Under"), lead
        # one view at a time
        for t in names:
            tab3(p, t)
            for k, sel in VIEWS.items():
                if p.locator(sel).count():
                    want = k == t or (k == "game" and t == "results" and p.locator(sel + ".is-inline").count() > 0)
                    assert vis(p, sel) == want, (sport, t, k)
            extra = t in ("study", "conditions", "matchup", "history", "role", "odds", "weather", "shooting", "court", "lineups")
            assert vis(p, "#hub-card-body") == (not extra and t not in ("results", "maps", "duo")), (sport, t)
            assert vis(p, "#hub-detail > .v3p-extra") == extra
            if extra:
                assert vis(p, f'#hub-detail > .v3p-extra[data-panel="{t}"]')
            assert vis(p, "#hub-detail > .v3p-duo") == (t == "duo")
            no_h_scroll(p)
        # the game tab: this game's own measures
        tab3(p, "game")
        g = text(p, "#hub-detail > .v3p-game3")
        shown = p.evaluate("[...document.querySelectorAll('#hub-card-body details.h-fx')].filter(e => e.getClientRects().length).map(e => e.dataset.fx)")
        assert set(shown) <= set(PANELS[sport]) and shown, (sport, shown)
        for fx in shown:
            assert p.locator(f'#hub-card-body details.h-fx[data-fx="{fx}"]').first.evaluate("e => e.open"), fx
        if sport == "cs2":
            hl = doc["cs2_card"]["hltv"]
            assert "CT side rating" in written(p, "#hub-detail > .v3p-game3") and f"{hl['ct_rating']:.2f}" in g and f"{hl['t_rating']:.2f}" in g
            assert f"{hl['maps']} maps" in g and "HLTV" in g
            assert "BO3.gg" not in text(p)
        if sport == "lol":
            tw = doc["lol_card"]["team_win"]
            assert "Top lane" in g and f"{tw['elo'] * 100:.1f}%" in g and "In the projection" in g
            assert f"{tw['market']['p'] * 100:.1f}%" in g and "not in the grade" in g
            assert p.locator("#hub-detail > .v3p-pool2").count() == 0          # no champion on file in this fixture: no empty strip
        if sport in ("nba", "nfl"):
            S = doc["sports_card"]
            part = [x for x in S["games"] if x["pl"] and isinstance(x["p"], (int, float))]
            assert r["player"]["role"] in g
            if part:
                w = part[:10]
                assert f"{sum(x['p'] for x in w) / len(w):.1f}" in g and f"Last {len(w)} games played" in g
                cols = p.locator("#hub-detail .v3p-o3__col").count()
                assert cols == min(10, len([x for x in part if isinstance(x["v"], (int, float))]))
                over = len([x for x in part[:10] if x["v"] > r["offer"]["line"]])
                assert p.locator("#hub-detail .v3p-o3__bar.is-over").count() == over
                p.locator("#hub-detail .v3p-o3 details summary").click()
                assert p.locator("#hub-detail .v3p-o3 tbody tr").count() == cols
            else:                                                             # no opportunity number saved: no chart, never a row of zeros
                assert names["game"] == "Splits" and p.locator("#hub-detail .v3p-o3").count() == 0
        clean(p)
        shot(p, f"l3-{sport}-{size['width']}-game")
        # the game tab keeps its place when the member changes side, and Stats is a different view on the same hub tab
        if p.locator('#hub-decision .h-side-toggle button[aria-pressed="false"]:not([disabled])').count():
            p.locator('#hub-decision .h-side-toggle button[aria-pressed="false"]').first.click()
            p.wait_for_timeout(400)
            assert p.evaluate("document.querySelector('#hub-detail').dataset.v3tab") == "game"
        tab3(p, "stats")
        assert not vis(p, "#hub-detail > .v3p-game3") and vis(p, "#hub-detail > .v3p-res3")
        tab3(p, "results")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_layout3_soccer_and_tennis_profile(browser, env, expansion, monkeypatch, size):  # noqa: F811
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script(INIT % "dark")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + "/#scout/board?sport=soccer")
        # Tennis fixture has a surface but no format: the heading must not promise absent facts.
        for sport, want in (("soccer", ("Role and minutes", "Forward", "Minutes")), ("tennis", ("Surface and player context", "Surface", "Hard"))):
            if sport == "tennis":
                p.locator('#hub-sports [data-id="tennis"]').click()
                p.wait_for_function("document.querySelector('#hub-rows').textContent.includes('Aces')")
            p.wait_for_selector("#hub-rows .h-player", timeout=30000)
            p.locator("#hub-rows .h-player").first.click()
            ready3(p)
            names = [t for t, _ in tabs3(p)]
            assert "game" not in names and "maps" not in names, names         # a value list and a few facts: a strip, not an empty tab
            g = written(p, "#hub-detail > .v3p-game3.is-inline")       # the written text: tile labels are drawn in capitals
            for w in want:
                assert w in g, (sport, w, g)
            assert p.locator("#hub-detail .v3p-c2__bar").count() > 0
            assert p.locator("#hub-detail [data-hub=detail-add]").count() == 0   # view-only stays view-only
            assert p.locator("#hub-decision .h-dec-chance.is-void").count() == 1 and not vis(p, "#hub-decision .h-dec-chance")   # no grid of dashes
            if sport == "soccer":
                # A full-match price can be paired with regulation-only history.
                assert doc_of(p)["record"]["market"]["period"] == "full_game"
                for sel in (".v3p-c2__ctx", ".mp-form header"):
                    assert "Regulation time" in text(p, "#hub-detail " + sel)
            # the date labels under the bars never overlap
            assert p.evaluate("""(() => { const xs = [...document.querySelectorAll('#hub-detail .v3p-c2__bar small')].filter(e => getComputedStyle(e).visibility !== 'hidden')
              .map(e => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); }).sort((a, b) => a.left - b.left);
              return xs.every((r, i) => !i || r.left >= xs[i - 1].right - 1); })()"""), sport
            clean(p)
            shot(p, f"l3-{sport}-{size['width']}-results")
            p.locator("#hub-detail [data-hub=card-close]").first.click()
            p.wait_for_function("document.getElementById('hub-card').hidden")
    finally:
        c.close()


HEROES = ["Anti-Mage", "Crystal Maiden", "Juggernaut", "Anti-Mage", "Invoker"]


@pytest.mark.parametrize("size", [dcb.PHONE, dcb.DESK], ids=["390", "desk"])
def test_layout3_dota_heroes_and_lanes(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.delenv("SCOUT_DOTA_CARD_DATA", raising=False)
    ent = entry(series=8, early_days=3)
    ent["rows"] = [r[:6] + (HEROES[i % len(HEROES)],) + r[7:] for i, r in enumerate(ent["rows"])]
    dcb.board(monkeypatch, ent)
    c = context(browser, env, size)
    c.add_init_script(INIT % "dark")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + "/#/board?sport=dota")
        p.locator('[data-hub="sport"][data-id="dota"]').click()
        row = p.locator("#hub-table tr[data-record]").filter(has_text="Player")
        row.first.wait_for(timeout=15000)
        row.locator(".h-player").first.click()
        ready3(p)
        names = dict(tabs3(p))
        assert names.get("game") == "Heroes & lanes", names
        assert "series" in text(p, "#hub-detail .v3p-c2__cap")
        low = text(p).casefold()
        assert "grader estimate" not in low and "grader chance" not in low        # a Dota line never borrows the Grader caption
        tab3(p, "game")
        doc = doc_of(p)
        pd = doc["player_data"]
        g = text(p, "#hub-detail > .v3p-game3")
        assert "Carry" in g and f"{pd['shares']['kill_share'] * 100:.1f}%" in g and f"{pd['shares']['assist_share'] * 100:.1f}%" in g
        lanes = pd["lanes"]["games"]
        assert "Safe lane" in g and f"of {len(lanes)} map" in g and "with lane data" in g     # the sample leads, not the average
        assert vis(p, "#hub-detail > .v3p-pool2 .v3p-pool__chip") and "heroes played" in text(p).casefold()
        for sel, words in ((".h-dota-lanes", "Lane results"), (".h-dota-early", "Team early game")):
            assert vis(p, "#hub-card-body " + sel) and words in text(p, "#hub-card-body " + sel), sel
        assert not vis(p, "#hub-card-body .h-dota-shares")                      # the strip above carries the same two numbers: one place
        p.locator('#hub-detail [data-v3p-pool="Anti-Mage"]').click()
        assert text(p, "#hub-detail .v3p-pool__note").startswith("Anti-Mage")
        clean(p)
        shot(p, f"l3-dota-{size['width']}-game")
        tab3(p, "evidence")                                                    # everything the hub lists is still on Evidence
        for words in ("Recent games", "Kill share", "Lane results"):
            assert words.casefold() in text(p).casefold(), words
        assert not p.errors, p.errors
    finally:
        c.close()


# ---------------------------------------------------------------- states at every width (fixtures, labelled as fixtures)
from tests.test_ui_v3_card_layout2_browser import mutate, WIDTHS, LONG  # noqa: E402


def pick3(p, sport, q):
    p.locator(f"#hub-sports [data-id={sport}]").click()
    p.wait_for_function(f"[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('{sport}|'))")
    search(p, q)
    p.wait_for_timeout(300)
    p.locator("#hub-rows tr[data-record] .h-player").first.click()


def fresh(p):
    p.reload()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")


FIT = """(() => { const box = document.getElementById('hub-detail'), bad = [];
  const mine = '.v3p-sel3,.v3p-cmp3,.v3p-tabs3,.v3p-c2,.v3p-ev3,.v3p-g3,.v3p-o3,.v3p-m3,.v3p-pool,.v3p-lmeta';
  for (const e of box.querySelectorAll(':is(' + mine + ') *, #hub-decision > *, .h-card-head *')) {
    if (!e.getClientRects().length || e.closest('.u-face')) continue;      // the avatar crops its picture on purpose
    const cs = getComputedStyle(e), r = e.getBoundingClientRect();
    if (e.clientWidth > 2 && e.scrollWidth > e.clientWidth + 1 && cs.overflowX !== 'visible' && cs.overflowX !== 'auto' && cs.textOverflow !== 'ellipsis') bad.push('clipped:' + e.className);
    let sc = false;                                                   // inside a sideways scroller (a wide table): reachable by design
    for (let a = e.parentElement; a && a !== box; a = a.parentElement) { const o = getComputedStyle(a).overflowX; if (o === 'auto' || o === 'scroll') { sc = true; break; } }
    if (r.width > 2 && (r.right > innerWidth + 1 || r.left < -1) && !sc) bad.push('offscreen:' + e.className);
  }
  return [...new Set(bad)].slice(0, 8); })()"""
SMALL = """[...document.querySelectorAll('#hub-detail .v3p-tabs3 button, #hub-detail .v3p-c2__seg button, #hub-detail .v3p-t3:not([disabled]), #hub-decision .h-side-toggle button, #hub-decision [data-hub=detail-add], #hub-card-line')]
  .filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 40).map(e => (e.className || e.id) + ':' + Math.round(e.getBoundingClientRect().height))"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", WIDTHS, ids=["360", "390", "430", "768", "1280"])
def test_layout3_states_at_every_width(browser, env, monkeypatch, size, theme):
    setup(env, monkeypatch, theme)
    c, p = l3_page(browser, env, size, theme)
    w = size["width"]
    try:
        fonts = None
        for kind, sport in (("normal", "cs2"), ("thin", "nba"), ("empty", "lol"), ("push", "nba"), ("withheld", "nfl"), ("long", "nba")):
            p.unroute("**/api/upgrade/line?*")
            p.unroute("**/api/upgrade/player-research?*")
            if kind != "normal":
                p.route("**/api/upgrade/line?*", mutate(kind))
                if kind in ("thin", "empty", "push"):
                    # Give the supplemental feed the same synthetic sample as the
                    # line doc. An unaltered second feed would undo this fixture.
                    def research_sample(route, state=kind):
                        response = route.fetch()
                        if not response.ok:
                            route.fulfill(response=response)
                            return
                        data = response.json()
                        rows = data.get("series") or []
                        if state == "push" and rows:
                            url = route.request.url.replace("/player-research?", "/line?")
                            rows[0]["value"] = float(route.fetch(url=url).json()["record"]["offer"]["line"])
                        elif state != "push":
                            data["series"] = rows[:2] if state == "thin" else []
                        route.fulfill(response=response, json=data)

                    p.route("**/api/upgrade/player-research?*", research_sample)
                fresh(p)
            pick3(p, sport, WANT[sport][0])
            ready3(p)
            txt = text(p)
            assert "NaN" not in txt and "undefined" not in txt and "null" not in txt, kind
            n = p.locator("#hub-detail .v3p-c2__bar").count()
            if kind == "empty":
                assert n == 0 and vis(p, "#hub-detail .v3p-c2__none")                       # no bar is ever made up
            elif kind == "thin":
                assert n == 2
            elif kind == "push":
                assert p.locator("#hub-detail .v3p-c2__bar.is-push").count() == 1
            elif kind == "withheld":
                tab3(p, "evidence")                                                    # the fixture holds the research doc only (the board row keeps its number): the evidence says so
                assert "Grader shows no chance on this line." in text(p, "#hub-detail > .v3p-evfull3")
                assert "Used in the grade" not in text(p, "#hub-detail > .v3p-evfull3")
                tab3(p, "results")
            elif kind == "long":
                # the header's name comes from the board row (the fixture changes the research doc only): write the long name into the
                # header itself, then the fit checks below run against it
                p.evaluate("n => { const h = document.getElementById('hub-card-title'); h.firstChild.textContent = n + ' '; }", LONG)
                assert LONG in text(p, "#hub-detail .h-card-head")
                assert p.evaluate("(() => { const r = document.getElementById('hub-card-title').getBoundingClientRect(); return r.left >= -1 && r.right <= innerWidth + 1; })()")
            for t, _ in tabs3(p):                                                         # every view of this state fits
                tab3(p, t)
                assert not p.evaluate(FIT), (kind, t, p.evaluate(FIT))
                assert not p.evaluate(SMALL), (kind, t, p.evaluate(SMALL))
                no_h_scroll(p)
                if t in ("results", "game", "maps"):
                    shot(p, f"l3-state-{kind}-{sport}-{w}-{theme}-{t}")
            tab3(p, "results")
            if n:                                                                         # keyboard: a bar takes focus, Enter selects it
                p.locator("#hub-detail .v3p-c2__bar").last.focus()
                p.keyboard.press("Enter")
                assert p.evaluate("document.activeElement && document.activeElement.getAttribute('aria-pressed')") == "true"
            if fonts is None:
                p.evaluate("document.fonts.ready")
                fonts = p.evaluate("""(() => { const f = s => getComputedStyle(document.querySelector(s)).fontFamily;
                  return [f('#hub-detail .h-card-head h3'), f('#hub-detail .v3p-sel3 h4'), f('#hub-detail .v3p-c2__sum'), document.fonts.check('600 14px Inter'), document.fonts.check('700 16px Manrope')]; })()""")
                assert fonts[0].lstrip('"').startswith("Manrope") and fonts[1].lstrip('"').startswith("Manrope"), fonts
                assert fonts[2].lstrip('"').startswith("Inter") and fonts[3] and fonts[4], fonts
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()


# ---------------------------------------------------------------- loading, error, missing image, old price
@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_layout3_loading_error_missing_image_old_price(browser, env, monkeypatch, size):
    import datetime as _dt
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, size)
    w = size["width"]
    try:
        gate = {"go": False}

        def slow(route):
            for _ in range(100):
                if gate["go"]:
                    break
                p.wait_for_timeout(100)
            route.continue_()
        p.route("**/api/upgrade/line?*", slow)
        pick3(p, "nba", WANT["nba"][0])
        p.wait_for_selector("#hub-detail > .v3p-top2 .v3p-c2.is-loading", timeout=15000)
        skel = p.evaluate("document.querySelector('#hub-detail .v3p-c2__skel').getBoundingClientRect()")
        assert skel["height"] >= 150, skel
        no_h_scroll(p)
        shot(p, f"l3-state-loading-nba-{w}")
        gate["go"] = True
        p.wait_for_selector("#hub-detail .v3p-c2:not(.is-loading) .v3p-c2__bar", timeout=20000)
        p.unroute("**/api/upgrade/line?*")
        close(p)
        # error: the hub's own warning with Retry; no skeleton left spinning, no made-up chart, no game tab
        p.route("**/api/upgrade/line?*", lambda route: route.fulfill(status=500, body="{}", content_type="application/json"))
        fresh(p)
        pick3(p, "nfl", WANT["nfl"][0])
        p.wait_for_selector("#hub-detail .h-warning [data-hub=detail-retry]", timeout=20000)
        p.wait_for_timeout(400)
        assert vis(p, "#hub-detail .h-warning [data-hub=detail-retry]")
        assert p.locator("#hub-detail .v3p-c2.is-loading").count() == 0 and p.locator("#hub-detail .v3p-c2__bar").count() == 0
        assert p.locator("#hub-detail .v3p-game3").count() == 0
        no_h_scroll(p)
        shot(p, f"l3-state-error-nfl-{w}")
        p.unroute("**/api/upgrade/line?*")
        close(p)
        # missing image + an old price
        p.route("**/v3/photo/*", lambda route: route.abort())

        # The visible age follows the board quote behind Add. An older copy in
        # the detail alone must not turn the same rechecked quote five hours old.
        seen = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        def old_price(route):
            resp = route.fetch()
            doc = resp.json()
            for row in [doc.get("record"), *(doc.get("records") or [])]:
                if isinstance(row, dict) and isinstance(row.get("offer"), dict):
                    row["offer"]["seen_at"] = seen
            route.fulfill(response=resp, json=doc)
        p.route("**/api/upgrade/board", old_price)  # CS2 is the default unqualified route
        p.route("**/api/upgrade/board?*", old_price)
        p.route("**/api/upgrade/line?*", old_price)
        fresh(p)
        pick3(p, "cs2", WANT["cs2"][0])
        ready3(p)
        assert p.locator("#hub-detail > .h-card-head").evaluate(
            "e => [e.__v3Card.row.offer.seen_at, e.__v3Card.doc.record.offer.seen_at]") == [seen, seen]
        assert "5 h ago" in text(p, "#hub-decision .v3p-lmeta")
        tab3(p, "maps")
        p.wait_for_selector("#hub-detail .v3p-t3", timeout=20000)
        p.wait_for_timeout(600)
        assert p.locator("#hub-detail .v3p-t3 img").count() == 0                          # failed photos are removed, never left broken
        assert vis(p, "#hub-detail .v3p-t3 .v3p-t3__nm")
        no_h_scroll(p)
        shot(p, f"l3-state-missing-image-cs2-{w}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("has_scene", [True, False])
def test_layout3_cs2_map_photo_failure_keeps_pick_and_focus(browser, env, monkeypatch, has_scene):
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, {"width": 320, "height": 640})
    requests = []

    def photo_failure(route):
        requests.append(route.request.url)
        route.fulfill(status=404, body="")

    try:
        p.route("**/v3/photo/map-*.webp", photo_failure)
        if not has_scene:
            p.route("**/v3/art/*.svg", lambda route: route.fulfill(status=404, body=""))
        open3(p, "cs2", WANT["cs2"][0])
        tab3(p, "maps")
        tile = p.locator('#hub-detail .v3p-t3:enabled').first
        tile.scroll_into_view_if_needed()
        media = tile.locator('.v3p-t3__scene')
        key = tile.get_attribute("data-v3p-map")
        assert media.get_attribute("data-v3p-art") == key
        media.locator("img").wait_for(state="detached")
        if has_scene:
            media.locator("svg").wait_for(state="visible")
        else:
            assert tile.locator('.v3p-t3__img').evaluate("""e=>getComputedStyle(e,'::before').content.includes(e.dataset.mapName)""")
        photos = lambda: sum("/map-" + key + "-" in url for url in requests)
        assert photos() == 1
        size = media.bounding_box()
        assert size["width"] > 90 and abs(size["width"] / size["height"] - 16 / 9) < .05
        chosen = tile.get_attribute("aria-pressed") == "true"
        tile.focus()
        for pressed in (not chosen, chosen):
            p.keyboard.press("Enter")
            p.wait_for_function("""([k, value]) => {
                const b = document.querySelector('#hub-detail [data-v3p-map="' + k + '"]');
                return b && b.getAttribute('aria-pressed') === String(value) &&
                  b.querySelector('.v3p-t3__ck').textContent === (value ? '✓' : '');
            }""", arg=[key, pressed], timeout=5000)
            assert tile.evaluate("e=>document.activeElement===e")
            assert media.locator("img").count() == 0
            assert media.locator("svg").count() == int(has_scene)
            box = media.bounding_box()
            assert all(abs(box[k] - size[k]) < 1 for k in ("width", "height"))
        assert photos() == 1
    finally:
        c.close()


# ---------------------------------------------------------------- CS2 interactions: window, bar, maps, side, add, keyboard
@pytest.mark.parametrize("size", SIZES, ids=IDS)
def test_layout3_cs2_interactions(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, size)
    try:
        open3(p, "cs2", WANT["cs2"][0])
        doc = doc_of(p)
        line = doc["record"]["offer"]["line"]
        ser = doc["history"]["series"]
        chance = text(p, "#hub-decision .h-dec-chance > b")
        # L5 / L10 / L20: the bars follow, the split is the doc's own, the pick is untouched
        for nwin in (5, 20, 10):
            p.locator(f'#hub-detail .v3p-c2__seg [data-v3p-n="{nwin}"]').click()
            p.wait_for_timeout(200)
            win = ser[:nwin]
            assert p.locator("#hub-detail .v3p-c2__bar").count() == len(win)
            assert p.locator("#hub-detail .v3p-c2__bar.is-over").count() == len([g for g in win if g["value"] > line])
            assert text(p, "#hub-decision .h-dec-chance > b") == chance                    # a window change never moves the chance
        # a bar: the detail names that series, colours describe the result whichever side is picked
        p.locator("#hub-detail .v3p-c2__bar").last.click()
        assert ser[0]["opponent"] in text(p, "#hub-detail .v3p-c2__detail")
        over = p.locator("#hub-detail .v3p-c2__bar.is-over").count()
        other = p.locator('#hub-decision .h-side-toggle button[aria-pressed="false"]').first
        side0 = text(p, "#hub-decision .v3p-sel3 h4")
        other.click()
        p.wait_for_timeout(400)
        assert text(p, "#hub-decision .v3p-sel3 h4") != side0
        assert p.locator("#hub-detail .v3p-c2__bar.is-over").count() == over
        # owner 2026-12-04: red = a miss, green = went the side on screen (the classes still name the result)
        side = text(p, "#hub-decision .v3p-sel3 h4").split()[0].lower()
        assert p.evaluate("document.querySelector('#hub-detail').dataset.v3side") == side
        hue = p.evaluate("""(() => { const h = s => { const e = document.querySelector('#hub-detail .v3p-c2__bar.' + s + ' i'); if (!e) return null;
            const m = /rgba?\((\d+), (\d+), (\d+)/.exec(getComputedStyle(e).boxShadow + ' ' + getComputedStyle(e).backgroundImage + ' ' + getComputedStyle(e).backgroundColor);
            return m ? (+m[1] > +m[2] ? 'red' : 'green') : null; }; return {over: h('is-over'), under: h('is-under')}; })()""")
        hit, miss = ("over", "under") if side == "over" else ("under", "over")
        assert hue[hit] in ("green", None) and hue[miss] in ("red", None) and (hue[hit] or hue[miss]), (side, hue)
        add = p.locator("#hub-decision [data-hub=detail-add]")
        if add.count():
            assert text(p, "#hub-decision .v3p-sel3 h4").split()[0] in add.inner_text()   # Add names the side it would add
        p.locator('#hub-decision .h-side-toggle button[aria-pressed="false"]').first.click()
        p.wait_for_timeout(400)
        assert text(p, "#hub-decision .v3p-sel3 h4") == side0
        # the chart's table view lists every bar
        p.locator("#hub-detail .v3p-c2 details.v3p-c2__tbl summary").click()
        assert p.locator("#hub-detail .v3p-c2 details.v3p-c2__tbl tbody tr").count() == p.locator("#hub-detail .v3p-c2__bar").count()
        # maps: pick, Pick 1 / Pick 2, a third pick replaces the first and says so; keyboard works
        tab3(p, "maps")
        tiles = p.locator("#hub-detail .v3p-t3:not([disabled]):not(.is-empty)")
        assert tiles.count() >= 3
        p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-t3[aria-pressed=\"true\"]')].forEach(b => b.click())")
        p.wait_for_timeout(300)
        names = []
        for i in range(2):
            t = p.locator('#hub-detail .v3p-t3:not([disabled]):not(.is-empty)[aria-pressed="false"]').first
            names.append(t.get_attribute("data-v3p-map"))
            t.focus()
            p.keyboard.press("Enter")
            p.wait_for_timeout(250)
        assert p.locator('#hub-detail .v3p-t3[aria-pressed="true"]').count() == 2
        picked = text(p, "#hub-detail > .v3p-maps")
        assert "Pick 1" in picked and "Pick 2" in picked
        assert "selected-map research" in picked and "does not change" in picked.casefold()
        third = p.locator('#hub-detail .v3p-t3:not([disabled]):not(.is-empty)[aria-pressed="false"]').first
        third.click()
        p.wait_for_timeout(300)
        assert p.locator('#hub-detail .v3p-t3[aria-pressed="true"]').count() == 2
        assert text(p, "#hub-detail .v3p-live3").strip()                                   # the replacement is announced
        assert text(p, "#hub-decision .h-dec-chance > b") == chance                        # research picks never move the chance
        # Add: the hub's own button; on the slip it says so
        tab3(p, "results")
        add = p.locator("#hub-decision [data-hub=detail-add]")
        if add.count() and add.is_enabled():
            p.evaluate("document.getElementById('hub-detail').scrollTop = 0")
            add.click()
            p.wait_for_selector("#hub-decision [data-hub=detail-add].is-on", timeout=5000)
        # tabs by keyboard: focus stays on the tab that was pressed
        p.locator('#hub-detail .v3p-tabs3 [data-v3p-tab="evidence"]').focus()
        p.keyboard.press("Enter")
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab === 'evidence'")
        assert p.evaluate("document.activeElement.dataset.v3pTab") == "evidence"
        # A repainted phone tab list used to focus Evidence beyond its right edge.
        visible_tab = """() => {
          const tab = document.querySelector('#hub-detail .v3p-tabs3 button[aria-selected="true"]');
          if (!tab || tab.dataset.v3pTab !== "evidence") return false;
          const r = tab.getBoundingClientRect(), strip = tab.parentElement.getBoundingClientRect();
          return r.left >= strip.left - 1 && r.right <= strip.right + 1;
        }"""
        p.wait_for_function(visible_tab, timeout=2000)
        if size["width"] < 500:
            p.set_viewport_size({"width": size["height"], "height": size["width"]})
            p.wait_for_function(visible_tab, timeout=2000)
            p.set_viewport_size(size)
            p.wait_for_function(visible_tab, timeout=2000)
        clean(p)
        # Back closes the card and the board is where it was
        close(p)
        assert vis(p, "#hub-rows tr[data-record]")
    finally:
        c.close()


@pytest.mark.parametrize("width,theme", [(320, "light"), (390, "dark"), (1280, "dark")])
def test_member_form_pairs_complete_windows_at_this_line_only(browser, env, monkeypatch, width, theme):
    """Recent form uses complete windows of this same stat and period, independent of pick state."""
    setup(env, monkeypatch, theme)
    c, p = l3_page(browser, env, {"width": width, "height": 844}, theme)

    def custom(route):
        resp = route.fetch()
        doc = resp.json()
        hist = doc.get("history") or {}
        if hist.get("series"):
            record = doc["record"]
            line = float(record["offer"]["line"])
            # Newest five include a push, a real zero and two Overs. The prior five
            # include a push and four Overs. The older ten must not enter that window.
            vals = [line, 0, line + 2, line + 2, line - 2] + [line] + [line + 3] * 4 + [0] * 10
            hist["series"] = [dict(hist["series"][0], value=v) for v in vals]
        route.fulfill(response=resp, json=doc)

    try:
        p.route("**/api/upgrade/line?*", custom)
        open3(p, "cs2", WANT["cs2"][0])
        panel = p.locator("#hub-detail .mp-form")
        assert panel.count() == 1
        line = float(doc_of(p)["record"]["offer"]["line"])
        assert panel.locator(".mp-windows strong").all_inner_texts() == ["Last 5", "Previous 5"]
        stats = panel.locator(".mp-compare")
        assert stats.nth(0).locator("b").all_inner_texts() == [f"{(line * 4 + 2) / 5:.1f}", f"{line + 2.4:.1f}"]
        assert stats.nth(2).locator("b").all_inner_texts() == ["2/4", "4/4"]
        assert stats.nth(3).locator("b").all_inner_texts() == ["1", "1"]
        p.locator('#hub-decision .h-side-toggle button[aria-pressed="false"]').first.click()
        p.wait_for_function("document.querySelector('.mp-form .mp-compare:nth-child(5)>span').innerText.startsWith('Under')")
        assert stats.nth(2).locator("b").all_inner_texts() == ["2/4", "0/4"]
        chance = text(p, "#hub-decision .h-dec-chance > b")
        p.locator('[data-v3p-n="20"]').click()
        p.wait_for_function("document.querySelector('.mp-form .mp-windows strong').textContent==='Last 10'")
        assert stats.nth(2).locator("b").all_inner_texts() == ["2/8", "10/10"]
        assert text(p, "#hub-decision .h-dec-chance > b") == chance
        assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        clean(p)
    finally:
        c.close()


def _portrait_page(browser, env, sport, images, names):
    """Real board + line handlers, in-memory same-origin image index and portraits."""
    c = context(browser, env, DESK)
    c.add_init_script(INIT % "dark")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    urls = {pid: f"/img/p/{sport}/{key}.webp" for pid, key in images.items()}
    index = {"p": {pid: [url, "", ""] for pid, url in urls.items()}, "n": names, "tn": {}}
    p.route(f"**/img/index/{sport}.json", lambda route: route.fulfill(json=index))
    p.route(f"**/img/p/{sport}/*.webp", lambda route: route.fulfill(
        content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>'))
    return c, p, urls


def test_card_rejected_and_late_replies_never_supply_history_or_face(browser, env, monkeypatch):
    setup(env, monkeypatch, "dark")
    pid, other = "nba:player:espn:301", "nba:player:espn:999"
    c, p, urls = _portrait_page(browser, env, "nba", {pid: 301, other: 999}, {})
    reject = True
    reads = []

    def answer(route):
        response = route.fetch()
        doc = response.json()
        reads.append(route.request.url)
        if reject:
            # Same offer and line. The hub must reject this changed revision even
            # though the fetch observer got a successful and chartable reply.
            doc["record"]["offer"]["revision"] = "changed"
            doc["record"]["player"]["id"] = other
            doc["history"]["series"] = [{"value": 999}] * 10
        route.fulfill(response=response, json=doc)

    try:
        p.route("**/api/upgrade/line?*", answer)
        p.goto(env.url + "/#all-sports")
        pick3(p, "nba", WANT["nba"][0])
        retry = p.locator('#hub-detail [data-hub="detail-retry"]')
        retry.wait_for(state="attached")
        avatar = p.locator("#hub-detail .h-card-head .v3f-img.is-in")
        avatar.wait_for(state="attached")
        panel = p.locator("#hub-detail .mp-form")
        assert (avatar.get_attribute("src"), panel.count()) == (urls[pid], 0)
        assert retry.is_visible()
        # A withheld selection has no decision, even if its container has
        # padding and the phone theme normally draws a colored top rail.
        assert not p.locator('#hub-decision:empty').is_visible()
        notice = p.locator('#hub-card-body .h-research-warning')
        assert notice.locator('[role=status]').is_visible()
        assert notice.evaluate("""n => {
            const bottom = n.querySelector('[role=status]').getBoundingClientRect().bottom;
            const buttons = [...n.querySelectorAll('button')];
            return buttons.length === 2 && n.scrollWidth <= n.clientWidth + 1 && buttons.every(b => {
                const r = b.getBoundingClientRect();
                return r.height >= 44 && r.top > bottom && b.scrollWidth <= b.clientWidth + 1;
            });
        }""")
        reject = False
        retry.click()
        panel.wait_for()
        assert p.locator('#hub-decision').is_visible() and not notice.count()
        expected = panel.inner_text()
        assert "999" not in expected
        # A later read for the same key must not repaint a validated card.
        reject = True
        p.evaluate("""async url => {
          await (await fetch(url)).json();
          await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
        }""", reads[-1])
        assert panel.inner_text() == expected
        assert avatar.get_attribute("src") == urls[pid]
        assert not p.errors, p.errors
    finally:
        c.close()


def test_evidence_of_a_line_graded_from_prices_never_says_what_the_grade_left_out(browser, env, monkeypatch):
    """ap-1 (grade_every): such a grade can be made from prices or from the player's own results, so the evidence neither calls those
    results "not in the grade" nor the projection "Used in the grade"; the projection itself stays."""
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, PHONE)
    try:
        open3(p, "nba", "Karl Anders")
        assert doc_of(p)["record"]["scout"]["ap"], "the fixture line is graded by ap-1"
        for tab, box in (("results", "#hub-detail .v3p-top2 .v3p-ev3"), ("evidence", "#hub-detail > .v3p-evfull3 .v3p-ev3")):
            tab3(p, tab)
            ev = text(p, box)
            assert re.search(r"Projection \d+\.\d against the 20\.5 line\.", ev), ev
            assert "not in the grade" not in ev.lower() and "used in the grade" not in ev.lower(), ev
        clean(p)
    finally:
        c.close()


def test_board_uses_exact_portraits_for_same_nickname(browser, env, monkeypatch):
    # Two real fixture events, same nickname and different player IDs.
    owners = {}
    for row in env.rows:
        if row["nick"] in ("vargo", "orlo"):
            owners[row["team"]] = str(row["player_id"])
            row["player"] = row["nick"] = "vargo"
    setup(env, monkeypatch, "dark")
    first, second = owners["Halcyon"], owners["Vanta"]
    # Simulate an index whose stale name entry predates the second player.
    c, p, urls = _portrait_page(browser, env, "cs2", {first: 101, second: 102}, {"vargo": first})
    try:
        p.goto(env.url + "/#all-sports")
        p.locator('#hub-sports [data-id="cs2"]').click()
        search(p, "vargo")
        # Assert from the rendered team, never from the ID being tested.
        for team, pid in owners.items():
            cells = p.locator("#hub-rows .h-c-player").filter(has_text=team)
            cells.locator(".h-player b").filter(has_text="vargo").first.wait_for()
            avatar = cells.locator(".v3f-img.is-in").first
            avatar.wait_for(state="attached")
            assert avatar.get_attribute("src") == urls[pid], team
        assert not p.errors, p.errors
    finally:
        c.close()
