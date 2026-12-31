"""nowait-1231 (board_nowait, SCOUT_BOARD_NOWAIT_1231): a withdrawal, a hold, a new price panel or an ended price neither stops the running
build nor makes the kept board unreadable, and nothing that left is ever in an answer."""
import contextlib
import hashlib
import json
import shutil
import subprocess
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import board_first as first
import board_handoff as handoff
import board_nowait as nowait
import grade_every as grades
import member_coverage
import membudget
import nfl_listing_prices as panel
import self_audit
import workspace_api as api
import workspace_listings as lists
import workspace_ready as ready
import workspace_sports as sports
from tests.test_grade_every_1223 import hist, row

brotli = pytest.importorskip("brotli")
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")
key = lambda r: (r["offer"]["platform"], str(r["offer"]["offer_id"]))


def dump(doc):
    return json.dumps(doc, separators=(",", ":")).encode()


class World:
    """One sport with real grading, the real assembly and the real kept answer. Only the feeds are made up."""

    def __init__(self, sport):
        self.sport, self.now, self.gen, self.omit, self.audit, self.held, self.pan = sport, time.time(), 1, set(), 5, {}, ("p", 1)
        self.rows, self.made, self.during, self.lock = [], [], None, threading.Lock()
        k = 0
        for i in range(12):
            for app in ("prizepicks", "underdog"):
                for stat in ("points", "rebounds"):
                    k += 1
                    r = row(k, sport=sport, app=app, stat=stat, line=10.5 + i % 7, player=f"k{i}", history=hist(12, 8, 11.5 + i % 5))
                    r["player"].update(name=f"Player{i} Made{i}", id=f"{sport}:m:{i}", team="AAA" if i % 2 else "BBB")
                    r["event"].update(id=f"{sport}:g{i % 4}", start_utc=iso(self.now + 90000), lock_utc=iso(self.now + 90000))
                    r["offer"].update(seen_at=iso(self.now - 20), expires_at=iso(self.now + 80000), revision=f"r{k}")
                    self.rows.append(r)
        self.primary(1)

    def index(self):
        return {key(r): {"rec": dump(r), "l": r["offer"]["line"], "o": [1, 1], "start": r["event"]["start_utc"], "started": False,
                         "name": r["player"]["name"]} for r in self.rows}

    def primary(self, gen, listing=True):
        self.gen = gen
        sports._SNAP[self.sport] = dict(body=dump({"sport": self.sport, "records": self.rows, "feeds": {}}), at=time.time(), gen=gen,
                                        index=self.index(), price_due=None, exchange_due=None, as_of=None)
        if listing:
            self.listing()

    def listing(self, read_at=None, again=()):
        now = time.time()
        read_at = now if read_at is None else read_at
        lists.LIVE[self.sport] = dict(
            gen=self.gen, at=now, stop=now + 225, limit=now + 3000, hold=now + 225, omit=set(self.omit), missing={}, cards={}, ladders={},
            body=dump({"sport": self.sport, "records": [r for r in self.rows if key(r) not in self.omit], "feeds": {}}),
            again={k: read_at for k in again}, proof_until=now + 2400,
            stats={a: {"read_at": int(read_at)} for a in ("prizepicks", "underdog")})

    def withdraw(self, k):
        self.omit = self.omit | {k}
        self.listing()

    def hold(self, k, sport=None):
        if sport is None:
            self.held = {**self.held, k: {"why": "test"}}
        self.audit += 1
        self_audit._STATE["gen"] = self.audit

    def make(self, srv, sport):
        with self.lock:
            self.made.append(sport)
        return api._league_board(srv, sport)

    def answer(self):
        return ready.answer(self.srv, self.sport, self.make)

    def restart(self):
        for mod in (ready, handoff, first, nowait, grades):
            mod.reset()
        ready._TRIED[self.sport] = time.time()               # the first pass of the new process is not what is tested


@pytest.fixture(params=["nba", "nfl"])
def w(monkeypatch, request):
    monkeypatch.setenv("SCOUT_BOARD_NOWAIT_1231", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setenv("SCOUT_BOARD_PANEL_PROOF_1231", "0")
    w = World.__new__(World)
    monkeypatch.setattr(sports, "_SNAP", {})
    monkeypatch.setattr(lists, "LIVE", {})
    w.__init__(request.param)
    monkeypatch.setattr(ready, "_sources", lambda s, t: (("sw", "member", ("1", w.pan), 0, True, w.audit), {"novig"}, ("prices",)))
    monkeypatch.setitem(self_audit._STATE, "gen", 5)
    monkeypatch.setattr(self_audit, "enabled", lambda: True)
    monkeypatch.setattr(self_audit, "gen", lambda: w.audit)
    monkeypatch.setattr(self_audit, "holds_of", lambda s: dict(w.held) if s == w.sport else {})
    monkeypatch.setattr(panel, "token", lambda t, s="nfl": w.pan)
    monkeypatch.setattr(panel, "panel", lambda t, s="nfl": (t + 60, (), w.pan))
    monkeypatch.setattr(ready, "_cards", lambda *a: None)
    monkeypatch.setattr(first, "_WORKER", [object()])        # the queued pack is made by hand below
    monkeypatch.setattr(first, "_extras", lambda *a: ({}, float("inf")))
    monkeypatch.setattr(first, "on", lambda: True)
    monkeypatch.setattr(api, "_with_comparison", lambda s, snap, body, *a: body)

    def held_body(s, body, snap):
        doc = json.loads(body)
        out = dump(dict(doc, records=[r for r in doc["records"] if key(r) not in w.held]))
        if w.during:
            now, w.during = w.during, None
            now()                                            # something happens while this board is being graded
        return out
    monkeypatch.setattr(api, "_held_body", held_body)
    monkeypatch.setattr(member_coverage, "bind", lambda *a, **k: None)
    monkeypatch.setattr(member_coverage, "preparing", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(sports, "snapshot", lambda srv, s: sports._SNAP[s])
    monkeypatch.setattr(lists, "view", lambda srv, s, snap: lists.LIVE.get(s))
    monkeypatch.setattr(membudget, "optional_room", lambda *a, **k: True)
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 8.0)
    w.packed = []
    w.srv = SimpleNamespace(compress_br=lambda b, m: ('"%s"' % hashlib.blake2b(b, digest_size=12).hexdigest(), w.packed.append(len(b)) or brotli.compress(b, quality=0)),
                            _board_stale=lambda k: 60, GZIP_MIN=1024)
    w.restart()
    yield w
    for mod in (ready, handoff, first, nowait, grades):
        mod.reset()


def shown(got):
    return {key(r): r for r in json.loads(got["body"])["records"]}


def picks(rows):
    return {k for k, r in rows.items() if r["scout"].get("side") or r["scout"].get("grade") or r["scout"].get("units")}


def of(w, k):
    return next(r["player"]["id"] for r in w.rows if key(r) == k)


def test_a_withdrawn_line_leaves_the_kept_board_at_once_and_nobody_waits(w):
    before = shown(w.answer())
    k = key(w.rows[4])
    assert k in picks(before) and len(w.made) == 1
    w.withdraw(k)
    got = w.answer()
    after = shown(got)
    assert len(w.made) == 1                                  # no reader waited for a build
    assert set(after) == set(before) - {k}
    mine = {x for x in after if after[x]["player"]["id"] == of(w, k)}
    assert mine and not picks({x: after[x] for x in mine})   # what may have been read from it is closed
    assert {x: after[x] for x in after if x not in mine} == {x: before[x] for x in after if x not in mine}
    assert json.loads(got["body"])["partial"] == 1 and brotli.decompress(got["br"]) == got["body"]
    assert w.answer() is got and len(w.packed) == 2          # one copy for everybody


@pytest.mark.parametrize("what", ["withdrawal", "hold", "panel"])
def test_a_running_build_finishes_and_is_corrected_before_it_is_served(w, what):
    k = key(w.rows[8])
    w.during = {"withdrawal": lambda: w.withdraw(k), "hold": lambda: w.hold(k), "panel": lambda: setattr(w, "pan", ("p", 2))}[what]
    got = shown(w.answer())
    assert len(w.made) == 1                                  # neither stopped nor made twice
    assert what == "panel" or k not in got
    assert len(got) == len(w.rows) - (what != "panel") and picks(got)


def test_a_new_primary_does_not_bring_a_withdrawn_line_back(w):
    w.answer()
    k = key(w.rows[4])
    w.withdraw(k)
    assert k not in shown(w.answer())
    lists.LIVE[w.sport] = None                               # the new board is there before the app's list was laid over it
    w.primary(2, listing=False)                              # and still carries the row it read earlier
    assert k not in shown(w.answer())
    ready._READY.clear()
    got = shown(w.answer())                                  # also a board made from it
    assert len(w.made) == 2 and k not in got and len(got) == len(w.rows) - 1
    w.omit = set()
    w.listing(read_at=time.time() + 2, again=[k])            # the app lists it again, read after it was taken down
    ready._READY.clear()
    assert k in picks(shown(w.answer()))


def test_a_new_primary_is_applied_to_the_board_in_hand(w):
    before = shown(w.answer())
    gone, moved, started, kept = (key(w.rows[i]) for i in (0, 4, 8, 12))
    w.rows = [r for r in w.rows if key(r) != gone]
    for r in w.rows:
        if key(r) == moved:
            r["offer"]["line"] += 1
    w.primary(2)
    sports._SNAP[w.sport]["index"][started]["started"] = True
    after = shown(w.answer())
    assert len(w.made) == 1 and set(before) - set(after) == {gone, moved, started} and kept in picks(after)


def test_a_hold_applies_at_once_and_another_sports_hold_changes_nothing(w):
    whole = w.answer()
    w.hold(None, sport="other")
    assert w.answer() is whole and len(w.packed) == 1
    k = key(w.rows[4])
    w.hold(k)
    after = shown(w.answer())
    assert k not in after and not picks({x: r for x, r in after.items() if r["player"]["id"] == of(w, k)}) and len(w.made) == 1


def test_an_ended_price_and_a_started_game_leave_on_their_own_clock(w, monkeypatch):
    ended, locked = w.rows[5], w.rows[9]
    ended["offer"]["expires_at"] = iso(w.now + 30)
    locked["event"].update(start_utc=iso(w.now + 40), lock_utc=iso(w.now + 40), id="soon")
    w.primary(1)
    before = shown(w.answer())
    assert key(ended) in before and key(locked) in before
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 31)
    monkeypatch.setattr(ready, "_start", lambda *a, **k: False)
    after = shown(w.answer())
    assert key(ended) not in after and key(locked) in after and len(w.made) == 1
    monkeypatch.setattr(time, "time", lambda: real() + 41)
    after = shown(w.answer())
    assert key(ended) not in after and key(locked) not in after and len(w.made) == 1
    assert len(after) == len(before) - 2


def test_a_price_that_ends_while_the_board_is_made_is_not_shown(w, monkeypatch):
    r, real = w.rows[5], time.time
    r["offer"]["expires_at"] = iso(w.now + 30)
    w.primary(1)
    w.during = lambda: monkeypatch.setattr(time, "time", lambda: real() + 31)
    got = shown(w.answer())
    assert key(r) not in picks(got)


def test_a_new_price_panel_closes_only_what_was_read_from_it(w, monkeypatch):
    own = grades._without_donor
    before = w.answer()
    b = ready._READY[w.sport]["nowait"]
    n = b.table.where[key(w.rows[4])][0]
    b.table.priced.add(n)                                    # this row's grade came from the panel's price
    w.pan = ("p", 2)
    after = shown(w.answer())
    mine = {x for x, r in after.items() if r["player"]["id"] == of(w, key(w.rows[4]))}
    assert grades._without_donor is own and set(after) == set(shown(before)) and len(w.made) == 1
    assert picks(shown(before)) - picks(after) == mine & picks(shown(before)) != set()


def test_a_changed_switch_and_an_old_board_are_still_refused_whole(w, monkeypatch):
    w.answer()
    real = time.time
    e = ready._READY[w.sport]
    monkeypatch.setattr(ready, "_sources", lambda s, t: (("other", "member", ("1", w.pan), 0, True, w.audit), {"novig"}, ("prices",)))
    assert ready._why_not(w.srv, w.sport, e, time.time()) == "switch or hold changed" and ready._deliver(w.srv, w.sport, e) is None
    monkeypatch.setattr(ready, "_sources", lambda s, t: (("sw", "member", ("1", w.pan), 0, True, w.audit), {"novig"}, ("prices",)))
    monkeypatch.setattr(time, "time", lambda: real() + ready.BOARD_S + 1)
    assert ready._deliver(w.srv, w.sport, e) is None


def test_most_of_the_board_gone_is_not_sent_as_a_board(w):
    w.answer()
    w.omit = {key(r) for r in w.rows[:40]}
    w.listing()
    e = ready._READY[w.sport]
    assert ready._deliver(w.srv, w.sport, e) is None
    got = shown(w.answer())                                  # the reader gets the next complete board
    assert len(w.made) == 2 and set(got) == {key(r) for r in w.rows[40:]}


def pack(w):
    while first._PENDING.get(w.sport):
        first._one(w.sport, *first._PENDING.pop(w.sport))
    got = first.get(w.srv, w.sport)
    return got and json.loads(got["raw"])


def test_the_first_page_and_its_counts_follow_the_cut_board(w):
    w.answer()
    whole = pack(w)
    k = max(picks(shown(ready._READY[w.sport])), key=lambda x: x in {key(r) for r in whole["records"]})
    assert any(key(r) == k for r in whole["records"])
    w.withdraw(k)
    assert first.get(w.srv, w.sport) is None                 # not for a moment, also before anybody read the board again
    assert api._first_board(w.srv, w.sport) and len(w.made) == 1        # from the board in hand, no build for it
    cut = pack(w)
    assert cut and k not in {key(r) for r in cut["records"]} and json.dumps(k[1]) not in json.dumps(cut)
    ready._READY.clear()
    first.reset()
    w.answer()                                               # the next complete board: the open lines counted are the same
    fresh = pack(w)
    assert cut["first"]["counts"] == fresh["first"]["counts"] and cut["first"]["more"] == fresh["first"]["more"]
    assert cut["first"]["counts"]["lines"] == whole["first"]["counts"]["lines"] - 1


def test_a_restart_carries_the_corrected_board_and_what_was_taken_down(w, tmp_path, monkeypatch):
    monkeypatch.setattr(handoff, "code", lambda: "same")
    monkeypatch.setattr(handoff, "state_of", lambda s: "same")
    w.answer()
    k, later = key(w.rows[4]), key(w.rows[12])
    w.withdraw(k)
    assert not dict(handoff._answers(w.srv, time.time()))    # known to be wrong and not corrected yet: not carried
    w.answer()
    assert [r["sport"] for r in handoff.save(w.srv, tmp_path)] == [w.sport]
    live, snap = lists.LIVE.pop(w.sport), sports._SNAP.pop(w.sport)
    w.restart()
    assert handoff.load(tmp_path) == [w.sport]
    sports._SNAP[w.sport], got = {}, handoff.first(w.sport, time.time(), w.srv)
    assert k not in shown(got) and later in shown(got)
    sports._SNAP[w.sport] = snap                             # this process has read its own board and list now
    lists.LIVE[w.sport] = live
    w.withdraw(later)
    got = handoff.first(w.sport, time.time(), w.srv)
    assert not {k, later} & set(shown(got)) and picks(shown(got))
    lists.LIVE.pop(w.sport)
    w.omit = set()
    w.primary(1, listing=False)                              # its own first board, from a source that still has the line
    lists.LIVE[w.sport] = None
    assert not {k, later} & set(shown(w.answer()))


def test_700_readers_share_one_cut_and_one_build(w):
    w.answer()
    gone = [key(w.rows[i]) for i in (4, 20)]
    seen, bad = Counter(), []

    def read(n):
        if n == 100:
            w.withdraw(gone[0])
        if n == 400:
            w.hold(gone[1])
        left = [k for k in gone if k in w.omit or k in w.held]
        got = w.answer()
        seen[got["etag"]] += 1
        if any(k[1].encode() in got["body"] and k in shown(got) for k in left):
            bad.append(n)
    with ThreadPoolExecutor(64) as pool:
        list(pool.map(read, range(700)))
    assert not bad and sum(seen.values()) == 700 and len(w.made) == 1 and len(w.packed) <= 4


def test_a_board_that_stays_cut_is_not_made_again_and_again(w, monkeypatch):
    k, starts = key(w.rows[4]), []
    w.withdraw(k)
    w.answer()
    lists.LIVE[w.sport] = None
    w.primary(2, listing=False)                              # every board from now on still carries the line that left
    ready._READY.clear()
    assert k not in shown(w.answer())
    made = len(w.made)
    monkeypatch.setattr(ready, "_start", lambda *a, **kw: starts.append(1))
    for _ in range(50):
        assert k not in shown(w.answer())
    assert len(w.made) == made and not starts and len(w.packed) <= 4


def test_switch_off_is_the_rule_of_before(w, monkeypatch):
    monkeypatch.setenv("SCOUT_BOARD_NOWAIT_1231", "0")
    k = key(w.rows[4])
    w.answer()
    assert not ready._READY[w.sport].get("nowait")
    w.withdraw(k)
    got = w.answer()
    assert k not in shown(got) and len(w.made) == 2 and "partial" not in json.loads(got["body"])


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_lines_that_come_back_after_a_cut_board_are_not_announced_as_new():
    src = (Path(__file__).resolve().parents[1] / "web" / "upgrade-hub.js").read_text(encoding="utf8")
    checks = src[src.index("  function checkAlerts() {"):src.index("  /* line alerts: ")]
    code = """
const assert=require('node:assert/strict');
const H={alerts:[{id:'a',name:'All',filters:{}}],notices:[],seen:new Map()}, R={boards:{nba:{at:1}}}, C={};
const visibleSports=()=>['nba'],firstOf=()=>false,key=r=>r.id,paintAlerts=()=>{},alertMatches=()=>true,alertCurrent=()=>true,num=Number.isFinite;
const line=n=>({sport:'nba',id:'nba|'+n,player:{name:'P'},market:{stat_label:'S'},offer:{revision:'r',line:n,platform_label:'App'}});
""" + checks + """
H.records=[line(1),line(2),line(3)];checkAlerts();assert.equal(H.notices.length,0);
R.boards.nba.partial=true;H.records=[line(1)];checkAlerts();
H.records=[line(1),line(2)];checkAlerts();assert.equal(H.notices.length,0);
R.boards.nba.partial=false;H.records=[line(1),line(2),line(3),line(4)];checkAlerts();
assert.deepEqual(H.notices.map(n=>n.id),['nba|4']);
H.records=[line(1)];checkAlerts();H.records=[line(1),line(2)];checkAlerts();assert.deepEqual(H.notices.map(n=>n.id),['nba|2']);
"""
    subprocess.run(["node", "-e", code], check=True)
