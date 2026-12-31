"""nowait-1231 (board_nowait, SCOUT_BOARD_NOWAIT_1231): a withdrawal, a hold, a new price panel or an ended price neither stops the running
build nor makes the kept board unreadable, and nothing that left is ever in an answer."""
import contextlib
import copy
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


# ---- after the two reviews of Dec 31: each of these showed a line that had left (or refused readers) on c046f9bc6

def _moves(w, k, terms):
    """What the real merge publishes for a moved line: the row under its own id, and which board row it stands for."""
    r = copy.deepcopy(next(x for x in w.rows if key(x) == k))
    r["offer"].update(line=terms, offer_id="i-" + k[1], seen_at=iso(time.time()))
    v = lists.LIVE[w.sport]
    v["cards"], v["moved"] = {key(r): (dump(r), b"[]", "native")}, {k: "i-" + k[1]}


@pytest.mark.parametrize("shown_now", [None, "again another number"])
def test_a_line_that_moves_twice_leaves_also_when_the_list_was_laid_over_an_older_board(w, monkeypatch, shown_now):
    monkeypatch.setattr(ready, "_start", lambda *a, **kw: False)
    first_board = shown(w.answer())
    r = next(r for r in w.rows if key(r) in picks(first_board) and r["offer"]["line"] <= 11.5)
    k, t = key(r), time.time()
    w.omit = {k}
    w.listing(read_at=t - 60)
    _moves(w, k, r["offer"]["line"] - 1)
    w.answer()
    w.omit = set()
    r["offer"]["line"] -= 1                                  # the board takes the second number over
    r["offer"]["seen_at"] = iso(t - 20)
    w.primary(2)
    ready._READY.clear()
    assert k in picks(shown(w.answer()))
    e = ready._READY[w.sport]
    w.primary(3, listing=False)                              # the next one still has it
    w.gen, w.omit = 2, {k}
    w.listing(read_at=t)                                     # the app moved it again: laid over board 2, published after board 3
    if shown_now:
        _moves(w, k, r["offer"]["line"] + 3)
    w.gen = 3
    assert k not in shown(ready._deliver(w.srv, w.sport, e))
    for _ in range(2):                                       # later merges of the same list, also over the newest board
        w.listing(read_at=t)
        assert k not in shown(ready._deliver(w.srv, w.sport, e))
    ready._READY.clear()                                     # and a board made from primary 3 before its own list was there
    lists.LIVE[w.sport] = None
    assert k not in shown(w.answer())


def test_a_board_that_took_the_moved_number_over_keeps_the_line(w, monkeypatch):
    before = shown(w.answer())
    r = next(r for r in w.rows if key(r) in picks(before) and r["offer"]["line"] <= 11.5)
    k = key(r)
    w.omit = {k}
    w.listing()
    _moves(w, k, r["offer"]["line"] - 1)
    assert k not in shown(w.answer())
    r["offer"]["line"] -= 1                                  # read by the service before the app's list was, but on the terms the list shows
    w.primary(2, listing=False)
    lists.LIVE[w.sport] = None
    ready._READY.clear()
    got = shown(w.answer())
    assert got[k]["offer"]["line"] == r["offer"]["line"] and k in picks(got)


def _apps_own(w, what=None, side=None):
    """One row only the app's list has, in place of board row 4 (its number moved): the board as made, then as the next list says."""
    base = w.rows[4]
    app = base["offer"]["platform"]
    base["offer"]["offer_id"] = sports.row_id_of(app, {"prizepicks": "pp:", "underdog": "ud:"}[app] + "nat1")
    x = copy.deepcopy(base)
    x["offer"].update(offer_id="i-abc123", line=base["offer"]["line"] - 1)
    return base, x


def _publish(w, x, omit):
    w.omit = {omit}
    w.listing()
    v = lists.LIVE[w.sport]
    v["cards"] = {key(x): (dump(x), b"[]", "nat1")} if x else {}
    v["moved"] = {omit: "i-abc123"} if x else {}
    v["body"] = dump({"sport": w.sport, "records": [x] * bool(x) + [r for r in w.rows if key(r) != omit], "feeds": {}})


@pytest.mark.parametrize("what", ["vanish", "moved", "side", "start", "ruled out", "no list", "taken over, then down", "taken over, held", "taken over",
                                  "moved, known from the primary alone"])
def test_a_row_only_the_apps_list_has_follows_that_list(w, monkeypatch, what):
    base, x = _apps_own(w)
    w.primary(1)
    kb, kx = key(base), key(x)
    _publish(w, x, kb)
    before = shown(w.answer())
    assert kx in picks(before) and kb not in before
    monkeypatch.setattr(ready, "_start", lambda *a, **kw: False)
    e, y = ready._READY[w.sport], copy.deepcopy(x)
    time.sleep(.01)
    if what == "vanish":
        _publish(w, None, kb)
    elif what == "moved":
        y["offer"]["line"] -= 1
        _publish(w, y, kb)
    elif what == "side":
        y["offer"][before[kx]["scout"]["side"]]["offered"] = False
        _publish(w, y, kb)
    elif what == "start":
        y["event"].update(start_utc=iso(w.now + 5), lock_utc=iso(w.now + 5))
        _publish(w, y, kb)
    elif what == "ruled out":                                # a player without any row in the primary board
        y["scout"]["hold"] = {"short": sports.HOLD_SHORT["av_out"], "reason": "Ruled out"}
        _publish(w, y, kb)
    elif what == "no list":
        lists.LIVE[w.sport] = None
    else:                                                    # the next primary board has the number under its own id
        base["offer"]["line"] = x["offer"]["line"]
        if what == "moved, known from the primary alone":
            base["offer"].update(line=x["offer"]["line"] - 1, seen_at=iso(time.time() + 1))
        w.primary(2, listing=False)
        if what == "taken over, held":
            sports._SNAP[w.sport]["index"][kb]["gen_hold"] = "av_out"
        if what != "moved, known from the primary alone":
            _publish(w, None, kb)
        if what in ("taken over", "taken over, held"):
            lists.LIVE[w.sport]["omit"] = set()
    after = shown(ready._deliver(w.srv, w.sport, e))
    assert (kx in after) == (what == "taken over")
    if what != "taken over":
        assert not picks({k: r for k, r in after.items() if r["player"]["id"] == base["player"]["id"]})


def _group(line, mask, out=None):
    return dump(["nba", 1, 2, [], {"start_utc": "2027-01-01T00:00:00Z", "lock_utc": "2027-01-01T00:00:00Z"}, {}, None, out, None, None,
                 [["i-v-1", "n", "demon", line, mask], ["i-v-2", "n2", "demon", line + 5, 1]]])


@pytest.mark.parametrize("change", ["none", "number", "sides", "ruled out", "gone"])
def test_a_row_that_leads_a_group_of_other_numbers_follows_its_group(w, monkeypatch, change):
    x = copy.deepcopy(w.rows[4])
    x["offer"].update(platform="prizepicks", offer_id="i-v-1")
    x["event"].update(start_utc="2027-01-01T00:00:00Z", lock_utc="2027-01-01T00:00:00Z")
    k = key(x)

    def publish(group):
        w.listing()
        v = lists.LIVE[w.sport]
        v["ladder_cards"], v["ladders"] = ({k: group}, {"i-v-1": group}) if group else ({}, {})
        v["body"] = dump({"sport": w.sport, "records": [x, *w.rows], "feeds": {}})
    publish(_group(x["offer"]["line"], 3))
    monkeypatch.setattr(time, "time", lambda now=time.time(): now)
    b = nowait.Major(w.sport, w.now, frozenset(), 5, ("p", 1), sports._SNAP[w.sport], lists.LIVE[w.sport], None)
    carried = nowait.Carried(w.sport, w.now, lists.LIVE[w.sport]["body"])
    monkeypatch.setattr(time, "time", lambda now=w.now + 9: now)
    line = x["offer"]["line"]
    publish({"none": _group(line, 3), "number": _group(line + 1, 3), "sides": _group(line, 1), "ruled out": _group(line, 3, ["av_out", "Out"]),
             "gone": None}[change])
    assert b.look(w.now, ready._sources(w.sport, 0)[0]) and carried.look(w.now)
    assert (k in b.gone) == (k in carried.gone) == (change != "none")


def _carry(w, tmp_path, monkeypatch):
    monkeypatch.setattr(handoff, "code", lambda: "same")
    monkeypatch.setattr(handoff, "state_of", lambda s: "same")
    assert [x["sport"] for x in handoff.save(w.srv, tmp_path)] == [w.sport]
    live, snap = lists.LIVE.pop(w.sport), sports._SNAP.pop(w.sport)
    w.restart()
    assert handoff.load(tmp_path) == [w.sport]
    sports._SNAP[w.sport] = {}
    return live, snap


@pytest.mark.parametrize("field,value", [("gen_hold", "av_out"), ("wh", 1), ("av", "av_out"), ("o", [0, 1]), ("lock_utc", "2026-01-01T00:00:00Z")])
def test_a_carried_board_follows_the_new_process_own_board(w, tmp_path, monkeypatch, field, value):
    held, k = key(w.rows[20]), key(w.rows[4])
    sports._SNAP[w.sport]["index"][held]["gen_hold"] = "ratio_high"      # printed under this hold already: nothing new about it
    before = shown(w.answer())
    assert k in picks(before)
    live, snap = _carry(w, tmp_path, monkeypatch)
    index = dict(snap["index"])
    index[k] = dict(index[k], **{field: value})
    sports._SNAP[w.sport] = dict(snap, index=index)
    after = shown(handoff.first(w.sport, time.time(), w.srv))
    assert set(before) - set(after) == {k}
    assert not picks({x: r for x, r in after.items() if r["player"]["id"] == of(w, k)}) and held in picks(after)


def test_a_carried_row_of_the_apps_own_list_follows_the_new_list(w, tmp_path, monkeypatch):
    base, x = _apps_own(w)
    w.primary(1)
    _publish(w, x, key(base))
    before = shown(w.answer())
    live, snap = _carry(w, tmp_path, monkeypatch)
    y = copy.deepcopy(x)
    y["offer"][before[key(x)]["scout"]["side"]]["offered"] = False
    sports._SNAP[w.sport] = snap
    _publish(w, y, key(base))
    assert key(x) in picks(before) and key(x) not in shown(handoff.first(w.sport, time.time(), w.srv))


def test_a_corrected_board_is_carried_after_one_price_ended(w, tmp_path, monkeypatch):
    r, real = w.rows[5], time.time
    r["offer"]["expires_at"] = iso(w.now + 15)
    w.primary(1)
    w.answer()
    monkeypatch.setattr(time, "time", lambda: real() + 20)
    monkeypatch.setattr(ready, "_start", lambda *a, **k: False)
    assert key(r) not in shown(w.answer())
    _carry(w, tmp_path, monkeypatch)
    got = shown(handoff.first(w.sport, time.time(), w.srv))
    assert key(r) not in got and picks(got)


@pytest.mark.parametrize("cut", [False, True])
def test_the_all_sports_first_page_never_keeps_the_copy_of_an_earlier_board(w, monkeypatch, cut):
    def page():
        return {key(r): r for r in json.loads(first.get_all(w.srv, (w.sport,))[0]["raw"])["packs"][w.sport]["records"]}
    monkeypatch.setattr(ready, "CUT_FIRST_S", 0, raising=False)
    w.answer()
    pack(w)
    one, two = [k for n, k in enumerate(page()) if n in (0, 5)]
    if cut:                                                  # change 1 of board A, then change 1 of board B
        first._ALL.clear()
        w.rows = [r for r in w.rows if key(r) != one]
        w.primary(2)
        w.answer()
        pack(w)
        assert two in page()
        ready._READY.clear()
        w.answer()
        pack(w)
    w.rows = [r for r in w.rows if key(r) != two]
    w.primary(3)
    if cut:
        w.answer()
    else:                                                    # two whole boards
        ready._ENDED.clear()
        assert ready.refresh(w.srv, w.sport, w.make)
    pack(w)
    assert two not in page()


def _crowd(read, before=lambda: None):
    """700 readers at one moment beside a thread that never stops: [(what each got, seconds)]."""
    gate, stop, got = threading.Event(), [], []

    def one():
        gate.wait()
        t = time.perf_counter()
        x = read()
        got.append((x, time.perf_counter() - t))

    def busy():
        while not stop:
            sum(range(2000))
    old = threading.stack_size(256 * 1024)
    try:
        readers = [threading.Thread(target=one) for _ in range(700)]
        for t in readers:
            t.start()
    finally:
        threading.stack_size(old)
    before()
    other = threading.Thread(target=busy, daemon=True)
    other.start()
    gate.set()
    for t in readers:
        t.join()
    stop.append(1)
    other.join()
    return got


def test_700_readers_beside_a_busy_thread_all_get_the_corrected_board(w, monkeypatch):
    """One reader makes the copy, the others wait for its end. As a queue on a lock most of them ran out of time here."""
    w.answer()
    e, own, copies, k = ready._READY[w.sport], nowait._copy, [], key(w.rows[4])

    def slow(*a):
        copies.append(1)
        time.sleep(.4)                                       # everybody is there before it is ready
        return own(*a)
    monkeypatch.setattr(nowait, "_copy", slow)
    got = [x for x, _ in _crowd(lambda: ready._deliver(w.srv, w.sport, e), lambda: w.withdraw(k))]
    assert len(got) == 700 and None not in got and len({id(x) for x in got}) == 1 and len(copies) == 1
    assert k not in shown(got[0])


def test_700_readers_of_a_carried_board_wait_once(w, tmp_path, monkeypatch):
    w.answer()
    live, snap = _carry(w, tmp_path, monkeypatch)
    own, reads, k = nowait.Carried, [], key(w.rows[4])

    def slow(*a):
        reads.append(1)
        time.sleep(.4)
        return own(*a)
    monkeypatch.setattr(nowait, "Carried", slow)
    sports._SNAP[w.sport] = snap
    got = _crowd(lambda: handoff.first(w.sport, time.time(), w.srv), lambda: w.withdraw(k))
    assert len(got) == 700 and len({id(x) for x, _ in got}) == 1 and len(reads) == 1 and k not in shown(got[0][0])
    assert max(s for _, s in got) < 5                        # 700 hand-overs of a lock took 20 to 37 s on a real board


def test_a_price_that_was_over_before_the_build_began_does_not_come_back(w, monkeypatch):
    r, real = w.rows[5], time.time
    r["offer"]["expires_at"] = iso(w.now + 30)
    w.primary(1)
    assert key(r) in picks(shown(w.answer()))
    monkeypatch.setattr(time, "time", lambda: real() + 33)
    ready._READY.clear()                                     # the next build, from a primary board read before the end
    ready._TRIED[w.sport] = time.time()
    got = shown(w.answer())
    assert len(w.made) == 2 and key(r) not in got and picks(got)


def test_a_list_published_just_after_the_reader_took_the_time_counts(w):
    w.answer()
    e, k, early = ready._READY[w.sport], key(w.rows[4]), time.time()
    time.sleep(.02)
    w.withdraw(k)
    ready._why_not(w.srv, w.sport, e, early)
    assert k not in shown(ready._deliver(w.srv, w.sport, e))


@pytest.mark.parametrize("why", ["not kept", "rows cannot be read"])
def test_an_answer_that_is_not_corrected_line_by_line_brings_nothing_back(w, monkeypatch, why):
    monkeypatch.setattr(handoff, "FIRST_WAIT_S", 2.0)
    k = max(picks(shown(w.answer())))
    w.withdraw(k)
    assert k not in shown(w.answer())
    lists.LIVE[w.sport] = None
    w.primary(2, listing=False)                              # still carries it
    ready._READY.clear()
    if why == "not kept":
        monkeypatch.setattr(ready, "keep", lambda *a, **kw: None)
    else:
        nowait.failed(w.sport)
    with pytest.raises(handoff.NotYet):
        w.answer()
    w.omit = set()
    w.listing(read_at=time.time() + 2, again=[k])            # listed again
    assert k in picks(shown(w.answer()))


def test_a_board_that_cannot_be_corrected_goes_back_to_the_old_rules_at_once(w, monkeypatch):
    def boom(*a):
        raise ValueError("row")
    w.answer()
    k = key(w.rows[4])
    monkeypatch.setattr(grades, "_without_donor", boom)
    w.withdraw(k)
    got = shown(w.answer())
    assert k not in got and picks(got) and not ready._READY[w.sport].get("nowait") and not nowait.on(w.sport)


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
