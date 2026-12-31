"""launch-1224, the opened player card (web/v3/player.js, faces.js, player3.css, matchup-card.css), on the split tests' real member card:

- "evidence": one tap on the letter (or Lean Over / Lean Under) opens the card's own Evidence tab with the projection on screen, no new
  page, also when the card's answer comes after the tap; Back closes the card; Public Record stays a link at the foot of the tab;
- "slide": a finger drawn sideways picks bar after bar and the last stays, up and down scrolls and picks nothing; a chart wider than the
  card keeps its own swipe and is picked after a short rest; five games or three stay where they are when the finger lifts;
- "crest": two letters for a side without a crest, a failed crest is asked for exactly once more;
- "matchup": plain rows above the match price with the board card's own numbers, no row for what is not known, no request more;
- a card opened by its link draws no ring until a key is pressed;
- "why": one sentence of numbers the card prints anyway, once, at the top of the card;
- light theme: the small coloured words of the card read at 4.5:1 or better.
SCOUT_LAUNCH_OFF gives each part's old behaviour, so a test here cannot pass without the part."""
import json
import re
import subprocess
from pathlib import Path

import pytest

import img_cache as ic
import img_index as ix
import tests.test_player_splits_browser as splits
import workspace_alerts
from tests.test_img_cache import cache, png, _rec  # noqa: F401
from tests.test_player_splits_browser import open_fixture, switches  # noqa: F401  (switches: the card's feature flags)
from tests.test_ui_v3_card_layout3_browser import open3
from tests.test_ui_v3_player_browser import DESK, PHONE, search, setup
from tests.test_ui_v3_player_qa_browser import board_records, page_with, reshape
from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_hub_shell_browser import deep_link
from tests.test_player_splits_browser import WANT  # noqa: F401

PHONE402 = {"width": 402, "height": 778}
LETTER = "#hub-decision .h-dec-chance :is(.h-grade,.h-grade-text,.h-model-band):visible"          # (Playwright's own :visible)
PLAIN = LETTER.replace(":visible", "")
SEEN = """() => { const b = document.getElementById('hub-detail'), u = b.querySelector('.v3p-evfull3 .v3p-ev3__used'), r = u && u.getBoundingClientRect();
  const at = r && document.elementFromPoint(r.left + 12, r.bottom - 4);
  return {tab: b.dataset.v3tab, on: (b.querySelector('.v3p-tabs3 [aria-selected=true]') || {dataset: {}}).dataset.v3pTab, used: u && u.textContent,
    seen: !!at && (at === u || u.contains(at)), hash: location.hash}; }"""


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    monkeypatch.delenv("SCOUT_LAUNCH_ON", raising=False)
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)


def finger(p):
    cdp = p.context.new_cdp_session(p)

    def put(kind, x=None, y=None):
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [] if x is None else [{"x": x, "y": y, "id": 1}]})
    return put


# ------------------------------------------------------------------------------------------------ the letter
@pytest.mark.parametrize("sport,size", [("nfl", PHONE), ("cs2", PHONE), ("lol", PHONE), ("nfl", DESK)])
def test_the_letter_opens_the_evidence_tab_at_the_projection(browser, env, monkeypatch, sport, size):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, size, "dark", sport)
    try:
        pages = []
        c.on("page", lambda x: pages.append(x))
        assert "evidence" in p.evaluate("document.documentElement.dataset.launch")
        before = p.locator(LETTER).first.bounding_box()
        hash0 = p.evaluate("location.hash")
        p.locator(LETTER).first.click()
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab === 'evidence'")
        p.wait_for_timeout(250)
        f = p.evaluate(SEEN)
        assert f["on"] == "evidence" and f["hash"] == hash0 and not pages, f
        if f["used"]:
            assert re.search(r"Projection \d+\.\d against the [\d.]+ line", f["used"]) and f["seen"], f
        assert before["width"] == p.locator(LETTER).first.bounding_box()["width"]
        no_h_scroll(p)
        assert p.errors == []
    finally:
        c.close()


@pytest.mark.parametrize("key", [False, True], ids=["finger", "keyboard"])
def test_a_lean_opens_the_evidence_tab_too(browser, env, monkeypatch, key):   # noqa: F811
    """an NBA line graded Lean, as the live line answers it: "Lean Over" / "Lean Under" is no link, yet a button of the same tab"""
    setup(env, monkeypatch, "dark")

    def lean(r):
        if (r.get("scout") or {}).get("side") in ("over", "under"):
            r["scout"].update(grade="Lean", units=0, hold=None, chance_withheld=False)
    c, p = page_with(browser, env, PHONE, "dark", [("**/api/upgrade/board?sport=nba*", lambda d: board_records(d, lean)), ("**/api/upgrade/line?sport=nba*", lambda d: lean(d["record"]))])
    try:
        p.evaluate("localStorage.setItem('scout-card-layout', '3')")   # (the shared setup shows the older layout)
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        open3(p, "nba", "Karl")
        n = p.locator(LETTER).first
        p.wait_for_selector(PLAIN + "[role=button]")
        assert re.fullmatch("Lean (Over|Under)", n.inner_text().strip())
        if key:
            n.focus()
            p.keyboard.press("Enter")
        else:
            n.click()
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab === 'evidence'")
        p.wait_for_timeout(250)
        assert p.evaluate("document.activeElement.dataset.v3pTab") == "evidence"
        f = p.evaluate(SEEN)
        assert f["seen"] or not f["used"], f
    finally:
        c.close()


def test_off_the_letter_does_not_touch_the_tabs(browser, env, monkeypatch):   # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "evidence")
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nfl")
    try:
        c.route("**/record*", lambda r: r.fulfill(status=200, body="record", content_type="text/html"))
        p.locator(LETTER).first.click()
        p.wait_for_timeout(400)
        assert p.evaluate("document.querySelector('#hub-detail').dataset.v3tab") == "results"
        assert not p.locator(".v3p-evrec").count()
    finally:
        c.close()


def test_a_letter_tapped_before_the_answer_opens_evidence_when_it_is_in(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nfl")
    try:
        p.keyboard.press("Escape")
        held = []
        p.route("**/api/upgrade/line?*", lambda r: held.append(r))
        p.reload()                                                     # nothing in hand
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.locator("#hub-sports [data-id=nfl]").click()
        search(p, WANT["nfl"][0])
        p.wait_for_timeout(300)
        p.locator("#hub-rows tr[data-record] .h-player").first.click()
        p.wait_for_selector(PLAIN)
        assert held and not p.locator("#hub-detail > .v3p-tabs3").count()
        p.locator(LETTER).first.click()
        assert not p.locator("#hub-detail > .v3p-tabs3").count()
        for r in held:
            r.continue_()
        p.unroute("**/api/upgrade/line?*")
        p.wait_for_selector("#hub-detail > .v3p-tabs3")
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab === 'evidence'")
        p.wait_for_timeout(250)
        assert p.evaluate(SEEN)["seen"]
    finally:
        c.close()


def test_back_closes_the_card_after_the_letter(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nfl")
    try:
        p.locator('#hub-detail .v3p-tabs3 [data-v3p-tab="lines"]').click()
        p.locator("#hub-detail").evaluate("e => e.scrollTop = 0")
        p.locator(LETTER).first.click()
        p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab === 'evidence'")
        p.go_back()
        p.wait_for_function("!document.querySelector('#hub-detail .h-card-head') || document.querySelector('#hub-detail').getClientRects().length === 0")
        assert p.locator("#hub-rows tr[data-record]").count()
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ the finger on the bars
BARS = """() => [...document.querySelectorAll('#hub-detail .v3p-top2 [data-v3p-bar]')].map(b => { const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height * .8, b.dataset.v3pBar]; })"""
PICKED = "() => [(document.querySelector('#hub-detail .v3p-top2 [data-v3p-bar][aria-pressed=true]') || {dataset: {}}).dataset.v3pBar || null, (document.querySelector('#hub-detail .v3p-c2__who') || {}).textContent || null]"


def whole_numbers(monkeypatch):
    """games count whole rebounds: ten of them fit a phone (the shared fixture's 26.5 needs a wider bar, so its ten swipe)"""
    old = "const value = i % 4 === 1 ? line : i % 4 === 2 ? Math.max(0, line - 4.5) : line + 3.5;"
    assert old in splits.FIXTURE
    monkeypatch.setattr(splits, "FIXTURE", splits.FIXTURE.replace(old, "const value = Math.max(1, Math.floor(line) + [3, 0, -4, 2][i % 4]);"))


def show_chart(p, n):
    p.locator(f'#hub-detail [data-v3p-n="{n}"]').first.click()
    p.wait_for_timeout(300)
    p.evaluate("document.querySelector('#hub-detail .v3p-top2 .v3p-c2__plot').scrollIntoView({block: 'center'})")
    p.wait_for_timeout(200)


@pytest.mark.parametrize("n,width", [("10", 402), ("10", 390), ("10", 375), ("20", 402)])
def test_a_finger_along_the_bars_shows_ten_games_in_order(browser, env, monkeypatch, n, width):   # noqa: F811
    whole_numbers(monkeypatch)
    c, p = open_fixture(browser, env, monkeypatch, {"width": width, "height": 778}, "dark", "nba")
    try:
        show_chart(p, n)
        put = finger(p)
        view = p.evaluate("(() => { const s = document.querySelector('#hub-detail .v3p-top2 .v3s-scroll'); const r = s.getBoundingClientRect(); return [r.left, r.right, s.scrollWidth > s.clientWidth + 1, s.scrollLeft]; })()")
        bars = [b for b in p.evaluate(BARS) if view[0] + 14 < b[0] < view[1] - 4]
        bars = bars[-10:]
        assert len(bars) >= (10 if n == "10" else 6), (len(p.evaluate(BARS)), view, p.evaluate(BARS)[:2])
        assert view[2] == (n == "20"), view                            # L20 is wider than a phone: it keeps its swipe, a rest starts the picking
        put("touchStart", bars[0][0], bars[0][1])
        if view[2]:
            p.wait_for_timeout(400)
            put("touchMove", bars[0][0] + 1, bars[0][1])
        else:
            put("touchMove", bars[0][0] + 24, bars[0][1])               # (Chromium keeps the first 15px of a finger to itself)
            put("touchMove", bars[0][0], bars[0][1])
        got = [p.evaluate(PICKED)]
        for b in bars[1:]:
            put("touchMove", b[0], b[1])
            got.append(p.evaluate(PICKED))
        assert [g[0] for g in got] == [b[2] for b in bars], got
        assert len({g[1] for g in got}) == len(bars) and all(g[1] for g in got), got     # each one's own game under the chart
        assert p.evaluate("document.querySelector('#hub-detail .v3p-top2 .v3s-scroll').scrollLeft") == view[3]
        put("touchEnd")
        p.wait_for_timeout(250)
        assert p.evaluate(PICKED) == got[-1]                           # the last one stays, through the repaint
        assert p.errors == []
    finally:
        c.close()


SPOT = """() => { const b = document.getElementById('hub-detail'), c = b.querySelector('.v3p-top2 .v3p-c2__plot');
  return {scroll: b.scrollTop, top: c.getBoundingClientRect().top, same: c === window.__plot, wide: !!b.querySelector('.v3p-top2 .v3s-scroll')}; }"""


@pytest.mark.parametrize("games", [5, 3])
def test_a_short_chart_stays_in_place_when_the_finger_lifts(browser, env, monkeypatch, games):   # noqa: F811
    """five bars or fewer need no swipe box of their own. A price or clock repaint came in during the slide, the chart under the finger was
    replaced, and the card jumped by the height of what stood above it"""
    whole_numbers(monkeypatch)
    if games < 5:                                                      # a player with three games: the chart the card opens with
        assert "Array.from({length:24}" in splits.FIXTURE
        monkeypatch.setattr(splits, "FIXTURE", splits.FIXTURE.replace("Array.from({length:24}", "Array.from({length:%d}" % games))
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nba")
    try:
        if games == 5:
            show_chart(p, "5")
        else:
            p.evaluate("document.querySelector('#hub-detail .v3p-top2 .v3p-c2__plot').scrollIntoView({block: 'center'})")
            p.wait_for_timeout(200)
        put, bars = finger(p), p.evaluate(BARS)
        p.evaluate("window.__plot = document.querySelector('#hub-detail .v3p-top2 .v3p-c2__plot')")
        was = p.evaluate(SPOT)
        assert len(bars) == games and not was["wide"] and was["scroll"] > 100, (len(bars), was)
        put("touchStart", bars[0][0], bars[0][1])
        put("touchMove", bars[0][0] + 24, bars[0][1])
        put("touchMove", bars[0][0], bars[0][1])
        got = [p.evaluate(PICKED)[0]]
        for b in bars[1:]:
            put("touchMove", b[0], b[1])
            got.append(p.evaluate(PICKED)[0])
            p.evaluate("document.querySelector('#hub-detail').appendChild(document.createElement('i'))")       # the card is painted again, as for a price
            p.wait_for_timeout(120)
            now = p.evaluate(SPOT)
            assert now["same"] and abs(now["top"] - was["top"]) < 1, (now, was)
        assert got == [b[2] for b in bars]
        put("touchEnd")
        p.wait_for_timeout(300)
        now = p.evaluate(SPOT)
        assert abs(now["top"] - was["top"]) < 1 and abs(now["scroll"] - was["scroll"]) < 1, (now, was)
        assert p.evaluate(PICKED)[0] == bars[-1][2]
        assert p.errors == []
    finally:
        c.close()


def test_a_rested_finger_that_goes_up_moves_the_page_and_keeps_the_pick(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nba")
    try:
        show_chart(p, "20")
        put, b = finger(p), [b for b in p.evaluate(BARS) if 120 < b[0] < 300][0]
        text = "document.querySelector('#hub-detail .v3p-top2 .v3p-c2__detail').textContent"
        top, was, said = p.evaluate("document.querySelector('#hub-detail').scrollTop"), p.evaluate(PICKED), p.evaluate(text)
        assert was[0] != b[2]
        put("touchStart", b[0], b[1])
        p.wait_for_timeout(500)
        assert p.evaluate(PICKED)[0] == b[2]                           # the rest picks
        for i in range(1, 9):
            put("touchMove", b[0] + i, b[1] - 20 * i)
        assert p.evaluate(PICKED) == was and p.evaluate(text) == said
        put("touchEnd")
        p.wait_for_timeout(400)
        assert p.evaluate("document.querySelector('#hub-detail').scrollTop") > top + 80
        assert p.evaluate(PICKED) == was and p.evaluate(text) == said
        assert p.errors == []
    finally:
        c.close()


def test_a_finger_resting_at_the_edge_of_twenty_games_goes_on_to_the_older_ones(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nba")
    try:
        show_chart(p, "20")
        put, q = finger(p), "document.querySelector('#hub-detail .v3p-top2 .v3s-scroll').scrollLeft"
        left, b = p.evaluate(q), [b for b in p.evaluate(BARS) if 180 < b[0] < 330][-1]
        # every pick is written down as it happens (looking from outside would miss some on a slow machine)
        p.evaluate("""window.__got = []; new MutationObserver(() => {
            const b = document.querySelector('#hub-detail .v3p-top2 [data-v3p-bar][aria-pressed=true]');
            if (b) __got.push(+b.dataset.v3pBar);
        }).observe(document.querySelector('#hub-detail .v3p-top2'), {subtree: true, attributes: true, attributeFilter: ['aria-pressed']})""")
        put("touchStart", b[0], b[1])
        p.wait_for_timeout(400)
        for x in range(int(b[0]), 60, -8):
            put("touchMove", x, b[1])
        p.wait_for_timeout(1500)
        got = p.evaluate("__got.slice()")
        games = list(dict.fromkeys(got))
        assert games == list(range(games[0], games[0] + len(games))) and len(games) >= 10, (got, p.evaluate(q), left)      # one game after the other, none left out
        assert p.evaluate(q) < left
        put("touchEnd")
        p.wait_for_timeout(300)
        assert int(p.evaluate(PICKED)[0]) == p.evaluate("__got.at(-1)")
        now = [x for x in p.evaluate(BARS) if x[2] == p.evaluate(PICKED)[0]][0]
        assert 30 < now[0] < 372, now                                  # still in sight after the lift
        assert p.errors == []
    finally:
        c.close()


def test_up_and_down_over_the_bars_scrolls_and_picks_nothing(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nba")
    try:
        show_chart(p, "10")
        put, b = finger(p), p.evaluate(BARS)[4]
        top, was = p.evaluate("document.querySelector('#hub-detail').scrollTop"), p.evaluate(PICKED)
        assert was[0] != b[2]
        put("touchStart", b[0], b[1])
        for i in range(1, 9):
            put("touchMove", b[0] + i, b[1] - 20 * i)
        put("touchEnd")
        p.wait_for_timeout(400)
        assert p.evaluate("document.querySelector('#hub-detail').scrollTop") > top + 80
        assert p.evaluate(PICKED) == was
    finally:
        c.close()


def test_a_wide_chart_still_swipes(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nba")
    try:
        show_chart(p, "20")
        put, q = finger(p), "document.querySelector('#hub-detail .v3p-top2 .v3s-scroll').scrollLeft"
        left, b, was = p.evaluate(q), [b for b in p.evaluate(BARS) if 60 < b[0] < 340][0], p.evaluate(PICKED)
        assert was[0] != b[2]
        put("touchStart", b[0], b[1])
        for i in range(1, 9):
            put("touchMove", b[0] + 22 * i, b[1])
        put("touchEnd")
        p.wait_for_timeout(500)
        assert p.evaluate(q) < left - 60
        assert p.evaluate(PICKED) == was
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ the ring round the name
def test_no_ring_on_a_card_nobody_has_touched_and_one_for_the_keyboard(browser, env, monkeypatch):   # noqa: F811
    monkeypatch.setattr(workspace_alerts, "configured", lambda: True)
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nba")
    try:
        link = deep_link(p.evaluate("document.getElementById('hub-detail').dataset.id"))
        q = c.new_page()
        q.goto(env.url + link)
        q.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=30000)
        ring = "() => { const a = document.activeElement, s = getComputedStyle(a); return [a.id, s.outlineStyle, a.matches(':focus-visible')]; }"
        q.wait_for_function("document.querySelector('#hub-detail').contains(document.activeElement)")
        assert q.evaluate("document.querySelector('#hub-detail').hasAttribute('data-touch')")
        assert q.evaluate(ring)[1] == "none", q.evaluate(ring)
        q.keyboard.press("Tab")
        assert q.evaluate("document.querySelector('#hub-detail').contains(document.activeElement)")
        assert q.evaluate(ring)[1] != "none", q.evaluate(ring)
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ crests
CIRCLES = """() => [...document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team')].map(t => { const i = t.querySelector(':scope > .v3f-team.is-in'), m = t.querySelector(':scope > .mp-club');
  const on = e => !!e && e.getClientRects().length > 0; return [t.querySelector('b').textContent, on(i) ? 'crest' : on(m) ? m.textContent : '', Math.round(t.closest('.v3p-match').getBoundingClientRect().height)]; })"""


def crest_page(browser, env, monkeypatch, answers):   # noqa: F811
    """the card with a list that names a crest for each side; answers(address) -> status"""
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nba")
    asked = []
    names = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team > b')].map(b => b.textContent)")
    urls = {n: f"/img/t/nba/{'ab'[i]}.webp?v=1" for i, n in enumerate(names)}
    c.route("**/img/index/nba.json*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"p": {"x": ["", "", ""]}, "n": {}, "tn": urls})))

    def picture(r):
        asked.append(r.request.url.split("/img/")[1])
        st = answers(asked)
        r.fulfill(status=st, content_type="image/png", body=png(64, 64) if st == 200 else b"")
    c.route("**/img/t/nba/*", picture)
    p.add_init_script("Math.random = () => 0")                         # 3 s, the shortest wait
    p.reload()
    p.wait_for_selector("#hub-detail > .v3p-tabs3, #hub-rows tr[data-record]", timeout=30000)
    if not p.locator("#hub-detail > .v3p-tabs3").count():
        p.locator("#hub-rows tr[data-record] .h-player").first.click()
        p.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=30000)
    return c, p, asked


def test_a_failed_crest_is_asked_for_once_more_and_the_letters_stand_meanwhile(browser, env, monkeypatch):   # noqa: F811
    c, p, asked = crest_page(browser, env, monkeypatch, lambda asked: 502)
    try:
        p.wait_for_timeout(900)
        first = p.evaluate(CIRCLES)
        assert all(re.fullmatch(r"[A-Z0-9]{2}", x[1]) for x in first), first          # two letters, never an empty circle
        # one name on one line, the other on two: both circles still stand side by side
        tops = p.evaluate("""() => { const b = document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team > b')[1], was = b.textContent; b.textContent = 'Sunderland AFC';
            const y = [...document.querySelectorAll('#hub-detail .v3p-match .mp-club')].map(e => e.getBoundingClientRect().top), two = b.getClientRects()[0].height; b.textContent = was; return [y, two]; }""")
        assert tops[1] > 30 and len(tops[0]) == 2 and abs(tops[0][0] - tops[0][1]) < 1, tops
        for _ in range(4):
            p.evaluate("document.querySelector('#hub-detail').appendChild(document.createElement('i')).remove()")
            p.wait_for_timeout(1200)
        p.wait_for_timeout(1500)
        by = {u: asked.count(u) for u in set(asked)}
        assert by and set(by.values()) == {2}, by                      # once, and once more: the third try is far later
        assert p.evaluate(CIRCLES) == first
    finally:
        c.close()


def test_a_crest_that_failed_once_is_there_after_the_second_try_at_the_same_height(browser, env, monkeypatch):   # noqa: F811
    c, p, asked = crest_page(browser, env, monkeypatch, lambda asked: 502 if asked.count(asked[-1]) < 2 else 200)
    try:
        p.wait_for_timeout(900)
        first = p.evaluate(CIRCLES)
        assert all(re.fullmatch(r"[A-Z0-9]{2}", x[1]) for x in first), first           # two letters until then
        assert {asked.count(u) for u in asked} == {1}, asked                             # and no second question at once
        high = first[0][2]
        p.wait_for_function("document.querySelectorAll('#hub-detail .v3p-match .v3f-team.is-in').length === 2", timeout=12000)
        now = p.evaluate(CIRCLES)
        assert [x[1] for x in now] == ["crest", "crest"] and now[0][2] == high, (now, high)
    finally:
        c.close()


def test_a_crest_whose_first_answer_is_slow_and_bad_still_gets_its_second_try(browser, env, monkeypatch):   # noqa: F811
    """a restart of the site: the 502 comes after seconds. The strip was drawn twice by then, two pictures failed with one answer, and that
    counted as both tries: no crest until the page was loaded again"""
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nba")
    try:
        names = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-match .sc-matchup__team > b')].map(b => b.textContent)")
        urls, held, asked, bad = {n: f"/img/t/nba/{'ab'[i]}.webp?v=1" for i, n in enumerate(names)}, [], [], [True]
        c.route("**/img/index/nba.json*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps({"p": {"x": ["", "", ""]}, "n": {}, "tn": urls})))

        def picture(r):
            asked.append(r.request.url.split("/img/")[1])
            held.append(r) if bad[0] else r.fulfill(status=200, content_type="image/png", body=png(64, 64))
        c.route("**/img/t/nba/*", picture)
        p.add_init_script("Math.random = () => 0")
        p.reload()
        p.wait_for_selector("#hub-detail > .v3p-tabs3, #hub-rows tr[data-record]", timeout=30000)
        if not p.locator("#hub-detail > .v3p-tabs3").count():
            p.locator("#hub-rows tr[data-record] .h-player").first.click()
            p.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=30000)
        p.wait_for_function("document.querySelectorAll('#hub-detail .v3p-match .v3f-team').length === 2")
        # the strip drawn a second time while the first pictures still wait
        p.evaluate("document.querySelectorAll('#hub-detail .v3p-match .v3f-team').forEach(i => i.remove()); document.querySelector('#hub-detail').appendChild(document.createElement('i'))")
        p.wait_for_function("document.querySelectorAll('#hub-detail .v3p-match .v3f-team').length === 2")
        p.wait_for_timeout(1200)
        bad[0] = False
        for r in held:
            r.fulfill(status=502, content_type="image/png", body=b"")
        p.wait_for_function("document.querySelectorAll('#hub-detail .v3p-match .v3f-team.is-in').length === 2", timeout=12000)
        assert [x[1] for x in p.evaluate(CIRCLES)] == ["crest", "crest"]
    finally:
        c.close()


def test_one_team_written_two_ways_has_one_crest(cache, monkeypatch):   # noqa: F811
    recs = [_rec("nba", "nba:player:espn:1", "One", "NYK", "NY"), _rec("nba", "nba:underdog:2", "Two", "NYK", "NYK"), _rec("nba", "nba:player:espn:3", "Three", "SAS", "SA"),
            _rec("nba", "nba:underdog:4", "Four", "SAS", "SAS"), _rec("nba", "nba:player:espn:5", "Five", "GSW", "GS"), _rec("nba", "nba:underdog:6", "Six", "GSW", "GSW")]
    body = json.dumps({"records": recs}).encode()
    monkeypatch.setattr(ix, "_records", lambda srv, sport: (body, json.loads(body)["records"], {"body": body}))
    ix.build(None, "nba")
    for k in list(ic._SRC):
        ic.fetch_one(k, get=lambda u: png(600, 436) if "headshots" in u else png(300, 300, (len(u), ord(u[-5]), 20, 255)))
    out = json.loads(ix.build(None, "nba")[1])["tn"]
    assert {k: v.split("?")[0] for k, v in out.items()} == {"NYK": "/img/t/nba/ny.webp", "SAS": "/img/t/nba/sa.webp", "GSW": "/img/t/nba/gs.webp"}


def test_a_pick_on_slips_takes_the_photo_of_its_own_players_id():
    """two Dota players of one nickname: the pick's board record says which one (web/v3/faces.js, no browser, no picture read)"""
    code = (Path(__file__).resolve().parents[1] / "web/v3/faces.js").read_text(encoding="utf-8")
    code = code[code.index("  function legPid("):code.index("    /* Auto-build cards: every leg")] + "  }\n"
    run = """
const window = {ScoutV3: {boardRecs: () => ({a: {sport: 'dota', player: {name: 'Nine', id: 'dota:player:7'}}, b: {sport: 'dota', player: {name: 'Nine', id: 'dota:player:9'}}, c: {sport: 'cs2', player: {name: 'Nine', id: 'x'}}})}};
const SPORT_OF = {DOTA2: 'dota'}, seen = [], ownText = () => 'Nine', espnPid = () => '', paint = () => {}, face = (...a) => { seen.push(a); return null; };
const leg = id => { const nm = {getAttribute: () => id, querySelector: () => ({textContent: 'DOTA2'})}; return {querySelector: s => s === '.u-leg-name' ? nm : {}}; };
legs({querySelectorAll: () => ['a', 'b', 'c', 'gone'].map(leg)});
console.log(JSON.stringify(seen));
"""
    got = [json.loads(subprocess.run(["node", "-"], input="const CREST = %s;\n" % on + code + run, text=True, capture_output=True, check=True, timeout=20).stdout) for on in ("true", "false")]
    assert got[0] == [["dota", "Nine", "dota:player:7"], ["dota", "Nine", "dota:player:9"], ["dota", "Nine", ""], ["dota", "Nine", ""]]      # another sport's or an unknown pick: by name, as before
    assert got[1] == [["dota", "Nine", ""]] * 4


# ------------------------------------------------------------------------------------------------ the match-up rows
FACTS = {"allowed": {"rate": 4.04, "mean": 3.96, "rank": 3, "total": 30, "unit": "game", "role": ""}, "match": {"rank": 2, "total": 9, "share": 20, "pct": 80, "basis": "L10 avg"}, "win": 0.5}


@pytest.mark.parametrize("facts,rows", [(FACTS, 2), ({**FACTS, "allowed": None}, 1), ({"allowed": None, "match": None}, 0), (None, 0)])
def test_match_up_rows_are_the_board_cards_numbers_or_nothing(browser, env, monkeypatch, facts, rows):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nba")
    try:
        asked = []
        p.evaluate("f => { ScoutV3.matchFacts = () => { if (!f) throw Error('none'); return f; }; }", facts)
        p.on("request", lambda r: asked.append(r.url) if "/api/" in r.url else None)
        if not p.locator('#hub-detail .v3p-tabs3 [data-v3p-tab="matchup"]').count():
            pytest.skip("no Matchup tab on this fixture card")
        p.locator('#hub-detail .v3p-tabs3 [data-v3p-tab="matchup"]').click()
        p.wait_for_timeout(300)
        got = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-extra .v3p-mr3 dl > div')].map(d => d.textContent)")
        fixed = [g for g in got if " allow" in g or "Place in this match" in g]
        assert len(fixed) == rows, got
        if facts and facts["allowed"]:
            # the list counts per player: "allow 4.0 per game" would be a whole team's rebounds
            assert "4.0 per player a game" in fixed[0] and "3rd most of 30 teams, average 4.0 per player" in fixed[0] and "4.0 per game" not in fixed[0], fixed
        if facts and facts["match"]:
            assert "#2 of 9" in fixed[-1] and "average of the last 10" in fixed[-1], fixed
        assert not any(re.search(r"\b0 of 0\b|NaN|undefined|null", g) for g in got), got
        assert not asked, asked
        no_h_scroll(p)
        assert p.errors == []
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ light theme
PALE = """() => { const S = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const P = c => { S.clearRect(0, 0, 1, 1); S.fillStyle = 'rgba(0,0,0,0)'; S.fillStyle = c; S.fillRect(0, 0, 1, 1); const d = S.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const mix = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const L = c => { const f = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const R = (a, b) => { a = L(a); b = L(b); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); };
  const box = document.getElementById('hub-detail'), out = [], w = document.createTreeWalker(box, NodeFilter.SHOW_TEXT); let n, seen = 0;
  while (n = w.nextNode()) {
    const e = n.parentElement, t = n.data.trim(), r = document.createRange(); r.selectNodeContents(n); const q = r.getBoundingClientRect(), s = getComputedStyle(e);
    if (!t || e.closest('.v3p-match') || q.width < 2 || q.height < 2 || s.visibility === 'hidden') continue;         /* the match strip is a picture of two colours: measured on its pixels */
    let op = 1; const ch = [];
    for (let x = e; x; x = x.parentElement) { const c = getComputedStyle(x); op *= +c.opacity; if (c.clipPath.includes('inset(50') || c.clip.startsWith('rect(0')) op = 0;
      ch.push([c.backgroundColor, c.backgroundImage.includes('gradient') ? c.backgroundImage.match(/(rgba?|color|oklab|oklch|hsl)\\([^()]*\\)|#[0-9a-f]{3,8}/gi) || [] : []]); }
    if (op < .05) continue;
    let bg = [[255, 255, 255, 1]];
    for (const [c, st] of ch.reverse()) { const p = P(c); bg = bg.map(b => mix(p, b)); if (st.length) { const m = []; for (const b of bg) for (const g of st) m.push(mix(P(g), b)); bg = m.slice(0, 12); } }
    let f = P(s.color); f[3] *= op;
    /* a tab cut off by the end of the row shows an arrow in place of its name (player3.css data-tab-edge): the arrow is what must be seen */
    if (!f[3] && e.matches('.v3p-tabs3__in button[data-tab-edge][aria-selected="false"]:not(:focus-visible)')) {
      const k = getComputedStyle(e, '::after'), row = getComputedStyle(e.parentElement);
      const drawn = !['none', 'normal'].includes(k.content) && k.display !== 'none' && k.visibility === 'visible' && [k.width, k.height, k.borderTopWidth, k.borderRightWidth].every(v => parseFloat(v) > 0)
        && (row.maskImage || row.webkitMaskImage || 'none') === 'none';
      if (drawn) { f = P(k.borderTopColor); f[3] *= op * k.opacity; }
    }
    const m = Math.min(...bg.map(b => R(mix(f, b), b))); seen++;
    if (m < 4.5 || parseFloat(s.fontSize) < 11) out.push([t.slice(0, 30), +m.toFixed(2), s.fontSize, e.className]);
  }
  return [seen, out]; }"""


@pytest.mark.parametrize("sport", ["nba", "nfl", "cs2"])
def test_every_word_of_the_light_card_can_be_read(browser, env, monkeypatch, sport):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "light", sport)
    try:
        for tab in p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => b.dataset.v3pTab)"):
            p.evaluate("t => document.querySelector(`#hub-detail .v3p-tabs3 [data-v3p-tab=\"${t}\"]`).click()", tab)
            p.wait_for_timeout(350)
            seen, bad = p.evaluate(PALE)
            assert seen > 15 and not bad, (tab, bad)
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ the reason in one sentence
def test_the_reason_is_one_sentence_of_the_cards_own_numbers(browser, env, monkeypatch):   # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_ON", "why")
    c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nba")
    try:
        say = p.locator("#hub-decision .v3p-fold3.is-why > summary span").inner_text()
        m = re.fullmatch(r"(?:Projected (\d+\.\d), line [\d.]+(?:\. |, but )?)?(?:(Over|Under) in (\d+) of the last (\d+)(?: \((\d+) push(?:es)?\))?(?:, but (?:Over|Under) in \d+ of the last \d+(?: \(\d+ push(?:es)?\))?)?\.)?(?: Projected \d+\.\d\.)?", say)
        assert m and say, say
        assert not re.search(r"because|sure|lock|record|rate", say, re.I)
        assert p.locator("#hub-detail .v3p-parlay-sig").count() == 0                    # not a second time over the chart
        cells = p.locator("#hub-detail .v3p-parlay-strip").inner_text()
        side = p.evaluate("document.querySelector('#hub-decision .h-side-toggle [aria-pressed=true]').dataset.id")
        if m.group(2) and m.group(2).lower() == side:
            assert m.group(3) + "/" in cells, (say, cells)
        assert p.evaluate("(() => { const e = document.querySelector('#hub-decision .v3p-fold3 > summary span'); return e.getClientRects().length && Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight)); })()") <= 2
    finally:
        c.close()


def test_on_a_computer_the_reason_stands_in_the_pick_itself(browser, env, monkeypatch):   # noqa: F811
    c, p = open_fixture(browser, env, monkeypatch, DESK, "dark", "nba")
    try:
        first = p.locator("#hub-decision .v3p-cmp3__t:visible")
        say = first.first.inner_text()
        assert first.count() == 1 and re.search(r"^(Over|Under) in \d+ of the last \d+", say), say
        assert "Projected" not in say and p.locator("#hub-decision .v3p-scale3:visible").count() == 1       # the bar under it shows projection and line: once
        assert p.locator("#hub-detail .v3p-parlay-sig").count() == 0
        no_h_scroll(p)
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE402, DESK], ids=["402", "computer"])
def test_without_a_projection_and_a_book_price_the_last_games_are_still_told(browser, env, monkeypatch, size):   # noqa: F811
    def bare(d):
        d["record"]["scout"]["projection"] = None
        d["books"] = [b for b in d.get("books") or [] if b.get("platform") in ("prizepicks", "underdog")]
    orig = splits.context

    def ctx(b, e, s, user="the-owner"):
        c = orig(b, e, s)
        page = c.new_page

        def new_page():
            p = page()
            reshape(p, "**/api/upgrade/line?*", bare)
            return p
        c.new_page = new_page
        return c
    monkeypatch.setattr(splits, "context", ctx)
    c, p = open_fixture(browser, env, monkeypatch, size, "dark", "lol")
    try:
        say = p.locator("#hub-decision .v3p-cmp3")
        assert re.fullmatch(r"(Over|Under) in \d+ of the last \d+.*\.", say.inner_text().strip()), say.inner_text()
        assert say.locator(":scope > .v3p-cmp3__t").is_visible() and not say.locator("summary").count()        # nothing to fold out, so no "Details"
        assert p.locator("#hub-detail .v3p-parlay-sig").count() == 0                    # once, at the top
        no_h_scroll(p)
        assert p.errors == []
    finally:
        c.close()


def test_switched_off_the_two_figures_stay(browser, env, monkeypatch):   # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "why")
    c, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nba")
    try:
        assert not p.locator("#hub-detail .is-why").count() and " projected" in p.locator("#hub-decision .v3p-fold3 > summary").inner_text()
        assert re.search("Model", p.locator("#hub-detail .v3p-parlay-sig b").inner_text(), re.I)
    finally:
        c.close()


def test_the_projection_line_first_has_its_switch(browser, env, monkeypatch):   # noqa: F811
    first = "document.querySelector('#hub-detail .v3p-evfull3 .v3p-ev3 > header').nextElementSibling.classList.contains('v3p-ev3__used')"
    for on in ("", "evline"):
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", ",".join({"calmedge", "evline", "evtop", "folding", "tour5", "why"} - set(on.split(","))))
        c, p = open_fixture(browser, env, monkeypatch, PHONE402, "dark", "nfl")
        try:
            p.locator(LETTER).first.click()
            p.wait_for_function("document.querySelector('#hub-detail').dataset.v3tab === 'evidence'")
            p.wait_for_timeout(250)
            assert p.evaluate(first) is bool(on) and p.evaluate(SEEN)["seen"]
        finally:
            c.close()


# ------------------------------------------------------------------------------------------------ the row that stays on top (waits)
FOLD = """() => { const b = document.querySelector('.v3p-foldbar'), d = document.getElementById('hub-detail'), t = d.querySelector('.v3p-tabs3').getBoundingClientRect();
  const r = b && b.getBoundingClientRect(), on = !!b && getComputedStyle(b).visibility === 'visible';
  return {on, text: b ? [...b.querySelectorAll('b,i')].map(x => x.textContent) : null, top: b && Math.round(r.top - d.getBoundingClientRect().top), under: b && Math.round(t.top - r.bottom),
    taps: b ? [...b.querySelectorAll('button')].map(x => [x.className, Math.round(x.getBoundingClientRect().width), Math.round(x.getBoundingClientRect().height)]) : [],
    cut: b ? [...b.querySelectorAll('p span')].some(x => x.scrollWidth > x.clientWidth) : null}; }"""


@pytest.mark.parametrize("sport,width", [("cs2", 402), ("lol", 402), ("nfl", 320)])
def test_the_row_on_top_says_what_the_card_says(browser, env, monkeypatch, sport, width):   # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_ON", "folding")
    c, p = open_fixture(browser, env, monkeypatch, {"width": width, "height": 700}, "light", sport)
    try:
        box = p.locator("#hub-detail")
        box.evaluate("e => e.scrollTop = 0")
        p.wait_for_timeout(150)
        room = p.evaluate("() => { const b = document.querySelector('.v3p-foldbar'), y = () => document.getElementById('hub-decision').getBoundingClientRect().top; const a = y(); b.remove(); const z = y(); document.getElementById('hub-detail').after(b); return [a, z]; }")
        assert room[0] == room[1] and not p.evaluate(FOLD)["on"]                       # no room at the top, nothing to see
        box.evaluate("e => e.scrollTop = 5000")
        p.wait_for_timeout(200)
        f = p.evaluate(FOLD)
        name = p.evaluate("document.querySelector('#hub-card-title').firstChild.data.trim()")
        assert f["on"] and f["top"] == 0 and f["under"] == 0 and not f["cut"], f       # the tabs stand right under it
        line, letter, chance = p.evaluate("[document.querySelector('#hub-decision .v3p-sel3 h4'), document.querySelector('#hub-decision .h-dec-chance :is(.h-grade,.h-grade-text)'), document.querySelector('#hub-decision .h-dec-chance > b')].map(n => n ? n.textContent.replace(/\\s+/g, ' ').trim() : '')")
        said = ["Lean " + line] if letter.startswith("Lean ") else [line] + [letter] * bool(re.fullmatch("[A-F][+-]?", letter))         # a letter or a Lean, no other word
        assert f["text"] == [name] + said + [chance]
        assert re.search(r"\d\.\d%$", f["text"][-1]), f
        assert [t[0] for t in f["taps"]] == ["h-back", "h-share", "h-star"] and all(t[1] >= 44 and t[2] >= 44 for t in f["taps"]), f
        no_h_scroll(p)
        p.locator('#hub-detail .v3p-tabs3 [data-v3p-tab="lines"]').click()
        p.wait_for_timeout(300)
        assert p.evaluate("(() => { const t = document.querySelector('#hub-detail .v3p-tabs3').getBoundingClientRect(), c = [...document.querySelectorAll('#hub-detail > .v3p-tabs3 ~ :not(.h-card-tabs)')].find(n => n.getClientRects().length); return c.getBoundingClientRect().top >= t.bottom - 1; })()")
        p.locator(".v3p-foldbar .h-back").click()
        p.wait_for_function("document.getElementById('hub-card').hidden")
        assert p.locator(".v3p-foldbar:visible").count() == 0
        assert p.errors == []
    finally:
        c.close()
