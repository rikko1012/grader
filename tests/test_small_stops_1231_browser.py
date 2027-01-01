"""small-1231: a slip that does not open says why in plain words when the board on hand knows it: the line moved, the price ended, the line is on
hold. It names the player, asks the server nothing more, and never guesses."""
import pytest

from tests.test_own_pick_open_1231_browser import (DIALOG, NAMES, SAID, adapter, add, again, browser, env, every, exp, ns, page, page_env,  # noqa: F401
                                                   press, slate, slip, stopped)

PUT = """([sport, js]) => { const {T, R} = __draft, l = T.legs[0], b = R.boards[sport], m = b.recs, k = l.book + '|' + l.row_id, was = m.get(k), at = b.at;
  window.__put = () => { m.set(k, was); b.at = at; }; b.at = Date.now(); const r = JSON.parse(JSON.stringify(was)); m.set(k, r); Function('r', 'b', js)(r, b); return l.line; }"""
GENERAL = "The entry needs a fresh check."
CAUSES = [("r.offer.line += 1", "This line moved from {a:g} to {b:g}."), ("r.offer.line += 1; r.offer.revision = 'x'", "This line moved from {a:g} to {b:g}."),
          ("r.offer.expires_at = new Date(Date.now() - 1000).toISOString()", "The price on this line has ended."),
          ("r.inventory_until = Date.now() / 1000 - 1", "The price on this line has ended."), ("r.offer.revision = 'x'", "This offer changed.")]


def says(p, why, asks):
    """these words and no link; a saved pick may have asked the server once (its strict check), a pick of this visit never"""
    if not asks:
        return stopped(p, why)
    p.evaluate("""async () => { document.querySelectorAll('.u-toast').forEach(t => t.textContent = '');
      const {T, openChecked, draftOpenPlan} = __draft, legs = T.legs; await openChecked({platform: legs[0].book, entry_type: 'power', legs}, undefined, draftOpenPlan({legs})).catch(() => {}); }""")
    assert why in p.evaluate(SAID) and not p.locator(DIALOG).count(), (why, p.evaluate(SAID))


@pytest.mark.parametrize("saved", [False, True], ids=["this visit", "after a reload"])
def test_the_stop_names_a_moved_line_an_ended_price_and_a_hold(slate, page, saved):  # noqa: F811
    p = page(slate("nhl", "prizepicks"), "nhl")
    add(p, "nhl", "prizepicks", NAMES[:2])
    slip(p)
    if saved:
        again(p)
        slip(p)
    for change, why in CAUSES:
        line = p.evaluate(PUT, ["nhl", change])
        says(p, f"Not opened: {NAMES[0]}. {why.format(a=line, b=line + 1)} No picks were sent.", saved)
        assert GENERAL not in p.evaluate(SAID)
        p.evaluate("__put()")
    p.evaluate(PUT, ["nhl", "r.state.kind = 'held'"])                                    # held: the words the card has for it, or these
    says(p, f"Not opened: {NAMES[0]}. ", saved)
    assert any(x in p.evaluate(SAID) for x in (" held.", " on hold.")) and GENERAL not in p.evaluate(SAID), p.evaluate(SAID)
    p.evaluate("__put()")


def test_an_old_board_gives_no_number_and_nothing_known_keeps_the_general_words(slate, page):  # noqa: F811
    p = page(slate("nhl", "prizepicks"), "nhl")
    add(p, "nhl", "prizepicks", NAMES[:2])
    slip(p)
    run = """async () => { const {T, openChecked, draftOpenPlan} = __draft, legs = T.legs, plan = draftOpenPlan({legs}); plan.ready = () => null;
      await openChecked({platform: 'prizepicks', entry_type: 'power', legs}, undefined, plan).catch(() => {}); }"""
    p.evaluate(PUT, ["nhl", "r.offer.line += 1; b.at = Date.now() - 600000"])
    p.evaluate(run)
    assert f"Not opened: {NAMES[0]}. This line moved. No picks were sent." in p.evaluate(SAID), p.evaluate(SAID)
    p.evaluate("__put()")
    p.evaluate("async () => { __draft.R.boards.nhl.error = 'down'; }")                       # the board did not load: its rows say nothing
    p.evaluate(PUT, ["nhl", "r.offer.line += 1"])
    p.evaluate(run)
    assert GENERAL in p.evaluate(SAID) and "moved" not in p.evaluate(SAID), p.evaluate(SAID)


def test_an_open_dialog_that_closes_says_why(slate, page):  # noqa: F811
    p = page(slate("nhl", "prizepicks"), "nhl")
    add(p, "nhl", "prizepicks", NAMES[:2])
    slip(p)
    press(p)
    p.wait_for_selector(DIALOG, timeout=10000)
    line = p.evaluate(PUT, ["nhl", "r.offer.line += 1"])
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function(f"!document.querySelector({DIALOG!r})")
    assert f"Not opened: {NAMES[0]}. This line moved from {line:g} to {line + 1:g}." in p.evaluate(SAID), p.evaluate(SAID)
