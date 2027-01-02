"""The ready-slip scan reads and prices the boards once for all its entries, and ends when nobody can use its answer (2027-01-02)."""
import json
import time

import pytest

import workspace_auto as auto
import workspace_books as wb
import workspace_ev as we
from tests.test_auto_slips_cost import _nba_board, clean  # noqa: F401

NBA = {"nba": True}


@pytest.fixture
def board(monkeypatch):
    import server
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.delenv("SCOUT_AUTO_ONE_READ_0102", raising=False)
    _nba_board(monkeypatch)
    monkeypatch.setattr(we, "TTL", 0)                       # a full board: the 30 s price memo is over before the next entry
    monkeypatch.setattr(we, "FAIR_SETS", 0)
    n = {"read": 0, "price": 0}
    read, price = wb.records, we._price_legs

    def records(srv, sport):
        n["read"] += sport == "nba"
        return read(srv, sport)

    def price_legs(*a):
        n["price"] += 1
        return price(*a)
    monkeypatch.setattr(wb, "records", records)
    monkeypatch.setattr(we, "_price_legs", price_legs)
    return server, n


def plain(part):
    return [{k: v for k, v in e.items() if k != "slips"} | {"slips": [[(l["row_id"], l["side"], l["line"], l["ev"], l["p_market"]) for l in s["legs"]]
                                                                     for s in e["slips"]]} for e in part["entries"]]


def test_one_reading_gives_the_same_slips_for_a_fraction_of_the_work(board, monkeypatch):
    server, n = board
    monkeypatch.setenv("SCOUT_EV_FEW_ROWS_0102", "0")          # its own pool asks for the (kept) parsed board once more
    new = auto.ev_part(server, NBA)
    once = dict(n)
    monkeypatch.setenv("SCOUT_AUTO_ONE_READ_0102", "0")
    old = auto.ev_part(server, NBA)
    entries = len(auto._ev_entries())
    assert once == {"read": 1, "price": 1} and n["price"] - 1 == entries and n["read"] - 1 == entries
    assert any(e["slips"] for e in new["entries"]) and plain(new) == plain(old)
    assert {k: v for k, v in new.items() if k != "entries"} == {k: v for k, v in old.items() if k != "entries"}


def test_the_reading_is_this_scans_only_and_is_renewed_after_a_first_change(board, monkeypatch):
    server, n = board
    monkeypatch.setenv("SCOUT_EV_FEW_ROWS_0102", "0")          # switched on, only what changed is read again (test_ev_slips_0102)
    once = iter([True])
    auto.ev_part(server, NBA, first_changed=lambda: next(once))
    assert n["price"] == 2
    assert getattr(we._PINNED, "by", None) is None
    auto.ev_part(server, NBA)
    assert n["price"] == 3


def test_an_old_reading_is_not_used_any_more(board, monkeypatch):
    server, n = board
    monkeypatch.setattr(we, "PIN_S", 0)
    auto.ev_part(server, NBA)
    assert n["price"] == len(auto._ev_entries())


KEY = ("ev", ("nba",))


def legs_of(part):
    return {(l["book"], l["row_id"], l["side"]) for e in part["entries"] for s in e["slips"] for l in s["legs"]}


def test_a_price_that_moves_during_the_scan_costs_only_its_own_slips(board, monkeypatch):
    """Every look finds new inputs while the scan runs (a full NBA / NFL night): its slips that still hold are shown all the same."""
    server, _ = board
    done, real = [], auto._entry_slips
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: done.append(1) or real(*a))
    monkeypatch.setattr(auto, "_revision", lambda *a: len(done))
    made = auto._build_part(server, KEY)
    assert len(done) >= len(auto._ev_entries()) and legs_of(made["part"]) and made["revision"] == len(done)


def moved(monkeypatch, gone, how):
    """The board as it is after one offer changed."""
    import copy
    import json
    import workspace_api as wapi
    recs, snap = wb.records(None, "nba")
    recs, index = copy.deepcopy(recs), dict(snap["index"])
    for r in recs:
        k = r["offer"]["platform"], r["offer"]["offer_id"]
        if k != gone:
            continue
        if how == "closed":
            r["event"]["status"] = "closed"
        elif how == "revision":
            r["offer"]["revision"] = "another"
        elif how == "price":
            index[k] = dict(index[k], books=([dict(b, over=1.9, under=1.9) for b in index[k]["books"][0]], []))
        elif how == "withdrawn":
            index[k] = dict(index[k], books=([], []))
        index[k] = dict(index[k], rec=json.dumps(r))
    new = dict(snap, index=index, body=json.dumps({"records": recs}).encode())
    monkeypatch.setattr(wb, "records", lambda srv, sport: (recs, new) if sport == "nba" else (None, None))
    monkeypatch.setattr(wapi, "_sport_snap", lambda srv, sport: new if sport == "nba" else None)


@pytest.mark.parametrize("how", ["closed", "revision", "price", "withdrawn", "nothing"])
def test_the_recheck_drops_exactly_the_slips_with_a_pick_that_no_longer_holds(board, monkeypatch, how):
    server, n = board
    for r in wb.records(None, "nba")[0]:                    # as on the live index: each row names its game and player
        x = wb.records(None, "nba")[1]["index"][r["offer"]["platform"], r["offer"]["offer_id"]]
        r["player"].setdefault("key", r["player"]["name"])
        x.update(e=r["event"]["id"], pkey=r["player"]["key"])
    whole = auto.ev_part(server, NBA)
    gone = sorted(legs_of(whole))[0][:2]
    moved(monkeypatch, gone, how)
    n["price"] = 0
    got = auto._recheck(server, KEY, whole)
    before = [s for e in whole["entries"] for s in e["slips"]]
    hit = [s for s in before if how != "nothing" and any((l["book"], l["row_id"]) == gone for l in s["legs"])]
    after = [s for e in got["entries"] for s in e["slips"]]
    assert before and (hit or how == "nothing") and len(after) == len(before) - len(hit)
    assert how == "nothing" or gone not in {k[:2] for k in legs_of(got)}
    was = {tuple((l["row_id"], l["side"]) for l in s["legs"]) + (s["n"], s["entry_type"]): s for s in before}
    for s in after:
        old = was[tuple((l["row_id"], l["side"]) for l in s["legs"]) + (s["n"], s["entry_type"])]
        assert auto._ts(s["expires_at"]) <= auto._ts(old["expires_at"]) and s["min_ev"] > 0
    assert getattr(we._PINNED, "only", None) is None


def test_a_member_whose_scan_runs_out_of_time_gets_it_from_the_worker(board, monkeypatch):
    """The scan needs longer than a page waits: the first reader is told busy, the worker makes it, and the next read has the slips."""
    import json
    server, _ = board
    monkeypatch.setattr(auto, "MEMBER_SCAN_S", -1)
    monkeypatch.setattr(server, "FAIL_KEEP", 0.01)
    turns = []
    import background_turn
    real = background_turn.allocation
    monkeypatch.setattr(background_turn, "allocation", lambda mb, optional=False: turns.append(optional) or real(mb, optional=optional))
    st, body = auto.serve(server, NBA)
    assert (st, body) == (503, auto._BUSY) and auto.COUNTS["late_member"]
    end = time.monotonic() + 15
    while st != 200 and time.monotonic() < end:
        time.sleep(.2)
        st, body = auto.serve(server, NBA)
    assert st == 200 and any(e["slips"] for e in json.loads(body)["ev"]["entries"])
    assert turns == [False, False] and not auto._LATE           # one member scan, then the worker in a member's place; no more


def test_a_page_never_waits_behind_a_long_background_scan(board, monkeypatch):
    """Live 2027-01-02: every page waited 30 s for a background scan that took minutes, also when made slips were at hand."""
    import json
    import threading
    server, _ = board
    monkeypatch.setattr(auto, "start", lambda _: False)
    monkeypatch.setattr(server, "FAIL_KEEP", 0.01)
    gate, inside, real = threading.Event(), threading.Event(), auto._build_part

    def slow(*a):
        inside.set()
        gate.wait(20)
        return real(*a)
    monkeypatch.setattr(auto, "_build_part", slow)
    t = threading.Thread(target=lambda: auto._ensure(server, KEY, force=True, pace=auto._pacer()))
    monkeypatch.setitem(auto._THREAD, "key", KEY)
    monkeypatch.setitem(auto._THREAD, "since", time.time() - auto.JOIN_S - 1)
    t.start()
    try:
        assert inside.wait(5)
        began = time.monotonic()
        assert auto.serve(server, NBA) == (503, auto._BUSY)
        made = real(server, KEY)                                    # a scan made earlier, whose prices have moved since
        auto._PARTS[KEY] = dict(made, revision="before")
        st, body = auto.serve(server, NBA)
        assert st == 200 and any(e["slips"] for e in json.loads(body)["ev"]["entries"]) and time.monotonic() - began < 8
    finally:
        gate.set()
        t.join(10)


def test_a_slow_scan_has_its_slips_looked_up_again_and_a_refused_one_gets_a_members_place(board, monkeypatch):
    from contextlib import nullcontext
    import background_turn
    server, n = board
    looked, real = [], auto._recheck
    monkeypatch.setattr(auto, "_recheck", lambda *a: looked.append(1) or real(*a))
    assert auto._build_part(server, KEY)["part"]["entries"] and not looked
    monkeypatch.setattr(auto, "LOOK_S", -1)
    assert auto._build_part(server, KEY)["part"]["entries"] and looked == [1]
    auto._PARTS.clear()
    monkeypatch.setattr(background_turn, "allocation", lambda *a, **k: nullcontext(False))
    assert auto._build_part(server, KEY, auto._pacer()) is None
    auto._USED[KEY] = time.time()
    assert auto._wanted(KEY, None, time.time())


def test_the_next_scan_starts_before_the_last_one_is_too_old(board):
    now = time.time()
    auto._USED[KEY] = now
    e = {"t0": now - auto.EV_KEEP_S * .4 - 1}
    assert auto._wanted(KEY, e, now) and not auto._wanted(KEY, {"t0": now - 30}, now) and not auto._wanted(("arb", ("nba",)), e, now)
    assert auto.EV_KEEP_S * .6 > 130                                # room for a scan of a full night
    auto._USED[KEY] = now - auto.WANTED_S - 1
    assert not auto._wanted(KEY, e, now)                            # nobody reads it


@pytest.mark.parametrize("slips", [True, False])
def test_the_time_shown_is_the_time_something_was_checked(board, slips):
    server, _ = board
    made = auto._build_part(server, KEY)
    if not slips:
        made["whole"] = made["part"] = dict(made["part"], entries=[dict(h, slips=[]) for h in made["part"]["entries"]])
    old = auto._iso(time.time() - 60)
    made["whole"] = dict(made["whole"], as_of=old)
    made = dict(made, t0=time.time() - 60, part=dict(made["part"], as_of=old))
    auto._PARTS[KEY] = made
    got = auto._refresh(server, KEY, made)
    assert (got["part"]["as_of"] > old) is slips and got["part"]["max_age_s"] == made["part"]["max_age_s"]


def test_the_slot_is_handed_back_once_the_boards_are_read(board, monkeypatch):
    from contextlib import contextmanager
    import background_turn
    server, _ = board
    log, real = [], auto._entry_slips

    @contextmanager
    def turn(mb, optional=False):
        log.append("slot")
        try:
            yield True
        finally:
            log.append("free")
    monkeypatch.setattr(background_turn, "allocation", turn)
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: log.append("entry") or real(*a))
    assert auto._build_part(server, KEY)["part"]["entries"]
    assert log == ["slot", "entry", "free"] + ["entry"] * (len(auto._ev_entries()) - 1)
    log.clear()
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: 1 / 0)
    assert auto._build_part(server, KEY)["part"]["state"] in ("ok", "unavailable") and log == ["slot", "free"]


def test_one_scan_reads_the_pool_once_and_its_recheck_reads_a_new_one(board, monkeypatch):
    import workspace_api as wapi
    server, _ = board
    monkeypatch.setenv("SCOUT_EV_FEW_ROWS_0102", "0")          # switched on, the scan makes its own legs (test_ev_slips_0102)
    reads, real = [], wapi._slip_pool
    monkeypatch.setattr(wapi, "_slip_pool", lambda *a, **k: reads.append(1) or real(*a, **k))
    made = []
    monkeypatch.setattr(wapi, "_generate", lambda *a, **k: made.append(1) or (409, b"{}"))       # it reads the pool for itself
    auto.ev_part(server, NBA)
    assert reads == [1] and made
    monkeypatch.undo()
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")


def test_every_entry_of_a_scan_equals_its_own_build(board, monkeypatch):
    """The rows kept for the whole scan change nothing: each entry's sheet is the one it gets alone, field by field."""
    import workspace_ev as we
    server, _ = board
    at = time.time()
    monkeypatch.setattr(we.time, "time", lambda: at)
    alone = []
    for e in auto._ev_entries():
        p = we.params({"app": e["app"], "entry": e["entry"], "n": str(e["n"])}, ())
        with we.pinned():
            alone.append(json.dumps(we.build(server, p, NBA), sort_keys=True, default=str))
    with we.pinned():
        for twice in range(2):
            for e, want in zip(auto._ev_entries(), alone):
                p = we.params({"app": e["app"], "entry": e["entry"], "n": str(e["n"])}, ())
                assert json.dumps(we.build(server, p, NBA), sort_keys=True, default=str) == want
    assert len(set(alone)) > 3


def test_a_line_that_starts_during_the_scan_leaves_the_next_entry(board, monkeypatch):
    import workspace_ev as we
    server, _ = board
    at = [time.time()]
    monkeypatch.setattr(we.time, "time", lambda: at[0])
    e = auto._ev_entries()[0]
    p = we.params({"app": e["app"], "entry": e["entry"], "n": str(e["n"])}, ())
    with we.pinned():
        first = we.build(server, p, NBA)
        assert first["rows"]
        at[0] += 200                                                 # under PIN_S: same reading, later clock
        later = we.build(server, p, NBA)
        assert later["as_of"] == first["as_of"]
        ends = [we.wb._ts(r["start_utc"]) for r in later["rows"]]
        assert all(x > at[0] for x in ends)
        monkeypatch.setattr(we, "price_limits", lambda: {"sportsbook": 200, "exchange": 200})
        assert not we.build(server, p, NBA)["rows"]                  # prices past their limit by the clock, not by the reading


def test_the_memory_stays_counted_until_the_scan_ends(board, monkeypatch):
    import background_turn
    import membudget
    server, _ = board
    monkeypatch.setattr(background_turn, "pressure_on", lambda: True)
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295, "container_mb": 2000, "container_anon_mb": 2000})
    seen, real = [], auto._entry_slips
    now = lambda: (membudget._OPTIONAL_RESERVED, background_turn.COUNTS["running"])
    zero = now()
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: seen.append(now()) or real(*a))
    assert auto._build_part(server, KEY)
    assert seen[0] == (zero[0] + 440, zero[1] + 1) and set(seen[1:]) == {(zero[0] + 40, zero[1])} and now() == zero
    with we.pinned():
        we._PINNED.by["a"] = ([0] * 10000, {}, 0)                    # 10,000 legs; kept rows and pools are in the figure per leg
        we._PINNED.by["pool", "nba"] = [0] * 99999
        assert we.held_mb() == 150
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: 1 / 0)
    auto._build_part(server, KEY)
    assert now() == zero and not getattr(membudget._OPTIONAL_HERE, "mb", 0)


def test_the_time_limit_also_counts_inside_one_long_reading(board, monkeypatch):
    """One reading took longer than a page waits, and the limit was only looked at after it."""
    server, _ = board
    monkeypatch.setattr(auto, "MEMBER_SCAN_S", -1)
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: (we._yield(we.YIELD_EVERY), pytest.fail("the reading went on")))
    assert auto._build_part(server, KEY) is None and KEY in auto._LATE and we._PINNED.stop is None


def test_a_scan_without_an_end_is_stopped_and_arbitrage_still_ends_on_a_change(board, monkeypatch):
    server, _ = board
    monkeypatch.setattr(auto, "_revision", lambda *a: 2)
    with pytest.raises(auto._Deferred):
        auto._stopper(server, ("arb", ("nba",)), None, lambda: 1)()
    auto._stopper(server, KEY, None, lambda: 1)()
    monkeypatch.setattr(auto, "MEMBER_SCAN_S", -1)
    with pytest.raises(auto._Deferred):
        auto._stopper(server, KEY, None, lambda: 1)()


def test_the_page_and_the_scan_agree_on_the_wait():
    assert auto.MEMBER_SCAN_S < 30 < auto.SERVE_MAX_S and we.PIN_S >= auto.SCAN_S + 30 and auto.JOIN_S < 30
