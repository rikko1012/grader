"""Audit 2026-12-31: a pick the member chose by hand is still theirs after a reload, and "First lock" names the first game to start.

The rule of Dec 28 stays: picks Grader chose take the strict check when they are opened. A pick added by hand carries a seal of who chose
what until when. A changed line, an ended price or another member breaks it, and the strict check runs again. Made-up players only."""
import re

import pytest

import workspace_api
from tests.test_board_first_phone_1222_browser import engine, play  # noqa: F401
from tests.test_member_entry_1229_browser import DIALOG, OPEN, hand  # noqa: F401
from tests.test_upgrade_browser import context, env  # noqa: F401
from tests.test_workspace_api import fresh

LOCK = """() => [...document.querySelectorAll('.sb-sum--slip dl > div')].find(d => d.querySelector('dt').textContent === 'First lock')?.querySelector('dd').textContent || ''"""


def submit(p):
    """what Open itself asked: the slip's own check of the same picks says nothing of who chose them. Open may first wait for a board"""
    seen = []
    keep = lambda r: seen.append(r.post_data_json) if r.url.endswith("/api/upgrade/recheck") and "automated" in r.post_data_json else None      # noqa: E731
    p.on("request", keep)
    p.locator(OPEN).first.click()
    for n in range(200):
        if n and n % 20 == 0 and not seen and p.evaluate("__draft.T.openBusy === undefined") and p.locator(OPEN).count():
            p.locator(OPEN).first.click()                        # WebKit: the slip was painted again under the first press, so the page got no click
        if seen:
            p.remove_listener("request", keep)
            return seen[0]
        p.wait_for_timeout(100)
    pytest.fail("Open asked nothing: " + str(p.evaluate("""() => { const b = __draft.R.boards.cs2; return {said: [...document.querySelectorAll('.u-toast')].map(t => t.textContent),
      busy: !!b.busy, at: Date.now() - b.at, error: b.error, failed: b.refreshFailed, early: b.early, rows: b.recs.size, open: __draft.T.openBusy, legs: __draft.T.legs.length}; }""")))


def state(p):
    return p.evaluate("fetch('/api/upgrade/state').then(r => r.json())")


def saved(p, want=2):
    for _ in range(80):
        legs = (state(p).get("slip") or {}).get("legs") or []
        if len(legs) == want and [x["id"] for x in legs] == p.evaluate("__draft.T.legs.map(l => l.id)"):
            return legs
        p.wait_for_timeout(100)
    pytest.fail(f"slip not saved: {legs}")


def store(p, legs):
    """the slip as another visit left it on the account"""
    code = p.evaluate("""async legs => { const s = await (await fetch('/api/upgrade/state')).json();
      return (await fetch('/api/upgrade/state', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({rev: s.rev, slip: {legs, types: {}}})})).status; }""", legs)
    assert code == 200, code


def again(p, n=2):
    p.reload()
    p.wait_for_function("n => window.__draft && document.querySelectorAll('#hub-studio-body .u-leg').length === n", arg=n, timeout=30000)
    p.wait_for_selector(OPEN, timeout=20000)
    p.wait_for_function("() => { const b = __draft.R.boards.cs2; return b.at && !b.busy && !b.early; }", timeout=20000)
    p.wait_for_timeout(500)                                      # the slip is painted with it


def take(p, line):
    """the page offers the pick at its moved line; the member takes it"""
    p.locator("#hub-studio-body [data-u=check]").first.evaluate("e => e.click()")
    p.wait_for_function("""line => { if (__draft.T.legs.some(l => l.line === line)) return true;
      (document.querySelector('#hub-studio-body [data-u=swap]') || document.querySelector('#hub-studio-body [data-u=check]:not([disabled])'))?.click(); return false; }""",
                        arg=line, timeout=40000, polling=2500)


def add(p, name, side=None):
    p.evaluate("location.hash = '/board?sport=cs2'")
    p.wait_for_function("!document.getElementById('hub-board-section').hidden")
    p.locator("#hub-q").fill(name)
    row = p.locator("#hub-rows tr[data-record]", has_text=name).first
    row.wait_for(timeout=10000)
    n = p.evaluate("__draft.T.legs.length")
    if side:
        row.locator(".h-player").first.evaluate("e => e.click()")
        pick = p.locator(f'#hub-decision [data-hub="history-side"][data-id="{side}"]').first
        pick.wait_for(timeout=15000)
        pick.evaluate("e => e.click()")
        p.wait_for_function("s => document.querySelector(`#hub-decision [data-hub=history-side][data-id=${s}]`)?.getAttribute('aria-pressed') === 'true'", arg=side)
        p.wait_for_function("""() => { if (!__draft.T.legs.some(l => l.side === 'under')) document.querySelector('#hub-decision [data-hub=detail-add]:not([disabled])')?.click();
          return __draft.T.legs.some(l => l.side === 'under'); }""", timeout=15000, polling=500)
    else:
        row.locator(".h-add:not([disabled])").first.click(timeout=6000)
    p.wait_for_function("n => __draft.T.legs.length === n", arg=n + 1)
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_selector(OPEN, timeout=10000)


def drop(p, name):
    p.evaluate("n => { const l = __draft.T.legs.find(x => x.player === n); document.querySelector(`#hub-studio-body [data-u=leg-x][data-id=\"${CSS.escape(l.id)}\"]`).click(); }", name)
    p.wait_for_function("n => !__draft.T.legs.some(x => x.player === n)", arg=name)


def move(p, env, name, line):  # noqa: F811
    """the app moved the line: the same number of rows on the board, one of them new"""
    rows = p.evaluate("Object.keys(ScoutV3.boardRecs()).length")
    r = env.by(name, "prizepicks")
    r["line"] = r["graded_line"] = line
    env.relog(r)
    fresh()
    p.evaluate("async () => { __draft.R.boards.cs2.at = 0; await GraderBoard.load('cs2'); }")
    p.wait_for_function("line => [...__draft.R.boards.cs2.recs.values()].some(r => r.player.name === 'vargo' && r.offer.platform === 'prizepicks' && r.offer.line === line)", arg=line)
    assert p.evaluate("Object.keys(ScoutV3.boardRecs()).length") == rows


def test_a_members_own_picks_open_in_the_app_after_a_reload(hand):  # noqa: F811
    p = hand
    legs = saved(p)
    assert all(x["hand"]["id"] and x["hand"]["end"] for x in legs)
    assert len(str([legs[0]] * 8).encode()) < workspace_api.STATE_MAX * .8                      # a full slip still fits the account
    assert p.evaluate("__draft.R.me.member") not in str([x["hand"] for x in legs])
    again(p)
    body = submit(p)
    assert body["automated"] is False and len(body["legs"]) == 2 and "hand" not in str(body["legs"])
    p.wait_for_selector(DIALOG, timeout=10000)
    assert p.locator(DIALOG + " a").first.get_attribute("href").startswith("https://app.prizepicks.com/board?projections=")


@pytest.mark.parametrize("hand", ["underdog"], indirect=True)
def test_a_members_own_underdog_picks_open_after_a_reload(hand):  # noqa: F811
    p = hand
    saved(p)
    again(p)
    assert submit(p)["automated"] is False
    p.wait_for_selector(DIALOG, timeout=10000)


def test_an_own_pick_on_the_side_grader_does_not_take_opens_after_a_reload(hand, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    p = hand
    drop(p, "vargo")
    add(p, "vargo", "under")
    assert sorted(x["side"] for x in saved(p)) == ["over", "under"]
    again(p)
    assert submit(p)["automated"] is False
    p.wait_for_selector(DIALOG, timeout=10000)


@pytest.mark.parametrize("change", ["generated", "changed", "ended", "no_seal"])
def test_after_a_reload_a_pick_grader_chose_a_changed_pick_and_an_ended_price_take_the_strict_check(hand, change):  # noqa: F811
    p = hand
    legs = saved(p)
    if change == "generated":
        legs[1]["gen"] = {"source": "batch"}
    elif change == "changed":
        legs[1]["team"] = "Another team"
    elif change == "ended":
        legs[1]["hand"]["end"] = 946684800000                     # and a seal cannot be given a later end either
    else:
        del legs[1]["hand"]
    store(p, legs)
    again(p)
    body = submit(p)
    assert body["automated"] == [body["legs"][1]["id"]]


def test_after_a_reload_a_pick_at_a_line_the_app_no_longer_has_is_not_opened(hand, env):  # noqa: F811
    p = hand
    saved(p)
    r = env.by("vargo", "prizepicks")
    r["line"] = r["graded_line"] = 39.5
    env.relog(r)
    fresh()
    p.reload()
    p.wait_for_function("window.__draft && document.querySelectorAll('#hub-studio-body .u-leg').length === 2", timeout=30000)
    p.wait_for_timeout(2500)
    if p.locator(OPEN).count():
        p.locator(OPEN).first.click()
        p.wait_for_timeout(2500)
    assert not p.locator(DIALOG).count()


def test_after_a_reload_a_slip_of_generated_picks_is_still_checked_as_one(hand):  # noqa: F811
    p = hand
    legs = saved(p)
    for x in legs:
        x["gen"] = {"source": "batch"}
    store(p, legs)
    again(p)
    assert submit(p)["automated"] is True


def test_another_member_does_not_inherit_a_hand_pick(hand, env):  # noqa: F811
    import whop_auth
    p = hand
    legs = saved(p)
    p.context.add_cookies([{"name": whop_auth.COOKIE, "value": "good-second", "url": env.url}])
    store(p, legs)
    again(p)
    assert submit(p)["automated"] is True


def test_an_own_pick_taken_at_its_moved_line_is_still_the_members_own(hand, env):  # noqa: F811
    p = hand
    saved(p)
    move(p, env, "vargo", 39.5)
    take(p, 39.5)
    saved(p)
    assert submit(p)["automated"] is False
    again(p)
    assert submit(p)["automated"] is False


def test_a_true_seal_ends_with_its_price(hand):  # noqa: F811
    """the seal itself is right; only the server's time has passed the end it names"""
    p = hand
    legs = saved(p)
    legs[1]["hand"] = p.evaluate("""l => { const end = Math.round(Date.now()) + 60000; return {id: __draft.handSeal(l, end), end}; }""", legs[1])
    store(p, legs)
    again(p)
    assert submit(p)["automated"] is False                       # one minute left: still the member's own
    p.wait_for_selector(DIALOG, timeout=10000)
    p.evaluate("document.querySelector('#u-book-open').close()")
    p.evaluate("(d => { const real = Date.now; Date.now = () => real.call(Date) + d; const n = performance.now.bind(performance); performance.now = () => n() + d; })(90000)")
    p.wait_for_selector(OPEN, timeout=20000)
    assert submit(p)["automated"] == [legs[1]["id"]]


def test_a_pick_grader_chose_stays_graders_at_its_moved_line(hand, env):  # noqa: F811
    p = hand
    legs = saved(p)
    k = next(i for i, x in enumerate(legs) if x["player"] == "vargo")
    legs[k]["gen"] = {"source": "batch"}
    del legs[k]["hand"]
    store(p, legs)
    again(p)
    move(p, env, "vargo", 39.5)
    take(p, 39.5)
    now = next(x for x in saved(p) if x["player"] == "vargo")
    assert "hand" not in now
    assert submit(p)["automated"] == [now["id"]]


def test_open_reads_a_board_that_is_due_before_it_judges_a_saved_pick(hand):  # noqa: F811
    """the saved pick's row cannot be judged until its board is here: Open waits for it, and the pick is still the member's own"""
    p = hand
    saved(p)
    again(p)
    held, sent, go = [], [], []
    p.route(re.compile(r"/api/upgrade/board(\?|$)"), lambda r: r.continue_() if go else held.append(r))
    p.on("request", lambda r: sent.append(r.post_data_json["automated"]) if r.url.endswith("/api/upgrade/recheck") and "automated" in r.post_data_json else None)
    p.evaluate("s => { __draft.R.boards.cs2.at = Date.now() - 300000; document.querySelector(s).click(); }", OPEN)
    p.wait_for_timeout(1500)
    assert held and not sent and not p.locator(DIALOG).count()
    go.append(1)
    for r in held:
        r.continue_()
    p.wait_for_selector(DIALOG, timeout=20000)
    assert sent == [False]


# ---------------------------------------------------------------------------------------------------------------- "First lock" in This slip
def test_first_lock_counts_a_pick_on_the_side_grader_does_not_take(hand):  # noqa: F811
    p = hand                                                     # vargo starts in 3 h, orlo in 5 h
    p.wait_for_function(f"/in [23]h/.test(({LOCK})())")
    drop(p, "vargo")
    p.wait_for_function(f"/in [45]h/.test(({LOCK})())")
    add(p, "vargo", "under")
    p.wait_for_timeout(600)
    assert p.evaluate(LOCK).startswith(("in 2h", "in 3h")), p.evaluate(LOCK)


def test_first_lock_counts_a_pick_added_at_a_moved_line(hand, env):  # noqa: F811
    p = hand
    p.wait_for_function(f"/in [23]h/.test(({LOCK})())")
    drop(p, "vargo")
    p.wait_for_function(f"/in [45]h/.test(({LOCK})())")
    move(p, env, "vargo", 39.5)
    add(p, "vargo")
    p.wait_for_timeout(600)
    assert p.evaluate(LOCK).startswith(("in 2h", "in 3h")), p.evaluate(LOCK)
