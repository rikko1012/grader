"""PrizePicks hockey lines that were linked stay linked while a growing board needs new reads (names and ids made up).

Dec 30, 19:18Z: 311 unchanged first-period lines went out bare. Their games were verified in memory, but the pass ended
inside the 48 unread full-game lines that went before them.
"""
from datetime import timedelta
import json

import pytest

from offer_contracts import new_sports_prices as wire, nhl_period
from sports.new_sports import member_research as mr, nhl_pp_keep as keep, price_options, splits, store
from sports.tests.nhl_period_case import details
from sports.tests.test_nhl_pp_facts_1227 import db  # noqa: F401
from sports.tests.test_nhl_pp_keep_1227 import clock  # noqa: F401
from sports.tests.test_pp_nhl_period_research_1226 import NOW, attach, offer, rows

SWITCH = "SPORTS_NHL_PP_TURNS_1230"
SKATERS = 90
PASS = 3.0


class Board:
    """90 skaters of one slate with a full-game line and four first-period lines each. A skater's pages cost a 30th of a pass."""

    def __init__(self, db, monkeypatch, clock):
        self.db, self.clock = db, clock
        self.read, self.price = [], PASS / (SKATERS / 3)
        monkeypatch.setenv("SPORTS_NHL_PP_KEEP_1227", "1")
        monkeypatch.setattr(price_options, "time", mr.time)
        monkeypatch.setattr(keep, "time", mr.time)
        _, roster = mr.discover.load()
        boxes, facts = details()
        mine = roster[0]["id"]
        self.box = next(b for b in boxes if b["player_id"] == mine)
        self.fact = next(f for f in facts if f["player_id"] == mine)
        self.roster, self.model = roster, dict(roster[0])
        self.offers, self.boxes, self.facts = [], [], []
        for i in range(SKATERS):
            self.offers.extend(self.skater(i))
        store.append(db / "history.db", self.boxes)
        store.append(db / "splits" / "history.db", self.facts)
        look = keep.Kept.lookup

        def lookup(kept, row, proof, detail, warm, **kw):
            found = look(kept, row, proof, detail, warm, **kw)
            if found is None and not warm and proof["player_id"] not in self.read:
                self.read.append(proof["player_id"])
                clock[0] += self.price
            return found
        monkeypatch.setattr(keep.Kept, "lookup", lookup)

    def skater(self, i):
        pid, name = "nhl:nhl:" + str(4000 + i), "Roster Player" + chr(65 + i // 26) + chr(65 + i % 26)
        self.roster.append(dict(self.model, id=pid, name=name))
        box = dict(self.box, player_id=pid)
        self.boxes.append(box)
        self.facts.append(dict(self.fact, player_id=pid, context=dict(self.fact["context"], base=splits.binding(box))))
        lines = [offer("goals", scope="full_game", label="Goals"), *(offer(k) for k in nhl_period.LABELS)]
        return [dict(o, player=name, player_id="nhl:prizepicks:" + str(3000 + i), offer_id=str(20000 + i * 10 + j))
                for j, o in enumerate(lines)]

    def work(self, seconds, offers=None):
        """One pass: the names of the lines that went out with their games."""
        now, self.clock[0] = NOW + timedelta(seconds=seconds), 0.0
        self.read.clear()
        offers = self.offers if offers is None else offers
        for p in self.roster:
            p["observed_at"] = wire.iso(now.timestamp() - 5)
        for e in mr.discover.load()[0]:
            e["observed_at"] = wire.iso(now.timestamp() - 5)
        self.doc = attach(self.db, [dict(o, observed_at=wire.iso(now.timestamp() - 1)) for o in offers], now=now, seconds=PASS)
        self.shown = {r["offer"]["offer_id"]: r for r in rows(self.doc, now)}
        return {k for k, r in self.shown.items() if r.get("research_log")}


@pytest.fixture
def board(db, monkeypatch, clock):
    return Board(db, monkeypatch, clock)


def repriced(board, n):
    """New lines in every pass: another market of 60 skaters, each time at another price, so each needs its pages again."""
    label = "Assists"
    return [dict(offer("assists", scope="full_game", label=label), player=board.offers[i * 5]["player"],
                 player_id=board.offers[i * 5]["player_id"], offer_id=str(50000 + i), revision=f"{n * 100 + i:064x}")
            for i in range(60)]


def test_a_third_per_pass_links_every_line_and_holds_it_for_an_hour(board):
    everything = {o["offer_id"] for o in board.offers}
    seen = set()
    for n in range(3):
        got = board.work(90 * n)
        assert len(board.read) <= SKATERS / 3 + 1
        assert seen <= got
        seen = got
    first = None
    for n in range(3, 44):                              # more than an hour, new prices in every pass
        got = board.work(90 * n, board.offers + repriced(board, n))
        assert everything <= got, (n, len(everything - got))
        games = {k: board.shown[k]["research_log"]["games"] for k in everything}
        first = first or games
        assert games == first


def test_switch_off_is_the_order_as_before(board, monkeypatch):
    monkeypatch.setenv(SWITCH, "0")
    everything = {o["offer_id"] for o in board.offers}
    board.price = 0
    assert board.work(0) == everything
    board.price = PASS / (SKATERS / 3)
    got = board.work(90, board.offers + repriced(board, 1))
    assert len(everything - got) > 200
    assert not (board.db / ".nhl-pp-turns-v1.bin").exists()


def test_complete_pass_is_the_same_bytes(board, monkeypatch):
    board.price = 0
    out = []
    for value in ("0", "1"):
        monkeypatch.setenv(SWITCH, value)
        (board.db / keep.Facts.__init__.__globals__["NAME"]).unlink(missing_ok=True)
        board.work(0)
        board.work(90)
        out.append(json.dumps(board.doc["research_prices"], sort_keys=True))
    assert out[0] == out[1]


def test_longest_waiting_first_soonest_game_first_among_equals(tmp_path):
    from sports.new_sports import nhl_pp_turns as turns
    at = NOW.timestamp()

    def row(name, hours, scope="full_game", skater="1"):
        return dict(_ladder_key=name * 32, offer=dict(start=wire.iso(at + 3600 * hours), scope=scope, player_id=skater))
    late, early, period, saved = row("a", 9, skater="9"), row("b", 5), row("c", 5, "first_period"), row("d", 30, "first_period")
    first = turns.Turns(tmp_path, wire.iso(at))
    queue = first.order([saved, late, period, early], {saved["_ladder_key"]}, lambda o: None)
    assert queue == [saved, early, period, late]
    for r in queue[:3]:
        first.turn(r)                                    # the clock ends inside the third one
    first.save(queue)
    soon, new = row("e", .5, skater="5"), row("f", 4, skater="6")
    second = turns.Turns(tmp_path, wire.iso(at + 90))
    assert second.order([new, early, period, late, soon], set(), lambda o: None)[0] is soon
    second = turns.Turns(tmp_path, wire.iso(at + 90))
    assert [r["_ladder_key"][0] for r in second.order([new, early, period, late], set(), lambda o: None)] == list("bcaf")


def test_lines_within_the_hour_that_never_link_do_not_shut_out_later_games(tmp_path):
    from sports.new_sports import nhl_pp_turns as turns
    at = NOW.timestamp()

    def row(name, hours):
        return dict(_ladder_key=name * 32, offer=dict(start=wire.iso(at + 3600 * hours), scope="full_game", player_id=name))
    later, soon = row("a", 6), [row(name, .9) for name in "bcdef"]
    for n in range(12):                                  # every pass has time for two lines, and none of them links
        order = turns.Turns(tmp_path, wire.iso(at + 90 * n))
        queue = order.order([later, *soon], set(), lambda o: None)
        assert n or queue[0] in soon                     # the last hour still comes first among equals
        for r in queue[:3]:
            order.turn(r)
        order.save(queue)
        if later in queue[:2]:
            break
    assert later in queue[:2] and n <= 10            # ten minutes ahead plus the turns of the others


def test_new_full_games_get_their_bytes_on_a_full_wire(board, monkeypatch):
    board.price = 0
    everything = board.work(0)
    full = {o["offer_id"] for o in board.offers if o["scope"] == "full_game"}
    size = len(json.dumps(board.doc["research_prices"][wire.PP], separators=(",", ":")))
    monkeypatch.setattr(wire, "MAX_WIRE", size + 2000)
    new = repriced(board, 1)[:20]
    got = board.work(90, board.offers + new)
    assert full | {o["offer_id"] for o in new} <= got
    assert everything - got                              # some first periods had to leave, as before


def test_order_file_holds_times_only_and_a_broken_one_is_ignored(board):
    board.work(0)
    path = board.db / ".nhl-pp-turns-v1.bin"
    written, last = json.loads(path.read_bytes()[32:])
    assert set(map(type, last.values())) == {int} and all(len(k) == 16 for k in last)
    before = len(board.work(90))
    path.write_bytes(b"torn")
    assert len(board.work(180)) > before


# ---------------------------------------------------------------- the four cases that ended the kept links of Dec 27

def test_no_first_period_goes_out_past_the_age_of_its_source(board, monkeypatch):
    board.price = 0
    periods = {o["offer_id"] for o in board.offers if o["scope"] == "first_period"}
    assert periods <= board.work(0)
    events, _ = mr.discover.load()
    work = board.work

    def stale(age):
        now = NOW + timedelta(seconds=90)
        offers = [dict(o, observed_at=wire.iso(now.timestamp() - 1)) for o in board.offers]
        for x in (*events, *board.roster):
            x["observed_at"] = wire.iso(now.timestamp() - age)
        doc = attach(board.db, offers, now=now, seconds=PASS)
        return {r["offer"]["offer_id"] for r in rows(doc, now) if r.get("research_log")}
    assert not stale(21602) & periods
    assert periods <= stale(21000)
    assert periods <= work(180)


def test_evidence_ends_with_its_own_clock(board):
    board.price = 0
    board.work(0)
    block = board.doc["research_prices"][wire.PP]
    item = next(x for x in block["other"] if x[0][wire.OFFER.index("scope")] == "first_period")
    checked = wire.ts(item[2][1])
    assert checked == NOW.timestamp()
    assert wire.extra("nhl", block["seen"], item, checked + 179)[0].get("research_log")
    assert not wire.extra("nhl", block["seen"], item, checked + 181)[0].get("research_log")
    board.work(90)
    block = board.doc["research_prices"][wire.PP]
    assert all(wire.ts(x[2][1]) == NOW.timestamp() + 90 for x in block["other"] if x[2])


@pytest.mark.parametrize("change", ["revision", "price"])
def test_back_to_an_earlier_offer_brings_no_proof_back(board, monkeypatch, change):
    """A -> B -> A, and the same with only the second price of a group changed. The clock ends before the reads of B and A."""
    board.price = 0
    board.work(0)
    target = board.offers[0]
    old = dict(target)
    other = dict(old, revision="9" * 64) if change == "revision" else dict(old, line=old["line"] + 2, revision="8" * 64)
    board.price = PASS * 2                                # one read uses up the whole pass
    kept = {o["offer_id"] for o in board.offers} - {target["offer_id"]}
    others = board.offers[1:]
    seen = []
    look = keep.Kept.lookup

    def lookup(self, row, *a, **k):
        found = look(self, row, *a, **k)
        if row["offer"]["offer_id"] == target["offer_id"]:
            seen.append(found)
        return found
    monkeypatch.setattr(keep.Kept, "lookup", lookup)
    assert kept <= board.work(90, [other, *others])
    assert kept <= board.work(180, [old, *others])
    assert seen and all(found is None for found in seen)   # nothing saved for either: each needed a read of its own
