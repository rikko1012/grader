"""cards-0102: the card index takes what the board's grade just wrote on a row (SCOUT_CARD_GRADED_0102) and keeps the lines of the period
rows only the listing view has (SCOUT_CARD_LISTED_0102, which needs the first). Each row was read a second time after every grade, and those
period rows for every index. SCOUT_CARD_MAINS_0102: a line's skew worked out once.
What a card prints is the same with the switches off, and no row's answer is used past the moment it would read differently. Made-up names."""
import copy
import json
import random
import types

import pytest

import card_books as cb
import grade_every as g
import self_audit
import spent
import workspace_books as wb
import workspace_listings as wl
from tests.test_grade_every_1223 import NOW, body, on, row  # noqa: F401
from tests.test_standard_line_1223 import at, defaults, own  # noqa: F401

SWITCHES = ("SCOUT_CARD_GRADED_0102", "SCOUT_CARD_LISTED_0102", "SCOUT_CARD_MAINS_0102")


def dump(x):
    return json.dumps(x, separators=(",", ":")).encode()


def seen(r, t=NOW - 60):
    r["offer"].update(seen_at=wb._iso(t), revision=f"r-{r['offer']['offer_id']}")
    return r


def props(sport="nba"):
    """Three props: a standard with a goblin and another app's poor payout, one of two sides with history, one the model holds."""
    return [seen(r) for r in (
        at(1, 6.5, scout=own(.62, "B+"), sport=sport), at(2, 4.5, kind="goblin", scout=own(.8, "A"), sport=sport),
        at(3, 6.5, "underdog", over=.62, under=1.3, scout=own(.8, "A"), sport=sport),
        row(4, sport=sport, player="p2", history={"l20": {"over": 15, "under": 5, "n": 20}, "avg": 14.0}),
        row(5, sport=sport, player="p3", app="prizepicks", market={"p_over": .6, "p_under": .4, "sources": 3}))]


def period(n, line=3.5, **kw):
    """A period row only the listing view holds."""
    r = row(n, player=f"q{n}", period="first_quarter", line=line, app="underdog", **kw)
    r["offer"]["offer_id"] = f"i-{n}"
    return seen(r)


@pytest.fixture
def live(monkeypatch):
    """One sport as the process holds it: a publication, its parsed rows, the listing view's rows, the grade."""
    for d in (cb._IDX, cb._EXTRA, cb._BOARD, cb._TAIL, cb._LISTED, wb._PARSED, wl.LIVE):
        monkeypatch.setattr(*next((m, k) for m in (cb, wb, wl) for k, v in vars(m).items() if v is d), {})
    monkeypatch.setattr(cb, "attached", lambda *a, **k: None)
    monkeypatch.setattr(cb.bp, "enabled_ids", lambda: [])
    for k in SWITCHES:
        monkeypatch.delenv(k, raising=False)
    clock, viewed, real = [NOW], [], g.member_row
    monkeypatch.setattr(g.time, "time", lambda: clock[0])
    monkeypatch.setattr(g, "member_row", lambda sport, r: viewed.append(r["offer"]["offer_id"]) or real(sport, r))

    class Live:
        sport, now, seen = "nba", clock, viewed

        def publish(self, rows, listing=(), grade=True, sport="nba"):
            self.sport, text = sport, body(*rows, sport=sport)
            recs, major = json.loads(text)["records"], sport in ("nba", "nfl")
            self.s = {"body": text, "gen": 1, "at": NOW, "feeds": {}, "index": {(r["offer"]["platform"], r["offer"]["offer_id"]): {"rec": dump(r)} for r in recs}}
            self.recs = recs
            wb._PARSED[sport] = (text, recs, self_audit.gen(), 1)
            self.list(listing)
            self.merged = body(*listing, *rows, sport=sport) if major else text
            if grade:
                self.grade()

        def list(self, listing):
            wl.LIVE[self.sport] = {"stop": NOW + 9e4, "at": NOW, "again": {}, "payouts": {}, "omit": frozenset(),
                                   "cards": {(r["offer"]["platform"], r["offer"]["offer_id"]): (dump(r), b"", 0) for r in listing}}

        def grade(self):
            g.board_body(self.sport, self.merged, wait=True)

        def index(self):
            """(the index as text, the rows read again for it)."""
            viewed.clear()
            ix = cb.collect(None, self.sport, self.recs, self.s, clock[0])
            return json.dumps([[str(k), v] for k, v in ix.items()]), list(viewed)

        def old(self):
            """The index as it was made before, from nothing kept."""
            with pytest.MonkeyPatch.context() as m:
                for k in SWITCHES:
                    m.setenv(k, "0")
                for d in (cb._BOARD, cb._LISTED):
                    d.clear()
                out = self.index()
                for d in (cb._BOARD, cb._LISTED):
                    d.clear()
            return out
    return Live()


@pytest.mark.parametrize("sport", ["nba", "nhl", "cbb", "soccer"])
def test_the_cards_say_what_they_said_and_no_row_is_read_twice(live, sport):
    live.publish(props(sport), sport=sport)
    got, again = live.index()
    was, read = live.old()
    assert got == was and not again and len(read) == 5 and '"grade": "B+"' in got


def test_off_keeps_nothing(live, monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_GRADED_0102", "0")
    live.publish(props(), [period(1)])
    assert "cards" not in g._OUT["nba", None] and len(live.index()[1]) == 6 and not cb._LISTED
    assert len(live.index()[1]) == 1                          # the period row, for every index


def test_another_price_or_chance_under_the_same_name_is_read_again(live):
    rows = props()
    live.publish(rows)
    for change in (lambda r: r["offer"]["under"].update(payout=.5), lambda r: r["scout"].update(own(.55, "C")), lambda r: r["offer"].update(line=7.5)):
        new = copy.deepcopy(rows)
        change(new[2])                                        # the revision stays: the bytes speak, not the number beside them
        live.publish(new, grade=False)
        got, again = live.index()
        assert again == ["o3"] and got == live.old()[0]


def test_a_newer_listing_time_alone_is_the_same_row_with_its_own_time(live):
    rows = props()
    live.publish(rows)
    live.publish([seen(copy.deepcopy(r), NOW - 30) for r in rows], grade=False)
    got, again = live.index()
    assert again == [] and wb._iso(NOW - 30) in got and wb._iso(NOW - 60) not in got and got == live.old()[0]


def test_no_answer_outlives_its_own_end(live, monkeypatch):
    rows = props()
    rows[0]["offer"]["expires_at"] = wb._iso(NOW + 100)
    extra = period(1)
    extra["offer"]["expires_at"] = wb._iso(NOW + 100)
    live.publish(rows, [extra])
    monkeypatch.setattr(g, "_proof_fresh", lambda hit: True)   # only the row's own end speaks
    live.index()
    for t, read in ((99.9, []), (100.1, ["o1"])):
        live.now[0] = NOW + t
        cb._BOARD.clear()
        got, again = live.index()
        assert [x for x in again if x == "o1"] == read and ("i-1" in again) == bool(read) and got == live.old()[0], t


def test_a_clock_that_went_back_reads_the_rows_again(live):
    """A row graded after its price ran out says something else a minute earlier."""
    live.publish(props(), [period(1)])
    live.index()
    live.now[0] = NOW - 90
    cb._BOARD.clear()
    got, again = live.index()
    assert {"o1", "o2", "o3", "o4", "o5", "i-1"} <= set(again) and got == live.old()[0]


@pytest.mark.parametrize("late", [True, False])
def test_a_row_graded_when_its_price_was_out_is_read_again_once_it_is_listed(live, late):
    rows = [seen(r, NOW - (g.offer_sizing.quote_window("nba", False) + 10 if late else 60)) for r in props()]
    live.publish(rows)
    live.publish([seen(copy.deepcopy(r), NOW - 30) for r in rows], grade=False)
    got, again = live.index()
    assert bool(again) == late and got == live.old()[0]


def test_a_board_graded_while_the_card_index_is_still_loading(live, monkeypatch):
    """Right after a start another thread can be in the middle of importing card_books: the grade keeps nothing and never fails."""
    live.publish(props())
    good = g._OUT["nba", None]["body"] if "body" in g._OUT["nba", None] else None
    g._OUT.clear()
    monkeypatch.setitem(g.sys.modules, "card_books", types.ModuleType("card_books"))
    live.grade()
    out = g._OUT["nba", None]
    assert "cards" not in out and (good is None or out["body"] == good)


def test_a_read_something_joined_since_is_read_again(live):
    live.publish(props(), [period(1)])
    live.index()
    base = g._OUT["nba", None]
    read = base["reads"][g.prop_key(live.recs[3])]
    assert read.moved == ()
    read.moved_on()                                           # as Read.lead and _standard do when a tab adds to a graded prop
    cb._BOARD.clear()
    assert live.index()[1] == ["o4"]
    live.grade()
    assert live.index()[1] == []


def test_two_rows_under_one_name_are_read_as_before(live):
    rows = props()
    rows.append(copy.deepcopy(rows[3]))
    live.publish(rows)
    got, again = live.index()
    assert again == ["o4", "o4"] and got == live.old()[0]


def test_a_held_row_is_read_as_before(live, monkeypatch):
    live.publish(props())
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: {("underdog", "o4"): {}})
    assert live.index()[1] == ["o4"]


def test_a_period_row_is_made_once_until_it_changes(live):
    rows, listing, loads = props(), [period(1), period(2), period(3)], []
    live.publish(rows, listing)
    first, _ = live.index()
    kept = cb._LISTED["nba"][1]
    real = cb.json.loads
    with pytest.MonkeyPatch.context() as m:
        m.setattr(cb, "json", types.SimpleNamespace(loads=lambda b: loads.append(1) or real(b), dumps=json.dumps))
        assert live.index()[0] == first and not loads
        listing[1] = period(2, 4.5)                           # one moved since the grade
        live.list(listing)
        got, _ = live.index()
        assert len(loads) == 1 and got == live.old()[0] != first
        live.index()
        del listing[0]                                        # one gone
        live.list(listing)
        loads.clear()
        got, _ = live.index()
        assert len(loads) == 1 and "q1" not in got and got == live.old()[0]     # the moved one, which no grade has seen yet
        live.index()
        live.s = dict(live.s, feeds={"underdog": {"state": "stale"}})      # the feed is not current: no line of it
        got, _ = live.index()
        assert "q2" not in got and got == live.old()[0]
        live.s = dict(live.s, feeds={})
        live.index()
        loads.clear()
        live.publish(rows, listing)                           # a new grade: every row again
        g._OUT["nba", None]["src"] = b"old"
        live.grade()
        got, _ = live.index()
        assert len(loads) == 2 and got == live.old()[0]
    assert all(len(v) == 5 for v in kept.values())


def test_the_switch_of_the_period_rows_alone(live, monkeypatch):
    live.publish(props(), [period(1)])
    monkeypatch.setenv("SCOUT_CARD_LISTED_0102", "0")
    got, again = live.index()
    assert again == ["i-1"] and not cb._LISTED and got == live.old()[0]


def test_what_is_kept_goes_with_its_grade(live, monkeypatch):
    live.publish(props(), [period(1)])
    live.index()
    srv = types.SimpleNamespace(_RESULTS={})
    monkeypatch.setattr(spent, "_SEEN", {})
    mine = lambda: [x for x in spent._refused(srv, NOW) if x[0] == "period lines"]  # noqa: E731
    assert cb._LISTED and not mine()
    g._OUT["nba", None]["src"] = b"old"
    live.grade()
    assert [x[2] for x in mine()] == ["nba"]
    wb.reset()
    assert not cb._LISTED


# -------------------------------------------------------------------------------------------------------- one main line for each book
def test_the_main_lines_are_the_same_ones(monkeypatch):
    rnd = random.Random(1)
    side = lambda kind: rnd.choice([None, {"offered": True, "price": None}, {"offered": True, "price": rnd.choice([1.5, 1.83, 1.91, 2.0, 2.6]) if kind == "decimal" else rnd.choice([.3, .48, .5, .52, .7])}])  # noqa: E731
    for _ in range(4000):
        rows = []
        for _ in range(rnd.choice([1, 1, 2, 3, 6, 12])):
            kind = rnd.choice(["decimal", "ask", "multiplier"])
            rows.append({"book": rnd.choice("abcd"), "kind": rnd.choice(["app", "sportsbook"]), "line": rnd.choice([.5, 1.5, 2.5, 3.5, 4.5]), "price_kind": kind,
                         "line_type": rnd.choice(["standard", "goblin", "alternate"]), "main": rnd.random() < .6, "over": side(kind), "under": side(kind)})
        assert cb._mains([dict(x) for x in rows]) == cb._mains_before([dict(x) for x in rows])
    assert cb._marks() is cb._mains
    monkeypatch.setenv("SCOUT_CARD_MAINS_0102", "0")
    assert cb._marks() is cb._mains_before
