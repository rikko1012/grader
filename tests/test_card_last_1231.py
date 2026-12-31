"""last-1231: a card opened while its board is graded again gets the last finished card of the same offer at once. slow-1231: slow reads
keep their stage times across a restart."""
import ast
import json
import threading
import time
from pathlib import Path

import pytest

import card_ready as cr
import grade_every as grades
import nfl_listing_prices
import self_audit
import workspace_api as api
import workspace_listings as listings
import workspace_sports as ws
from tests.test_current_player_grades_1229 import _expired
from tests.test_member_inventory_1213 import Response

ROOT = Path(__file__).resolve().parents[1]


class Slate:
    """One league whose board is graded, a card of it read once, then a renewal that stops inside the league's grade."""

    def __init__(self, monkeypatch, sport, book):
        self.p = p = _expired(monkeypatch, sport, book)
        self.mp, self.key = monkeypatch, (sport, *p.key)
        self.hold, self.started, self.built = threading.Event(), threading.Event(), []
        self.hold.set()
        make = grades._make

        def blocked(*a, **k):
            self.built.append(threading.current_thread().name)
            self.started.set()
            assert self.hold.wait(20)
            return make(*a, **k)

        monkeypatch.setattr(grades, "_make", blocked)
        monkeypatch.setattr(grades, "_LOCKS", {})
        monkeypatch.setattr(api, "_STD_READY", {})
        # The single-player pass cannot answer here (a combo, a namesake, a review): the card needs the whole league's grade.
        monkeypatch.setattr(grades, "current_player_card", lambda *a: None)
        monkeypatch.setattr(ws, "snapshot", lambda *a: ws._SNAP[sport])
        monkeypatch.setattr(listings, "view", lambda *a: listings.LIVE[sport])
        monkeypatch.setattr(cr, "_whole_line", lambda *a: True)      # the fake server keeps no player files
        cr.reset()
        grades._OUT.clear()
        assert self.read()[0] == 200 and self.built and grades.mark(sport) is not None
        self.first = self.read()[1]
        self.built.clear()

    def read(self):
        q = {"sport": self.p.lg, "book": self.p.book, "id": self.p.key[1]}
        return api.get_line(Response(), self.p.srv, q, None, None, None)

    def renew(self):
        """The league's grades are over; the next grading does not come back until hold is set."""
        self.hold.clear()
        self.started.clear()
        grades._OUT[self.p.lg, None]["funding"] = {"donor_until": self.p.now - 1}
        assert grades.regrading(self.p.lg)

    def ask(self):
        out = []
        t = threading.Thread(target=lambda: out.append(self.read()), daemon=True)
        t.start()
        t.out = out
        return t

    def waits(self):
        """This reader is still there while the renewal is blocked, and has its answer after it."""
        t = self.ask()
        assert self.started.wait(5)
        t.join(cr.LAST_WAIT_S + .6)
        waiting = t.is_alive()
        self.hold.set()
        t.join(10)
        assert not t.is_alive()
        return waiting

    def settle(self):
        self.hold.set()
        for _ in range(400):
            if not cr._FLIGHTS:
                return
            time.sleep(.01)
        raise AssertionError("a renewing read never ended")


@pytest.fixture(params=[("nba", "prizepicks"), ("nba", "underdog"), ("nfl", "prizepicks"), ("nfl", "underdog")], ids="-".join)
def every(monkeypatch, request):
    s = Slate(monkeypatch, *request.param)
    yield s
    s.settle()
    cr.reset()


@pytest.fixture
def slate(monkeypatch):
    s = Slate(monkeypatch, "nba", "underdog")
    yield s
    s.settle()
    cr.reset()


def test_a_blocked_renewal_makes_the_reader_wait_today_and_not_any_more(every):
    s = every
    s.mp.setenv("SCOUT_CARD_LAST_1231", "0")
    s.renew()
    assert s.waits(), "without the change the reader waits for the whole grade"
    s.mp.setenv("SCOUT_CARD_LAST_1231", "1")
    assert s.read()[0] == 200
    s.renew()
    s.built.clear()
    t = time.perf_counter()
    status, body = s.read()
    took = time.perf_counter() - t
    assert not s.hold.is_set() and s.started.is_set()           # answered while the grade is still held up
    assert status == 200 and body == s.first and took < 2
    assert cr.STATS["last_served"] == 1 and len(s.built) == 1


def test_the_next_read_after_the_renewal_is_the_fresh_card(slate):
    s = slate
    s.renew()
    assert s.read() == (200, s.first)
    real = grades.card_body
    s.mp.setattr(grades, "card_body", lambda *a: real(*a).replace(b'"record":', b'"fresh":1,"record":', 1))
    s.settle()
    assert not grades.regrading(s.p.lg) and b'"fresh":1' in s.read()[1]
    s.renew()                                                   # and the card kept for the next renewal is that fresh one
    assert b'"fresh":1' in s.read()[1] and cr.STATS["last_served"] == 2


def test_a_quick_renewal_answers_itself(slate):
    s = slate
    s.renew()
    s.hold.set()
    assert s.read()[0] == 200 and cr.STATS["last_served"] == 0 and len(s.built) == 1


def _offer(s, **changes):
    x = s.p.x
    rec = json.loads(x["rec"])
    rec["offer"].update(changes)
    x.update(rec=json.dumps(rec, separators=(",", ":")).encode(), rev=rec["offer"]["revision"], l=rec["offer"]["line"])
    ws._SNAP[s.p.lg] = dict(s.p.snap, gen=s.p.snap["gen"] + 1)


def test_a_new_board_with_the_same_row_still_answers(slate):
    """What a renewal usually is: another publication, the clocks moved, this offer and its card unchanged."""
    s, p = slate, slate.p
    rec = json.loads(p.x["rec"])
    rec["offer"]["seen_at"] = listings._iso(p.now - 3)
    p.x["rec"] = json.dumps(rec, separators=(",", ":")).encode()
    ws._SNAP[p.lg] = dict(p.snap, gen=p.snap["gen"] + 1)
    s.renew()
    until = cr._LAST.get(s.key)["until"]
    assert s.read() == (200, s.first) and cr.STATS["last_served"] == 1
    assert cr._LAST.get(s.key)["until"] == until                # the newer price clock does not lengthen the kept card


def _live(s, **changes):
    listings.LIVE[s.p.lg] = dict(listings.LIVE[s.p.lg], **changes)


@pytest.mark.parametrize("change", ["line", "revision", "payout", "taken_down", "moved", "first_absence", "repriced", "no_list", "teammate_row",
                                    "off_board", "hold", "feed", "units", "price_over", "too_old", "started", "price_panel"])
def test_never_for_a_changed_withdrawn_held_or_expired_card(slate, change):
    s, p = slate, slate.p
    e = cr._LAST.get(s.key)
    assert cr._last(s.key) is e
    if change == "line":
        _offer(s, line=99.5)
    elif change == "revision":
        _offer(s, revision="another")
    elif change == "payout":
        _offer(s, over={"offered": True, "payout": .5})
    elif change == "taken_down":
        _live(s, omit={p.key})
    elif change == "moved":
        _live(s, moved={p.key: "i-other"})
    elif change == "first_absence":
        _live(s, missing={p.key: p.now})
    elif change == "repriced":
        _live(s, payouts={p.key: (1.5, .5)}, again={p.key: p.now - 1})
    elif change == "no_list":
        listings.LIVE[p.lg] = None
    elif change == "teammate_row":                              # another line of this player, a possible donor of his grade, was taken down
        e["offers"] |= {("prizepicks", "s-gone")}
    elif change == "off_board":
        ws._SNAP[p.lg] = dict(p.snap, gen=p.snap["gen"] + 1, index={})
    elif change == "hold":
        s.mp.setattr(self_audit, "gen", lambda: 77)
    elif change == "feed":
        ws._SNAP[p.lg] = dict(p.snap, feeds={p.book: {"state": "stale"}})
    elif change == "units":
        s.mp.setattr(ws.units_all, "key", lambda: "other rule")
    elif change == "price_over":
        e["until"] = p.now
    elif change == "too_old":
        e["at"] = p.now - cr.LIFE_S
    elif change == "started":
        rec = json.loads(p.x["rec"])
        rec["event"]["lock_utc"] = listings._iso(p.now)
        p.x["rec"] = json.dumps(rec, separators=(",", ":")).encode()
        ws._SNAP[p.lg] = dict(p.snap, gen=p.snap["gen"] + 1)
    else:
        e["panel"] = "old prices"
        s.mp.setattr(nfl_listing_prices, "token", lambda *a: "new prices")
    assert cr._last(s.key) is None


def test_a_withdrawn_card_waits_and_is_gone(slate):
    s = slate
    s.renew()
    _live(s, omit={s.p.key})
    served = cr.STATS["last_served"]
    assert s.read()[0] == 404 and cr.STATS["last_served"] == served and cr._LAST.get(s.key) is None


def test_a_card_that_ends_during_the_wait_is_not_sent(slate):
    s = slate
    s.renew()
    real, calls = cr._last, []

    def over(key, now=None):
        calls.append(1)
        return real(key, now) if len(calls) == 1 else None
    s.mp.setattr(cr, "_last", over)
    assert s.waits() and cr.STATS["last_served"] == 0 and cr.STATS["last_ended"] == 1


@pytest.mark.parametrize("clock", ["price", "donor", "read", "reference", "book", "pair", "list", "proof"])
def test_the_first_clock_of_the_card_is_its_end_and_reading_never_moves_it(slate, clock):
    s, p = slate, slate.p
    doc, soon = json.loads(s.first), p.now + 7
    if clock == "price":
        doc["record"]["offer"]["seen_at"] = listings._iso(p.now - 1800 + 7)
    elif clock == "donor":
        doc["record"]["scout"]["donor_until"] = soon
    elif clock == "read":
        grades._read_of(p.lg, grades.prop_key(doc["record"])).donor_until = soon
    elif clock == "reference":
        doc["grade_reference"] = {"until": soon}
    elif clock == "book":
        doc["books"] = [{"expires_at": listings._iso(soon)}]
    elif clock == "pair":
        doc["record"]["pair_form"] = {"valid_until": soon}
    elif clock == "list":
        _live(s, stats={p.book: {"read_at": soon - listings.FRESH}})
    else:
        _live(s, proof_until=soon)
    assert cr._ends(p.lg, s.key, doc, [], p.now) == soon
    e = cr._LAST.get(s.key)
    was = e["at"], e["until"]
    s.renew()
    for _ in range(3):
        assert s.read()[0] == 200
    assert (e["at"], e["until"]) == was and cr.STATS["last_served"] == 3


def test_nothing_is_kept_from_an_unproven_board_or_a_price_that_is_over(slate):
    s = slate
    cr._LAST.clear()
    cr._NOT_KEPT.clear()
    sig = cr.signature(*s.key)
    doc = json.loads(s.first)
    doc["record"]["offer"]["seen_at"] = listings._iso(s.p.now - 1800)
    cr._keep(s.p.srv, s.key, s.first, sig, s.p.now, doc, cr.Piece(s.first))
    assert cr._LAST.get(s.key) is None and cr.stats()["last"]["not_kept"] == {"clock": 1}
    s.renew()
    cr._keep(s.p.srv, s.key, s.first, sig, s.p.now, piece=cr.Piece(s.first))
    assert cr._LAST.get(s.key) is None


def test_seven_hundred_readers_and_one_rebuild(slate):
    s = slate
    s.renew()
    readers = [s.ask() for _ in range(700)]
    for t in readers:
        t.join(20)
    assert not s.hold.is_set() and all(t.out == [(200, s.first)] for t in readers)
    assert len(s.built) == 1 and sum(t.name == "card-renewal" for t in threading.enumerate()) <= 1
    assert len(cr._LAST) == 1


def test_readers_of_many_cards_start_only_a_few_reads(monkeypatch):
    cr.reset()
    hold, reads = threading.Event(), []

    def read():
        reads.append(1)
        assert hold.wait(10)
        return 200, b"fresh"
    kept = {"piece": cr.Piece(b"last"), "at": time.time()}
    monkeypatch.setattr(cr, "_last", lambda *a: kept)
    monkeypatch.setattr(cr, "_renewing", lambda *a: True)
    monkeypatch.setattr(cr, "signature", lambda *a, **k: None)
    for i in range(40):
        cr._LAST.put(("nba", "prizepicks", f"s-{i}"), kept)
    try:
        assert [cr.line(None, ("nba", "prizepicks", f"s-{i}"), read) for i in range(40)] == [(200, b"last")] * 40
        assert len(reads) == cr.LAST_READS
    finally:
        hold.set()
        for _ in range(300):
            if not cr._FLIGHTS:
                break
            time.sleep(.01)
        cr.reset()


def test_a_failed_renewal_keeps_the_last_card_and_a_missing_one_ends_it(slate):
    s = slate
    s.renew()

    def broken():
        raise ConnectionError("made up")
    assert cr.line(s.p.srv, s.key, broken) == (200, s.first)
    assert cr.line(s.p.srv, s.key, lambda: (503, b"{}")) == (200, s.first)
    assert cr.line(s.p.srv, s.key, lambda: None) is None
    assert cr._LAST.get(s.key) is None


@pytest.mark.parametrize("why", ["switch", "smoke", "ladder", "extra"])
def test_the_ordinary_read_alone(slate, why):
    import smoke_ns
    s, key = slate, slate.key
    s.renew()
    if why == "switch":
        s.mp.setenv("SCOUT_CARD_LAST_1231", "0")
    elif why == "smoke":
        s.mp.setattr(smoke_ns, "active", lambda: True)
    else:
        key = (*key[:2], {"ladder": "i-v-", "extra": "x-"}[why] + "1")
        cr._LAST.put(key, cr._LAST.get(s.key))
    here = threading.current_thread()
    assert cr.line(s.p.srv, key, lambda: (200, threading.current_thread())) == (200, here)
    s.hold.set()


def test_only_the_card_and_its_research_ask_for_it():
    """A slip, Auto-build, a tracked pick, a stake and Genie read their own fresh checks."""
    tree = ast.parse((ROOT / "workspace_api.py").read_text(encoding="utf-8"))
    asks = {f.name: ast.unparse(n.args[3]) for f in tree.body if isinstance(f, ast.FunctionDef) for n in ast.walk(f)
            if isinstance(n, ast.Call) and ast.unparse(n.func) == "_line_shared" and (len(n.args) > 3 or n.keywords)}
    assert asks == {"get_line": "True", "get_player_research": "not split"}
    for path in ROOT.glob("*.py"):
        if path.name != "card_ready.py":
            text = path.read_text(encoding="utf-8")
            assert "cards_last" not in text, path.name
            assert text.count('__import__("card_ready").line(') == (path.name == "workspace_api.py"), path.name


def test_the_sport_a_member_may_not_see_stays_closed(slate):
    s = slate
    s.renew()
    s.mp.setattr(api, "_sport_q", lambda *a: None)
    assert s.read()[0] == 404 and cr.STATS["last_served"] == 0


# ------------------------------------------------------------------------------------------------ slow-1231

@pytest.fixture
def slow(monkeypatch, tmp_path):
    clock = [100.]
    monkeypatch.setattr(cr.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(cr, "_SLOW_ST", {"path": None, "timer": False, "loaded": False})
    monkeypatch.setattr(cr, "_SLOW", type(cr._SLOW)(maxlen=cr.SLOW_KEEP))
    timers = []

    class Timer:
        def __init__(self, s, fn):
            self.fn = fn

        def start(self):
            timers.append(self.fn)
    monkeypatch.setattr(cr.threading, "Timer", Timer)

    def read(sport="nba", **stages):
        with cr.timed(sport):
            for name, s in stages.items():
                clock[0] += s
                cr.stage(name)
            clock[0] += 60                                      # a slow phone takes the answer
    return type("S", (), dict(read=staticmethod(read), timers=timers, path=tmp_path / "slow_cards.json"))


def test_a_slow_read_names_its_stages_and_survives_a_restart(slow, monkeypatch):
    slow.read(standard_slow=2.9)
    assert not slow.timers and cr.slow_reads() == []
    slow.read(board_read=1., standard_slow=7.25, grade_slow=.01)
    assert len(slow.timers) == 1 and not slow.path.exists()     # the request itself writes nothing
    row, = cr.slow_reads()
    assert set(row) == {"at", "sport", "s", "stages"} and row["sport"] == "nba" and row["s"] == 8.3
    assert row["stages"] == {"board_read": 1., "standard_slow": 7.2}
    slow.timers.pop()()
    assert json.loads(slow.path.read_bytes())["reads"] == [row]
    monkeypatch.setattr(cr, "_SLOW_ST", {"path": None, "timer": False, "loaded": False})
    cr._SLOW.clear()
    slow.read("nfl", research=5.)
    slow.timers.pop()()
    assert [r["sport"] for r in json.loads(slow.path.read_bytes())["reads"]] == ["nba", "nfl"]
    assert [r["sport"] for r in api.line_timing()["card_warm"]["cards_ready"]["slow_reads"]] == ["nfl", "nba"]


def test_the_file_stays_small_and_holds_no_words_from_the_address(slow, monkeypatch):
    slow.read("s-123?member=x", line_rest=9.)
    assert cr.slow_reads() == []
    for _ in range(3 * cr.SLOW_KEEP):
        slow.read(line_rest=4.)
    assert len(slow.timers) == 1
    slow.timers.pop()()
    assert len(json.loads(slow.path.read_bytes())["reads"]) == cr.SLOW_KEEP and slow.path.stat().st_size < 10_000
    slow.path.write_bytes(b"{broken")
    monkeypatch.setattr(cr, "_SLOW_ST", {"path": None, "timer": False, "loaded": False})
    assert cr.slow_reads() == []
    monkeypatch.setenv("SCOUT_CARD_SLOW_1231", "0")
    slow.read(line_rest=9.)
    assert not slow.timers and cr.slow_reads() == []


def test_the_real_read_reports_the_grade_it_waited_for(slate, tmp_path):
    s = slate
    s.mp.setattr(cr, "SLOW_S", .5)
    s.mp.setattr(cr, "_SLOW_ST", {"path": None, "timer": False, "loaded": False})
    s.mp.setattr(cr, "SLOW_FLUSH_S", 60)
    s.mp.setenv("SCOUT_CARD_LAST_1231", "0")
    s.renew()
    assert s.waits()
    row = cr.slow_reads()[0]
    assert row["sport"] == "nba" and max(row["stages"], key=row["stages"].get).startswith("standard_")
    assert s.p.key[1] not in json.dumps(row) and "behind" not in row
