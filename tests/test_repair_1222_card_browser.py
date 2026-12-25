"""repair-1222: the player card's recent-results strip and the bar under the readout print facts only.

The unreviewed push (5ee1e7210) added a "Model vs Form" bar that printed a second Grader chance worked out in the browser
(card 52.7%, bar 43.7% on a real push-basis row), kept that chance while the member moved the research Test line, and
invented three verdict labels. Pinned here, on the real member card with the split tests' deterministic results (every
4th result equals the line, so the window has pushes):
- the bar's chance IS the headline's own printed text, and the bar is absent when the headline prints no chance;
- its past-results figure is the readout's own count for the same line and window, pushes left out;
- no verdict word, no verdict colour class, no role="status"; the screen-reader label never says "hit rate";
- "Pushes, not counted N" is on screen again; nothing counts a push as cleared; tiles name the window they cover;
- the bar is not drawn while the Test line differs from the offered line (as the line inspector);
- every label in the strips is at least 11px."""
import re

import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, DESK
from tests.test_player_splits_browser import open_fixture, switches  # noqa: F401  (switches: the card's feature flags)

READ = r"""() => {
  const d = document.querySelector('#hub-detail'), q = s => d.querySelector(s), on = e => !!e && e.getClientRects().length > 0;
  const text = e => e ? e.textContent.replace(/\s+/g, ' ').trim() : null;
  const head = q('#hub-decision .h-dec-chance > b'), bar = q('.v3p-top2 .v3p-parlay-sig'), strip = q('.v3p-top2 .v3p-parlay-strip');
  const sum = q('.v3p-top2 .v3p-c2__sum'), support = q('.v3p-top2 .v3p-support-strip');
  const small = [...d.querySelectorAll('.v3p-parlay-sig *, .v3p-parlay-strip *, .v3p-support-strip *')]
    .filter(e => on(e) && [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()))
    .map(e => [text(e), parseFloat(getComputedStyle(e).fontSize)]).filter(x => x[1] < 11);
  return {
    headline: text(head), side: (q('#hub-decision .h-side-toggle [aria-pressed=true]') || {dataset: {}}).dataset.id || null,
    bar: bar && on(bar) ? {cls: bar.className, role: bar.getAttribute('role'), label: bar.getAttribute('aria-label'), text: text(bar),
      nums: [...bar.querySelectorAll('b')].map(text), bg: getComputedStyle(bar).backgroundColor,
      inks: [...bar.querySelectorAll('b')].map(b => getComputedStyle(b).color), ink: getComputedStyle(d).getPropertyValue('--c-text')} : null,
    strip: strip && on(strip) ? {label: strip.getAttribute('aria-label'), text: text(strip),
      active: text(strip.querySelector('.v3p-ps-cell.is-active b')), activeSub: text(strip.querySelector('.v3p-ps-cell.is-active span'))} : null,
    readout: text(q('.v3p-top2 .v3s-readout')), sum: sum && on(sum) ? text(sum) : null,
    tiles: support && on(support) ? [...support.children].map(t => [text(t.querySelector('small')), text(t.querySelector('b')), text(t.querySelector('span'))]) : null,
    tilesN: support ? support.getAttribute('data-n') : null, small, all: text(q('.v3p-top2')),
  };
}"""
WORDING = re.compile(r"hit[ -]rate", re.I)
BADGE = re.compile(r"^(Model \+ Form Agree|Model Leads Form|Hot Form · Model Cautious|Model vs Form)Grader (\d{1,3}\.\d%) vs L(\d+) ([\d.]+)%( · [+−][\d.]+ proj cushion)?$")


def facts(p):
    p.wait_for_selector("#hub-detail .v3p-top2 .v3p-parlay-strip")
    return p.evaluate(READ)


def check(f):
    """What must hold in every state of the card."""
    assert not WORDING.search(f["all"]), f["all"]
    assert f["strip"]["label"] == "Recent results, streak and cushion vs line"
    assert f["small"] == []
    assert all(t[2].startswith("Whole series") for t in f["tiles"] or [] if t[0] == "Avg Rounds")      # a CS2 row is a series, not a map
    rate = re.search(r"(Over|Under) ([\d.]+) · ([\d.]+)% \((\d+)/(\d+)\)", f["readout"])
    if f["bar"]:
        got = BADGE.match(f["bar"]["text"])
        assert got and f["bar"]["role"] is None, f["bar"]["text"]                       # the owner's Model vs Form badge, never a live region
        assert re.fullmatch(r"\d{1,3}\.\d%", f["headline"]) and got.group(2) == f["headline"]      # one chance on the card, not two
        model, form = float(got.group(2)[:-1]), float(got.group(4))
        want = ("Model + Form Agree", "is-good") if model >= 55 and form >= 60 else ("Model Leads Form", "is-blue") if model >= 55 and form < 50 \
            else ("Hot Form · Model Cautious", "is-warn") if model < 53 and form >= 65 else ("Model vs Form", "is-mid")
        assert (got.group(1), f["bar"]["cls"]) == (want[0], "v3p-parlay-sig " + want[1])
    return rate


@pytest.mark.parametrize("sport,size,theme", [("nba", PHONE, "dark"), ("nba", DESK, "light"), ("cs2", PHONE, "light")])
def test_bar_repeats_the_headline_chance_and_the_readout_count(browser, env, monkeypatch, sport, size, theme):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "why")                      # with the reason line at the top of the card this badge is not drawn
    _, p = open_fixture(browser, env, monkeypatch, size, theme, sport)
    try:
        f = facts(p)
        rate = check(f)
        assert f["bar"], f                                             # this card's headline prints a chance at the offered line
        assert rate
        # the window has pushes: they are named again, and no count has them in it
        assert re.search(r"Push(es)?, not counted ?[1-9]", f["sum"]), f["sum"]            # (the row is hidden only when there is no push to name)
        hits, decided = int(rate.group(4)), int(rate.group(5))
        assert f["strip"]["active"] == rate.group(3) + "%"             # the pressed window cell prints the readout's own rate
        assert f["strip"]["activeSub"].startswith(f"{hits}/{decided} ")
        window = int(re.search(r"Last (\d+)", f["readout"]).group(1))
        assert decided < window                                         # (the fixture really has pushes in this window)
        for label, _, note in f["tiles"]:
            if label == "Volatility":
                assert note == f"{hits}/{decided} cleared"             # the readout's own count, pushes out
            elif label in ("Home / Away", "Wins / Losses", "Floor / Ceiling"):
                assert note.startswith(f"L{window} "), (label, note)   # each says the window it covers: the one on screen
        if sport == "nba":
            assert any(t[0] == "Home / Away" for t in f["tiles"])
        # the other side: the bar follows the headline, or is absent when the headline prints no chance for that side
        other = "under" if f["side"] == "over" else "over"
        p.locator(f'#hub-detail [data-hub="history-side"][data-id="{other}"]').click()
        p.wait_for_function("s => document.querySelector('#hub-detail .v3s-readout').textContent.toLowerCase().includes(s + ' ')", arg=other)
        g = facts(p)
        check(g)
        assert g["side"] == other
        assert bool(g["bar"]) == bool(re.fullmatch(r"\d{1,3}\.\d%", g["headline"] or "")), g
        p.locator(f'#hub-detail [data-hub="history-side"][data-id="{f["side"]}"]').click()
        p.wait_for_function("s => document.querySelector('#hub-detail .v3s-readout').textContent.toLowerCase().includes(s + ' ')", arg=f["side"])
        # a moved Test line: past results are now about another line, so the bar is not drawn; the strip follows the test line
        p.locator('#hub-detail .v3s-step [data-split-action="raise"]').click()
        p.wait_for_function("() => !document.querySelector('#hub-detail .v3p-top2 .v3p-parlay-sig')")
        h = facts(p)
        check(h)
        assert h["bar"] is None and h["strip"]
        assert h["headline"] == f["headline"]                           # the offer and its chance did not change
        p.locator('#hub-detail .v3s-step [data-split-action="lower"]').click()
        p.wait_for_selector("#hub-detail .v3p-top2 .v3p-parlay-sig")
        back = facts(p)
        check(back)
        assert back["bar"]["text"] == f["bar"]["text"]
        assert p.errors == []
    finally:
        p.context.close()


def test_four_tiles_sit_two_by_two_on_a_phone(browser, env, monkeypatch):
    _, p = open_fixture(browser, env, monkeypatch, PHONE, "dark", "nba")
    try:
        f = facts(p)
        if f["tilesN"] != "4":
            pytest.skip("this card shows %s tiles" % f["tilesN"])
        boxes = p.evaluate("""() => [...document.querySelectorAll('#hub-detail .v3p-top2 .v3p-support-strip > div')].map(e => {
          const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width)]; })""")
        assert len({b[1] for b in boxes}) == 2 and len({b[0] for b in boxes}) == 2     # two rows of two: no tile sits alone
        assert max(b[2] for b in boxes) - min(b[2] for b in boxes) <= 1
    finally:
        p.context.close()
