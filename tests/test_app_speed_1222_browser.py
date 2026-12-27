"""speed-1222 (member app lag, SCOUT_FAST_PAGES): the board members get today (v3 look, the design before the redesign, card
layout 3) drawn with less work is still the same board, and the work really is less.

- the same board: one page load per switch value on the same lines and the same clock; after every step the rows (the v3 copy of
  "checked N min ago" included), counts, tabs, chips, filters and notes are equal, markup for markup;
- a refresh answered 304 a minute or two later keeps every card's own nodes and only moves the age of its last read (it rebuilt
  all of them: the row's "UD · 3m" was part of what made a row "the same row");
- one open paints the board a handful of times (it painted 11 times), a timed refresh once or twice (it painted 4 times);
- the slip box is not written again when its content is the same.
No grading, order or content change: these are paint counts and node identity only."""
import json
import re

import pytest

import grade_every
import league_ready
import live_lines
import server
import whop_auth
import workspace_api
from tests.test_speed_pages_1217_browser import STEPS, big, click, run  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401

PHONE, DESKTOP = {"width": 402, "height": 874}, {"width": 1440, "height": 900}
# every board paint ends by saving the toolbar state (keepBoard): counting that write counts the paints, nothing in the app is changed
COUNT = """(()=>{window.__paints=0;window.__slipWrites=0;const set=Storage.prototype.setItem;
 Storage.prototype.setItem=function(k){if(String(k).indexOf('scout-board-state:')===0)window.__paints++;return set.apply(this,arguments);};
 document.addEventListener('DOMContentLoaded',()=>{const wait=setInterval(()=>{const b=document.getElementById('hub-slip-content');if(!b)return;clearInterval(wait);
  new MutationObserver(l=>{window.__slipWrites+=l.length;}).observe(b,{childList:true});},20);});})();"""


@pytest.fixture
def members(big, monkeypatch):  # noqa: F811
    """`big` on the members' own stack: UI_NEXT off (the default since 2026-11-13), v3 on, card layout 3 (the default since 12-04)."""
    monkeypatch.setenv("UI_NEXT", "0")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    return big


@pytest.mark.parametrize("size", [PHONE, DESKTOP], ids=["phone", "desktop"])
def test_the_members_board_is_the_same_board(browser, members, size, monkeypatch):  # noqa: F811
    old, new = run(browser, members, size, "0", monkeypatch), run(browser, members, size, "1", monkeypatch)
    for (name, a), (_, b) in zip(old, new):
        if name == "load":
            continue        # the shared L5 / L20 pass fills per request: the first page of the two can see it part-filled (as on 12-17)
        for part in a:
            assert a[part] == b[part], (name, part)
    steps = dict(new)
    assert steps["304"]["rows"] != steps["2 minutes later, 304"]["rows"], "an unchanged price still grows older"
    old_age, new_age = ("· now</strong>", "· 2m</strong>") if size is PHONE else ("checked just now", "checked 2 min ago")      # the phone card's foot, the table's line cell
    assert new_age in steps["2 minutes later, 304"]["rows"] and old_age not in steps["2 minutes later, 304"]["rows"]
    assert steps["changed lines"]["count"] != steps["304"]["count"]


def _open(browser, env, size, flag, monkeypatch, tag):  # noqa: F811
    monkeypatch.setenv("SCOUT_FAST_PAGES", flag)
    env.reset()
    c = browser.new_context(viewport=size)
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-as{tag}{flag}", "url": env.url}])
    c.route("https://**/*", lambda r: r.abort())
    c.add_init_script(COUNT)
    p, reads = c.new_page(), []
    p.errs = []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    real = server.Handler.send_response

    def status(h, code, *a):                                  # what the server sent (WebKit's own report calls a 304 a 200)
        if h.path == "/api/upgrade/board":
            reads.append(code)
        return real(h, code, *a)
    monkeypatch.setattr(server.Handler, "send_response", status)
    changes = live_lines.delta

    def small(key, *a):                                       # the same look, asked as "what changed since" (live lines): nothing = the 304
        raw, coding = changes(key, *a)
        if b'"full"' not in raw[:24]:                       # that one is followed by the whole read
            reads.append(304 if b'"same"' in raw[:24] else 200)
        return raw, coding
    monkeypatch.setattr(live_lines, "delta", small)
    env.at = env.now + 5
    p.clock.set_fixed_time(env.at)
    p.goto(env.url + "/#scout/board?sport=cs2")
    p.wait_for_selector("#hub-rows tr[data-record][data-sc]", state="attached", timeout=30000)
    p.wait_for_timeout(2500)
    return c, p, reads


def _refresh(p, reads, timed=False):
    before = len(reads)
    # timed: the app's own due-check (the 30 s timer and coming back to the page run the same read); else the Refresh button
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))" if timed else click("#u-hub .h-refresh"))
    for _ in range(80):
        p.wait_for_timeout(100)
        if len(reads) > before:
            break
    assert len(reads) > before
    p.wait_for_timeout(1500)
    return reads[-1]


ROWS = """()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>[tr.__kept||'', (tr.querySelector('td.h-c-line>small')||{}).textContent||'',
 (tr.querySelector('td.h-c-line>.sc-seen')||{}).textContent||''])"""


@pytest.mark.parametrize("card", ["0", "1"])                  # the phone card of before and the one of 2026-12-23 (SCOUT_CARDS_1223)
def test_an_unchanged_refresh_keeps_every_card_and_only_ages_it(browser, members, monkeypatch, card):  # noqa: F811
    keeps(browser, members, monkeypatch, card)


CARD_ROWS = """()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>{const t=(tr.querySelector('.pc-books>strong')||{}).textContent||'';
 return [tr.__kept||'',t,t]})"""


def keeps(browser, members, monkeypatch, card="0"):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARDS_1223", card)
    league_ready.reset()
    grade_every.reset()
    ROWS = CARD_ROWS if card == "1" else globals()["ROWS"]
    c, p, reads = _open(browser, members, PHONE, "1", monkeypatch, "keep")
    try:
        assert p.evaluate("window.scoutFast===true")
        n = p.evaluate("()=>{const r=[...document.querySelectorAll('#hub-rows>tr[data-record]')];r.forEach((tr,i)=>{tr.__kept='k'+i;});return r.length}")
        assert n >= 30
        first = p.evaluate(ROWS)
        members.at = members.now + 125                        # two minutes later, nothing changed on the server
        p.clock.set_fixed_time(members.at)
        assert _refresh(p, reads) == 304
        later = p.evaluate(ROWS)
        assert [r[0] for r in later] == [f"k{i}" for i in range(n)], "every card kept its own nodes, in order"
        assert all(a[1] != b[1] and a[2] != b[2] for a, b in zip(first, later)), [(a, b) for a, b in zip(first, later) if a[1] == b[1] or a[2] == b[2]][:3]
        mins = lambda t: 0 if "just now" in t or t.endswith("now") else int(re.search(r"(\d+)(?: min ago|m$)", t).group(1))
        assert card == "0" or p.evaluate("document.querySelectorAll('#hub-rows>tr.pg-card').length") == n
        off = [(a, b) for a, b in zip(first, later) if mins(b[2]) - mins(a[2]) not in (2, 3) or f" · {mins(b[2])}m" not in b[1]]
        assert not off, off[:4]                               # 125 s on: every age grew by two minutes (three over a rounding edge), in both copies
        ids = p.evaluate("()=>[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr=>tr.dataset.record.split('|')[2])")
        moved = set(ids[3:6])                                 # three cards on screen get a new revision: they are new nodes, the others stay
        snap = workspace_api.snapshot(server)
        doc = json.loads(snap["body"])
        for x in doc["records"]:
            if x["offer"]["offer_id"] in moved:
                x["offer"]["revision"] += "-moved"
        monkeypatch.setattr(workspace_api, "snapshot", lambda srv: snap)
        snap = {**snap, "body": json.dumps(doc).encode(), "gen": snap["gen"] + 1}
        league_ready.reset()                                  # the kept answer of a moment ago (boards-1223) ends
        grade_every.reset()
        assert _refresh(p, reads) == 200
        assert [r[0] for r in p.evaluate(ROWS)] == ["" if ids[i] in moved else f"k{i}" for i in range(n)]
        assert not p.errs, p.errs
    finally:
        c.close()


def test_one_open_and_one_refresh_paint_the_board_a_few_times(browser, members, monkeypatch):  # noqa: F811
    counts = {}
    for flag in ("0", "1"):
        c, p, reads = _open(browser, members, PHONE, flag, monkeypatch, "cnt")
        try:
            opened, slip_open = p.evaluate("window.__paints"), p.evaluate("window.__slipWrites")
            members.at = members.now + 65
            p.clock.set_fixed_time(members.at)
            p.evaluate("window.__paints=0")
            assert _refresh(p, reads, timed=True) == 304
            counts[flag] = (opened, p.evaluate("window.__paints"), slip_open)
            assert not p.errs, p.errs
        finally:
            c.close()
    (old_open, old_refresh, old_slip), (new_open, new_refresh, new_slip) = counts["0"], counts["1"]
    assert new_open <= 8 and new_open < old_open, counts            # 11 on main with this same test (Dec 23, evening); 7 or 8 here, by when each read lands
    assert new_refresh <= 2 and new_refresh < old_refresh, counts   # was: before the read, after it, market edge, hits
    assert new_slip <= 1 <= old_slip, counts                        # the same empty slip is written once


def test_rechecks_history_independently_of_an_unchanged_board(browser, members, monkeypatch):  # noqa: F811
    """The board and recent results have separate validators. A late history still fills the same card."""
    monkeypatch.setenv("SCOUT_CARDS_1223", "1")
    sent, statuses = {}, []
    original = server.Handler.send_response

    def status(h, code, *args):
        if h.path == "/api/upgrade/hits":
            statuses.append(code)
        return original(h, code, *args)

    def answer(srv, snap):
        return ("test-app-hits",), sent["body"]

    def history(n):
        rows = {}
        for r in json.loads(workspace_api.snapshot(server)["body"])["records"]:
            o = r["offer"]
            rows[o["platform"] + "|" + o["offer_id"]] = {
                "line": o["line"], "revision": o["revision"], "stat": r["market"]["stat"],
                "event": r["event"]["id"], "player": r["player"]["key"], "period": r["market"]["period"],
                "l10": {"over": n, "under": 10 - n, "push": 0, "n": 10},
            }
        sent["body"] = json.dumps({"rows": rows, "complete": True}).encode()

    monkeypatch.setattr(server.Handler, "send_response", status)
    monkeypatch.setattr(workspace_api, "_hits_answer", answer)
    history(2)
    c, p, reads = _open(browser, members, PHONE, "1", monkeypatch, "history")
    try:
        cells = p.locator("#hub-rows > tr[data-record] .pc-w-l10 .h-hit")
        before = cells.all_text_contents()
        assert len(before) > 10 and statuses == [200]
        for n, code in [(2, 304), (4, 200), (4, 304)]:
            if code == 200:
                history(n)
            members.at += 65
            p.clock.set_fixed_time(members.at)
            assert _refresh(p, reads, timed=True) == 304
            assert statuses[-1] == code
            after = cells.all_text_contents()
            assert len(after) == len(before)
            assert (after == before) == (code == 304)
            before = after
        assert statuses == [200, 304, 200, 304]
        assert not p.errs, p.errs
    finally:
        c.close()
