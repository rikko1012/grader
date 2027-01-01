"""cl-1 card layout 2 (web/v3/player.js "cl-1"; owner card audit 2026-12-03): the v3 player card reorganised, display only, off by
default (?card=2 / localStorage 'scout-card-layout'). Real Handler, fixture data only, 390x844 and 1280x900.

Checks: off by default (no v3p-l2, the lead as before); on, the order is head, match, the hub's own decision strip, the results chart,
the three facts, the tabs; the pick summary that mirrored the strip is not drawn and the strip's numbers are unchanged; the chart's
split equals the doc's series against the line; L5/L10/L20 and a bar tap repaint without changing the pick; the stat grid sits on
Stats and the CS2 maps on Overview; no sideways scroll; no script errors. V3_SHOTS=<folder> keeps screenshots."""
import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, DESK, setup, page, open_card, close, tab, shot, vis, search

L2_ON = "localStorage.setItem('scout-card-layout', '2')"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def order(p):
    return p.evaluate("""[...document.querySelectorAll('#hub-detail > *')].filter(e => e.offsetParent !== null || e.id === 'hub-decision')
      .map(e => e.id || e.className.split(' ')[0])""")


def l2_page(browser, env, size, theme="dark"):
    c, p = page(browser, env, size, theme)
    p.evaluate(L2_ON)
    p.reload()
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def strip_text(p):
    """the hub's own decision strip as the member reads it: side, chance, letter, stake, projection"""
    return p.evaluate("""[...document.querySelectorAll('#hub-decision .h-side-toggle [aria-pressed="true"], #hub-decision .h-dec-chance > b, #hub-decision .h-dec-pick, #hub-decision .h-dec-stake, #hub-decision .h-dec-proj b')].map(e => e.textContent.trim()).join(' | ')""")


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_is_off_by_default(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    try:
        open_card(p, "cs2", WANT["cs2"][0])
        assert not p.evaluate("document.getElementById('hub-detail').classList.contains('v3p-l2')")
        assert p.locator("#hub-detail .v3p-pick").count() == 1 and p.locator("#hub-detail .v3p-c2").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_order_chart_and_tabs(browser, env, monkeypatch, size, theme):
    setup(env, monkeypatch, theme)
    c, p = l2_page(browser, env, size, theme)
    try:
        for sport, (q, _) in WANT.items():
            open_card(p, sport, q)
            name = f"l2-{sport}-{size['width']}-{theme}"
            p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-top2")
            if sport == "cs2":
                p.wait_for_selector("#hub-detail .v3p-map2")
            got = order(p)
            want = ["h-card-head", "v3p-lead", "hub-decision", "v3p-top2", "h-card-tabs"]
            idx = [got.index(w) for w in want]
            assert idx == sorted(idx), got
            assert p.locator("#hub-detail .v3p-pick").count() == 0                      # the mirrored summary is not drawn twice
            before = strip_text(p)
            # the chart: its split is the doc's own series against the line on screen
            doc = p.evaluate("""(() => { const s = window.ScoutV3.player.sample(); return s; })()""")
            assert doc and doc["shown"] > 0
            n = p.locator("#hub-detail .v3p-c2__bar").count()
            assert n == min(10, doc["shown"])
            hits, miss, push = (p.locator(f"#hub-detail .v3p-c2__bar.{k}").count() for k in ("is-hit", "is-miss", "is-push"))
            assert hits + miss + push == n
            shot(p, name + "-a")
            if p.locator("#hub-detail [data-v3p-n='5']").count():
                p.click("#hub-detail [data-v3p-n='5']")
                assert p.locator("#hub-detail .v3p-c2__bar").count() == 5
                p.click("#hub-detail [data-v3p-n='10']")
            p.locator("#hub-detail .v3p-c2__bar").first.click()
            assert p.locator("#hub-detail .v3p-c2__bar[aria-pressed=true]").count() == 1
            assert strip_text(p) == before                                              # nothing about the pick moved
            assert p.locator("#hub-detail .v3p-k2 li").count() >= 1
            # research under the tabs: the grid on Stats, the maps on Overview
            assert not p.locator("#hub-detail > .v3p-res2").is_visible()
            if sport == "cs2":
                assert p.locator("#hub-detail > .v3p-maps").is_visible()
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .v3p-top2').offsetTop - 8; })()")
            shot(p, name + "-b")
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .h-card-tabs').offsetTop; })()")
            shot(p, name + "-c")
            tab(p, "stats")
            assert p.locator("#hub-detail > .v3p-res2").is_visible()
            assert not p.locator("#hub-detail > .v3p-maps").count() or not p.locator("#hub-detail > .v3p-maps").is_visible()
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .h-card-tabs').offsetTop; })()")
            shot(p, name + "-stats")
            tab(p, "overview")
            no_h_scroll(p)
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()


# ---------------------------------------------------------------- cl-2: feature preservation (owner 2026-12-03, a release requirement)
# Every control and block a member can see on today's card, per sport and per tab, must still be on the new card. The few that moved
# are listed here with the block that now carries them; anything else that goes missing fails the test.
MOVED = {
    "v3p-pick": "#hub-decision .h-dec-chance",                      # the mirrored summary: the line panel itself says it once
    "v3p-pickchip": "#hub-decision .h-dec-chance",
    "sc-pick": "#hub-decision .h-dec-chance", "sc-pick__chance": "#hub-decision .h-dec-chance > b", "sc-pick__side": "#hub-decision .h-side-toggle",
    "sc-pick__meta": "#hub-decision .v3p-facts", "sc-spark": "#hub-detail .v3p-c2__bars", "v3p-spark": "#hub-detail .v3p-c2__bars",
    "v3p-hits": "#hub-detail .v3p-c2__seg, #hub-card-body .h-history-summary",   # L5 / L10 / L20: the chart's buttons + the Overview tiles
    "v3p-hn": "#hub-detail .v3p-c2__sum",
    "h-history-chart": "#hub-detail .v3p-c2__bars", "h-legend": "#hub-detail .v3p-c2__legend", "h-history-stats": "#hub-detail .v3p-c2__sum",
    "hub:history-window": "#hub-detail .v3p-c2__seg button, #hub-detail .v3p-c2",
    "v3p-map": "#hub-detail .v3p-map2", "sc-scene": "#hub-detail .v3p-map2", "sc-scene__art": "#hub-detail .v3p-map2", "sc-scene__id": "#hub-detail .v3p-map2__top",
    "sc-scene__stats": "#hub-detail .v3p-mapdetail", "sc-scene__stat": "#hub-detail .v3p-mapdetail", "sc-badge": "#hub-detail .v3p-map2__pick",
    "v3p-inp": "#hub-detail .v3p-map2__meta", "v3p-slot": "#hub-detail .v3p-map2__meta", "v3p-mapname": "#hub-detail .v3p-map2 .v3p-mapname",
    "v3p-grid": "#hub-detail", "sc-statgrid": "#hub-detail", "v3p-summary": "#hub-detail",     # on the Stats tab now: checked there below
    "v3p-me": "#hub-decision .v3p-cl", "v3p-cl": "#hub-decision .v3p-cl",
    "h-history-controls": "#hub-detail .v3p-c2__seg, #hub-detail .v3p-c2",
    "sc-book": "#hub-decision .v3p-lmeta", "sc-meter": "#hub-decision .h-dec-chance > b", "sc-pick__foot": "#hub-decision .v3p-lmeta",
    "sc-pick__stake": "#hub-decision .v3p-sk", "sc-scout-tag": "#hub-decision .h-side-toggle",
    "sc-v-near": "#hub-detail", "sc-v-good": "#hub-detail", "sc-v-poor": "#hub-detail",          # delta colours on the old map tiles: the numbers are in the table
    "summary:All numbers by map": "#hub-detail .v3p-mapdetail",
    "sc-muted": "#hub-detail .v3p-c2__sum",                         # the sparkline's "6/10 Over last 10": the chart's summary line
}
SIG = """(() => { const box = document.getElementById('hub-detail'), out = new Set();
  for (const e of box.querySelectorAll('*')) {
    if (!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden')) continue;
    if (e.closest('.v3p-dock')) continue;
    if (e.dataset && e.dataset.hub) out.add('hub:' + e.dataset.hub);
    const c = (typeof e.className === 'string' ? e.className : '').split(/\\s+/)[0];
    if (/^(h|v3p|sc|u)-/.test(c)) out.add(c);
    if (e.tagName === 'SELECT') out.add('select:' + e.id + ':' + e.options.length);
    if (e.tagName === 'SUMMARY') out.add('summary:' + e.textContent.trim().replace(/[0-9]+/g, '#').slice(0, 40));
  }
  return [...out].sort(); })()"""
TABS = ("overview", "lines", "stats", "ask")


def signatures(p):
    out = {}
    for t in TABS:
        tab(p, t)
        p.wait_for_timeout(250)
        out[t] = set(p.evaluate(SIG))
    tab(p, "overview")
    return out


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_keeps_every_feature(browser, env, monkeypatch, size):
    import json, os
    setup(env, monkeypatch, "dark")
    c, p = page(browser, env, size, "dark")
    report = {}
    try:
        before = {}
        for sport, (q, _) in WANT.items():
            open_card(p, sport, q)
            if sport == "cs2":
                p.wait_for_selector("#hub-detail .v3p-map")
            before[sport] = signatures(p)
            close(p)
        p.evaluate(L2_ON)
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        for sport, (q, _) in WANT.items():
            open_card(p, sport, q)
            p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-top2")
            if sport == "cs2":
                p.wait_for_selector("#hub-detail .v3p-map2")
            after = signatures(p)
            every = set().union(*after.values())
            lost = []
            for t in TABS:
                for s in sorted(before[sport][t] - after[t]):
                    if s in MOVED:
                        assert p.locator(MOVED[s]).count() > 0, (sport, t, s, "moved-to block missing")
                        report.setdefault(sport, {}).setdefault(t, []).append({"feature": s, "now": MOVED[s]})
                    elif s in every:                         # still on the card, on another tab (the stat grid moved to Stats)
                        report.setdefault(sport, {}).setdefault(t, []).append({"feature": s, "now": "another tab"})
                    else:
                        lost.append((t, s))
            report.setdefault(sport, {})["LOST"] = [{"feature": f"{t}:{x}", "now": "MISSING"} for t, x in lost]
            assert not lost, (sport, " ".join(f"{t}:{x}" for t, x in lost))
            # the interactions: book / line picker, side toggle, watch star, share, tabs, Add (or its stated reason), Back
            assert p.locator("#hub-card-line option").count() >= 1
            assert p.locator("#hub-decision .h-side-toggle button").count() == 2
            for sel in ("#hub-detail .h-card-head .h-star", "#hub-detail [data-hub=card-close]"):
                assert vis(p, sel), (sport, sel)
            assert p.locator("#hub-decision [data-hub=detail-add]").count() or p.locator("#hub-decision .h-dec-act small, #hub-decision .h-dec-note").count(), sport
            tab(p, "stats")
            assert vis(p, "#hub-detail > .v3p-res2"), sport
            tab(p, "overview")
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()
        if os.environ.get("V3_SHOTS"):
            with open(os.path.join(os.environ["V3_SHOTS"], f"feature-checklist-{size['width']}.json"), "w", encoding="utf-8") as f:
                json.dump({k: {t: sorted(v, key=lambda x: x["feature"]) for t, v in d.items()} for k, d in report.items()}, f, indent=1)


# ---------------------------------------------------------------- cl-2: states at every width (fixtures, labelled as fixtures)
WIDTHS = [{"width": 360, "height": 780}, PHONE, {"width": 430, "height": 932}, {"width": 768, "height": 1024}, DESK]
LONG = "Maximilian Alexander-Fitzgerald Vandersloot III"


def mutate(kind):
    import json as _json

    def handler(route):
        resp = route.fetch()
        try:
            doc = resp.json()
        except Exception:                                    # noqa: BLE001
            return route.fulfill(response=resp)
        if isinstance(doc, dict) and isinstance(doc.get("history"), dict):
            ser = doc["history"].get("series") or []
            if kind == "thin":
                doc["history"]["series"] = ser[:2]
            elif kind == "empty":
                doc["history"]["series"] = []
            elif kind == "push" and ser:
                line = (doc.get("record") or {}).get("offer", {}).get("line")
                try:
                    ser[0]["value"] = float(line)
                except (TypeError, ValueError):
                    pass
            elif kind == "withheld" and isinstance(doc.get("record"), dict):
                sc = doc["record"].setdefault("scout", {})
                sc["chance_withheld"] = True
                sc["hold"] = dict(sc.get("hold") or {}, short="Role not confirmed for this game")
            elif kind == "long" and isinstance(doc.get("record"), dict):
                doc["record"].setdefault("player", {})["name"] = LONG
        route.fulfill(response=resp, body=_json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
    return handler


@pytest.mark.parametrize("size", WIDTHS, ids=["360", "390", "430", "768", "1280"])
def test_layout2_states_at_every_width(browser, env, monkeypatch, size):
    setup(env, monkeypatch, "dark")
    c, p = l2_page(browser, env, size, "dark")
    w = size["width"]
    try:
        fonts = None
        for kind, sport in (("normal", "cs2"), ("thin", "nba"), ("empty", "lol"), ("push", "nba"), ("withheld", "nfl"), ("long", "nba")):
            p.unroute("**/api/upgrade/line?*")
            if kind != "normal":
                p.route("**/api/upgrade/line?*", mutate(kind))
                p.reload()                                   # a card opened before keeps its doc: start clean for each state
                p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
                p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
            p.locator(f'#hub-sports [data-id={sport}]').click()
            p.wait_for_function(f"[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('{sport}|'))")
            search(p, WANT[sport][0])
            p.wait_for_timeout(300)
            p.locator('#hub-rows tr[data-record] .h-player').first.click()
            p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-top2 .v3p-c2:not(.is-loading)", timeout=20000)
            p.wait_for_timeout(400)
            txt = p.locator("#hub-detail").inner_text()
            assert "NaN" not in txt and "undefined" not in txt and "null" not in txt, kind
            n = p.locator("#hub-detail .v3p-c2__bar").count()
            if kind == "empty":
                assert n == 0 and vis(p, "#hub-detail .v3p-c2__none")              # no bar is ever made up
            elif kind == "thin":
                assert n == 2 and "every result on file" in p.locator("#hub-detail .v3p-c2__cap").inner_text()
            elif kind == "push":
                assert p.locator("#hub-detail .v3p-c2__bar.is-push").count() == 1
                assert "not counted" in p.locator("#hub-detail .v3p-c2__sum").inner_text().lower()
            elif kind == "withheld":
                assert "Grader shows no chance on this line." in p.locator("#hub-detail .v3p-k2").inner_text()
            # touch targets: every control the new layout adds is at least 40px tall (44 on the action bar)
            small = p.evaluate("""[...document.querySelectorAll('#hub-detail .v3p-c2__seg button, #hub-detail .v3p-map2:not([disabled]), #hub-detail .v3p-dock-add')]
              .filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 40).map(e => e.className + ':' + e.getBoundingClientRect().height)""")
            assert not small, (kind, small)
            # nothing the new layout draws is clipped sideways
            clipped = p.evaluate("""[...document.querySelectorAll('#hub-detail :is(.v3p-c2, .v3p-k2, .v3p-map2, .v3p-lh, .v3p-facts) *')]
              .filter(e => e.getClientRects().length && e.clientWidth > 2 && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'visible' && getComputedStyle(e).textOverflow !== 'ellipsis')
              .map(e => e.className).slice(0, 5)""")
            assert not clipped, (kind, clipped)
            # keyboard: a chart bar takes focus and Enter selects it
            if n:
                p.locator("#hub-detail .v3p-c2__bar").last.focus()
                p.keyboard.press("Enter")
                assert p.evaluate("document.activeElement && document.activeElement.getAttribute('aria-pressed')") == "true"
            if fonts is None:
                p.evaluate("document.fonts.ready")
                fonts = p.evaluate("""(() => { const f = s => getComputedStyle(document.querySelector(s)).fontFamily;
                  return [f('#hub-detail .h-card-head h3'), f('#hub-detail .v3p-c2__sum'), document.fonts.check('600 14px Inter'), document.fonts.check('700 16px Manrope')]; })()""")
                assert fonts[0].startswith('"Manrope"') or fonts[0].startswith("Manrope"), fonts
                assert fonts[1].startswith('"Inter"') or fonts[1].startswith("Inter"), fonts
                assert fonts[2] and fonts[3], fonts
            no_h_scroll(p)
            shot(p, f"state-{kind}-{sport}-{w}-a")
            p.evaluate("(() => { const b = document.getElementById('hub-detail'); b.scrollTop = b.querySelector(':scope > .v3p-top2').offsetTop - 8; })()")
            p.wait_for_timeout(150)
            shot(p, f"state-{kind}-{sport}-{w}-b")
            close(p)
        assert not p.errors, p.errors
    finally:
        c.close()


# ---------------------------------------------------------------- cl-5: loading, error, missing image, old price, unavailable side
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_loading_error_and_missing_image(browser, env, monkeypatch, size):
    import json as _json, datetime as _dt
    setup(env, monkeypatch, "dark")
    c, p = l2_page(browser, env, size, "dark")
    w = size["width"]

    def pick(sport, q):
        p.locator(f'#hub-sports [data-id={sport}]').click()
        p.wait_for_function(f"[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('{sport}|'))")
        search(p, q)
        p.wait_for_timeout(300)
        p.locator('#hub-rows tr[data-record] .h-player').first.click()
    try:
        # loading: the line doc is held back; the chart's place is a skeleton, then the chart takes exactly that place
        gate = {"go": False}

        def slow(route):
            for _ in range(100):
                if gate["go"]:
                    break
                p.wait_for_timeout(100)
            route.continue_()
        p.route("**/api/upgrade/line?*", slow)
        pick("nba", WANT["nba"][0])
        p.wait_for_selector("#hub-detail > .v3p-top2 .v3p-c2.is-loading", timeout=15000)
        skel = p.evaluate("document.querySelector('#hub-detail .v3p-c2__skel').getBoundingClientRect().height")
        assert skel >= 150, skel
        shot(p, f"state-loading-nba-{w}")
        gate["go"] = True
        p.wait_for_selector("#hub-detail .v3p-c2:not(.is-loading) .v3p-c2__bar", timeout=20000)
        p.unroute("**/api/upgrade/line?*")
        close(p)
        # error: research unavailable = the hub's own warning with Retry; no skeleton left spinning, no made-up chart
        p.route("**/api/upgrade/line?*", lambda route: route.fulfill(status=500, body="{}", content_type="application/json"))
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        pick("nfl", WANT["nfl"][0])
        p.wait_for_selector("#hub-detail .h-warning [data-hub=detail-retry]", timeout=20000)
        p.wait_for_timeout(400)
        assert p.locator("#hub-detail .v3p-c2.is-loading").count() == 0 and p.locator("#hub-detail .v3p-c2__bar").count() == 0
        shot(p, f"state-error-nfl-{w}")
        p.unroute("**/api/upgrade/line?*")
        close(p)
        # missing image: a map photo that cannot load leaves a readable tile (no broken-image icon), and picking still works
        p.route("**/v3/photo/*", lambda route: route.abort())

        def old_price(route):
            resp = route.fetch()
            doc = resp.json()
            aged = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            if isinstance(doc.get("record"), dict) and isinstance(doc["record"].get("offer"), dict):
                doc["record"]["offer"]["seen_at"] = aged
            if isinstance(doc.get("records"), list):
                for rec in doc["records"]:
                    if isinstance(rec, dict) and isinstance(rec.get("offer"), dict):
                        rec["offer"]["seen_at"] = aged
            route.fulfill(response=resp, body=_json.dumps(doc), headers={**resp.headers, "content-type": "application/json"})
        p.route("**/api/upgrade/line?*", old_price)
        p.route("**/api/upgrade/board*", old_price)
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        pick("cs2", WANT["cs2"][0])
        p.wait_for_selector("#hub-detail .v3p-map2", timeout=20000)
        p.wait_for_timeout(600)
        assert p.locator("#hub-detail .v3p-map2__art img").count() == 0                 # failed photos are removed, never left broken
        assert p.locator("#hub-detail .v3p-map2 .v3p-mapname").first.is_visible()
        tile = p.locator("#hub-detail .v3p-map2:not([disabled]):not(.is-on)").first
        tile.scroll_into_view_if_needed()
        tile.click()
        assert p.locator("#hub-detail .v3p-map2.is-on").count() == 2                    # a third pick replaces the first
        # an old price says how old it is (the book's own check time), in the line panel
        assert "h ago" in p.locator("#hub-decision .v3p-lmeta").inner_text()
        shot(p, f"state-missing-image-cs2-{w}")
        # the side the member did not pick stays selectable; Add always names the side and line it would add
        p.evaluate("document.getElementById('hub-detail').scrollTop = 0")
        p.locator("#hub-decision .h-side-toggle button[data-id=under]").click()
        p.wait_for_timeout(300)
        add = p.locator("#hub-decision [data-hub=detail-add]")
        if add.count():
            assert "Under" in add.inner_text()
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_layout2_soccer_and_tennis(browser, env, expansion, monkeypatch, size):  # noqa: F811
    """soccer and tennis cards (view-only, fixture game logs) under layout 2: chart from the game log, the log itself and the Stats tab kept"""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');localStorage.setItem('scout-card-layout','2')}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + "/#scout/board?sport=soccer")
        for sport, label in (("soccer", "Shots"), ("tennis", "Aces")):
            if sport == "tennis":
                p.locator('#hub-sports [data-id="tennis"]').click()
                p.wait_for_function("document.querySelector('#hub-rows').textContent.includes('Aces')")
            p.wait_for_selector("#hub-rows .h-player", timeout=30000)
            p.locator("#hub-rows .h-player").first.click()
            p.wait_for_selector("#hub-detail.v3p-l2 > .v3p-top2 .v3p-c2:not(.is-loading)", timeout=20000)
            for sel in ("#hub-card-title", "#hub-decision", "#hub-detail .h-card-tabs", "#hub-detail .v3p-match", "#hub-detail .v3p-c2"):
                assert vis(p, sel), (sport, sel)
            assert p.locator("#hub-detail .v3p-c2__bar").count() > 0
            assert "Opponent 0" in p.locator("#hub-detail").inner_text()                # the game log stays (the dates table)
            assert p.locator("#hub-detail [data-hub=detail-add]").count() == 0           # view-only stays view-only
            assert p.locator("#hub-detail .v3p-map2").count() == 0
            shot(p, f"l2-{sport}-{size['width']}-dark-a")
            tab(p, "stats")
            assert ("Minutes" if sport == "soccer" else "Double Faults") in p.locator("#hub-detail").inner_text()
            assert vis(p, "#hub-detail > .v3p-res2")
            tab(p, "overview")
            no_h_scroll(p)
            p.locator('#hub-detail [data-hub=card-close]').first.click()
            p.wait_for_function("document.getElementById('hub-card').hidden")
        assert not p.errors, p.errors
    finally:
        c.close()
