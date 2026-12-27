"""proj-bar-1224: Grader's projection as a dashed bar beside the games of the card's chart (web/v3/player.js chartProj, splits.js, player3.css).
One decimal, a column of its own that is never counted as a game, room for the newest date, and only where it speaks of the same bet: not on a
moved test line, not beside results of another period, not on a line whose chance is held back. Chromium and WebKit, made-up games."""
import re

import pytest

from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_launch_card_browser import whole_numbers
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_player_splits_browser import open_fixture, switches  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import open3
from tests.test_ui_v3_player_browser import setup
from tests.test_ui_v3_player_qa_browser import page_with
from tests.test_upgrade_browser import env  # noqa: F401

BOTH = pytest.mark.parametrize("which", ["chromium", "webkit"])
CHART = """() => { const q = s => document.querySelector('#hub-detail .v3p-top2 ' + s), at = n => { const r = n.getBoundingClientRect(); return [r.left, r.right]; };
  const plot = q('.v3p-c2__plot'), box = plot.closest('.v3s-scroll') || plot, bars = [...plot.querySelectorAll('[data-v3p-bar]')], own = plot.querySelector('.v3p-c2__proj'), last = bars[bars.length - 1];
  const axis = [...plot.querySelectorAll('.v3p-c2__axis span')].map(n => (n.firstElementChild || n).getBoundingClientRect().right), left = Math.max(...axis);
  return {games: bars.length, all: plot.querySelectorAll('.v3p-c2__bar').length, box: at(box), left, bars: bars.map(at), date: at(last.querySelector('small')), scroll: box.scrollWidth > box.clientWidth + 1,
    cap: q('.v3p-c2__cap').textContent, own: own && {at: at(own), say: own.getAttribute('aria-label'), role: own.getAttribute('role'), num: own.querySelector('b').textContent, word: at(own.querySelector('small')),
      back: getComputedStyle(own.querySelector('b')).backgroundColor, size: parseFloat(getComputedStyle(own.querySelector('b')).fontSize), tall: own.querySelector('i').getBoundingClientRect().height}}; }"""


def press(p, n):
    p.locator(f'#hub-detail .v3p-c2__seg [data-v3p-n="{n}"]').first.click()
    p.wait_for_timeout(400)


@BOTH
@pytest.mark.parametrize("width", [375, 402, 536, 1366])
def test_the_projection_stands_in_a_column_of_its_own(engines, env, monkeypatch, which, width):  # noqa: F811
    whole_numbers(monkeypatch)
    c, p = open_fixture(engines(which), env, monkeypatch, {"width": width, "height": 778}, "dark", "nba")
    try:
        said = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record.scout.projection")
        p.wait_for_function("document.querySelector('#hub-detail .v3s-readout').textContent.includes('of 24')")      # the longer list of games is in
        for n in (5, 10, 20):
            press(p, n)
            f = p.evaluate(CHART)
            own = f["own"]
            assert f["games"] == f["all"] == n and own, f
            assert own["num"] == f"{said:.1f}" and re.fullmatch(r"Projection \d+\.\d\D+", own["say"]) and own["role"] == "img", own
            assert own["say"].split()[1] == own["num"]
            assert own["at"][0] >= f["bars"][-1][1] - 1 and f["date"][1] + 2 <= own["word"][0], (n, f)             # after the newest game, clear of its date
            assert own["back"] not in ("transparent", "rgba(0, 0, 0, 0)") and own["size"] >= 11 and own["tall"] > 3, own
            assert "projection" not in f["cap"].lower()
            if f["scroll"]:                                                          # what stands at the left edge is a whole game
                assert min(abs(a - f["left"]) for a, _ in f["bars"]) <= 6, (n, f)
            else:
                assert f["bars"][0][0] >= f["box"][0] - 1 and own["at"][1] <= f["box"][1] + 1, (n, f)
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth") and not p.errors
    finally:
        c.close()


def test_on_the_smallest_phone_the_games_keep_the_room(engines, env, monkeypatch):  # noqa: F811
    c, p = open_fixture(engines("chromium"), env, monkeypatch, {"width": 320, "height": 700}, "dark", "nba")
    try:
        for n in (5, 10):
            press(p, n)
            f = p.evaluate(CHART)
            assert f["own"] is None and f["games"] == n and p.locator("#hub-detail .v3p-c2__plot.has-proj").count() == 0, f
        assert not p.errors
    finally:
        c.close()


@BOTH
def test_a_moved_test_line_takes_it_away_and_back(engines, env, monkeypatch, which):  # noqa: F811
    c, p = open_fixture(engines(which), env, monkeypatch, {"width": 402, "height": 778}, "light", "nba")
    try:
        mine = "!!document.querySelector('#hub-detail .v3p-top2 .v3p-c2__proj')"
        assert p.evaluate(mine)
        field = p.locator("#hub-detail .v3s-tools [data-split-line]").first
        was = field.input_value()
        for value, on in ((str(float(was) + 1), False), (was, True)):
            field = p.locator("#hub-detail .v3s-tools [data-split-line]").first
            field.fill(value)
            field.press("Enter")
            p.wait_for_function(("" if on else "!") + "(" + mine + ")")
        assert not p.errors
    finally:
        c.close()


def held(short, **more):
    return lambda d: d["record"]["scout"].update(hold={"label": short, "short": short, "reason": "For the test."}, **more)


CASES = {
    "plain": (lambda d: None, True),
    "side line": (held("Graded at 20.5 \u00b7 Lean", std={"line": 20.5}), True),
    "chance held": (lambda d: d["record"]["scout"].update(chance_withheld=True), False),
    "out": (held("Ruled out"), False),
    "role": (held("Role change"), False),
    "old price": (held("Price too old"), False),
    "none": (lambda d: d["record"]["scout"].update(projection=None), False),
    "form only": (lambda d: (d["record"]["scout"].update(projection=None), d["record"].update(point_estimate={"model": "history-p1", "projection": 21.4, "n": 20}))[0], False),
    "other period": (lambda d: d["history"].update(scope="first_half", scope_label="First half"), False),
}


@pytest.mark.parametrize("case", list(CASES))
def test_it_is_drawn_only_where_it_speaks_of_this_bet(engines, env, monkeypatch, case):  # noqa: F811
    change, drawn = CASES[case]
    setup(env, monkeypatch, "dark")
    monkeypatch.setenv("SCOUT_LIVE_LINES", "0")          # only the card's document is altered here: with live lines on a card goes by its row
    c, p = page_with(engines("chromium"), env, {"width": 402, "height": 778}, "dark", [("**/api/upgrade/line?sport=nba*", lambda d: change(d) and None)])
    try:
        p.evaluate("localStorage.setItem('scout-card-layout', '3')")
        p.reload()
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
        open3(p, "nba", "Karl")
        p.wait_for_selector("#hub-detail .v3p-c2__plot")
        assert (p.locator("#hub-detail .v3p-c2__proj").count() == 1) is drawn, p.locator("#hub-detail .v3p-c2").first.inner_text()
        assert p.locator("#hub-detail .v3p-top2 .v3p-c2__bar").count() == p.locator("#hub-detail .v3p-top2 [data-v3p-bar]").count()
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [402, 536, 1366])
def test_the_chart_stands_above_the_strip_and_the_strip_has_no_hole(engines, env, monkeypatch, width):  # noqa: F811
    c, p = open_fixture(engines("chromium"), env, monkeypatch, {"width": width, "height": 850}, "dark", "nba")
    where = """() => { const q = s => document.querySelector('#hub-detail .v3p-top2 ' + s), strip = q('.v3p-parlay-strip'), s = strip.getBoundingClientRect(), cells = [...strip.children].map(n => n.getBoundingClientRect());
      const dec = document.querySelector('#hub-decision'), low = s => { const n = dec.querySelector(s); return n ? n.getBoundingClientRect().bottom : null; };
      return {plot: q('.v3p-c2__plot').getBoundingClientRect().bottom, strip: s.top, n: cells.length, full: cells.reduce((a, r) => a + r.width * r.height, 0) / (s.width * s.height),
        first: [low('.v3p-sel3 h4'), low('.h-dec-chance > b')], tall: innerHeight, top: document.querySelector('#hub-detail').scrollTop}; }"""
    try:
        f = p.evaluate(where)
        assert f["top"] == 0 and all(y and y < f["tall"] - 60 for y in f["first"]), f          # the first screen still says line and chance
        assert f["plot"] < f["strip"] and f["full"] > .93, f
        assert not p.errors
    finally:
        c.close()


def test_a_player_with_four_games_has_a_whole_strip(engines, env, monkeypatch):  # noqa: F811
    import tests.test_player_splits_browser as splits
    assert "Array.from({length:24}" in splits.FIXTURE
    monkeypatch.setattr(splits, "FIXTURE", splits.FIXTURE.replace("Array.from({length:24}", "Array.from({length:4}"))
    c, p = open_fixture(engines("chromium"), env, monkeypatch, {"width": 402, "height": 778}, "dark", "nba")
    try:
        f = p.evaluate("""() => { const n = document.querySelector('#hub-detail .v3p-parlay-strip'), s = n.getBoundingClientRect(), c = [...n.children].map(x => x.getBoundingClientRect());
          return [c.length, c.reduce((a, r) => a + r.width * r.height, 0) / (s.width * s.height), n.textContent]; }""")
        assert f[0] == 4 and f[1] > .93 and "NaN" not in f[2], f
    finally:
        c.close()
