"""A panel that arrived before grading belongs only to that exact successful grade."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import threading
import time

import pytest

import board_first
import board_handoff
import grade_every as grades
import nfl_listing_prices as prices
import self_audit
import supplemental_books as books
import supplemental_quotes as quotes
import workspace_api as api
import workspace_listings as listings
import workspace_ready as ready
import workspace_sports as sports
from tests import test_nba_q1_prices_1229 as nba, test_nfl_listing_prices_1229 as nfl
from tests.test_board_inline_recheck_1230 import expired  # noqa: F401
from tests.test_board_withdrawal_1229 import _keys, _merge

REAL_PANEL = prices.panel


@pytest.fixture
def changed(expired, monkeypatch):
    p = expired
    monkeypatch.setenv("SCOUT_BOARD_PANEL_PROOF_1231", "1")
    monkeypatch.setattr(quotes, "CACHE", {})
    monkeypatch.setattr(ready, "STATS", ready.STATS.copy())
    monkeypatch.setattr(ready, "_ENDED", {})
    monkeypatch.setattr(ready, "_FAILED", {})

    def snapshot(*_):
        if p.token == "before":
            p.token = "after"
        return p.snap

    monkeypatch.setattr(sports, "snapshot", snapshot)
    return p


def test_pending_panel_at_each_snapshot_does_not_force_another_read(changed, monkeypatch):
    p = changed

    def publication(*_):
        p.token += "x"
        return p.snap

    monkeypatch.setattr(sports, "snapshot", publication)
    assert p.answer()["same"][2][-1] == ("beforex",)
    assert p.made == [p.lg]


@pytest.mark.parametrize("fault", [
    "grade", "grade id", "grade source", "grade body", "failure", "wrong panel", "wrong sport",
    "snapshot", "listing", "inventory bytes", "generation", "old listing", "old board", "price",
    "exchange", "listing proof", "donor", "stake", "switch", "hold", "reverted panel",
])
def test_no_new_stamp_on_an_unproven_answer(changed, monkeypatch, fault):
    p = changed
    result = ready._assembly(p.srv, p.lg, p.make)
    key = p.lg, None
    hit = grades._OUT[key]
    assert hit["listing_panel"] == ("after",)
    def copy(raw):
        return memoryview(raw).tobytes()

    {
        "grade": lambda: grades._OUT.update({key: dict(hit)}),
        "grade id": lambda: hit.update(id=hit["id"] + 1),
        "grade source": lambda: hit.update(src=copy(hit["src"])),
        "grade body": lambda: hit.update(body=copy(hit["body"])),
        "failure": lambda: hit.update(failures=1),
        "wrong panel": lambda: hit.update(listing_panel=("before",)),
        "wrong sport": lambda: hit.update(listing_sport="nhl"),
        "snapshot": lambda: sports._SNAP.update({p.lg: dict(p.snap)}),
        "listing": lambda: listings.LIVE.update({p.lg: dict(p.prev)}),
        "inventory bytes": lambda: p.prev.update(body=copy(p.prev["body"])),
        "generation": lambda: p.snap.update(gen=p.snap["gen"] + 1),
        "old listing": lambda: p.prev.update(at=p.now - listings.READ_TTL),
        "old board": lambda: p.snap.update(at=p.now - sports.BOARD_TTL),
        "price": lambda: p.snap.update(price_due=p.now),
        "exchange": lambda: p.snap.update(exchange_due=p.now),
        "listing proof": lambda: p.prev.update(proof_until=p.now),
        "donor": lambda: hit["funding"].update(donor_until=p.now),
        "stake": lambda: hit["funding"].update(sport=p.lg, stamp=grades._proof_stamp(p.lg), age=120, until=p.now),
        "switch": lambda: monkeypatch.setenv("SCOUT_RESEARCH_1220", "0"),
        "hold": lambda: self_audit._STATE.update(gen=12, holds={p.lg: {p.key: {}}}),
        "reverted panel": lambda: setattr(p, "token", "before"),
    }[fault]()
    with pytest.raises(ready.Superseded):
        ready.keep(p.srv, p.lg, *result)
    assert ready._READY[p.lg] is p.old


@pytest.mark.parametrize("cause", ["no prior", "no replacement", "old switch", "new hold"])
def test_no_shortcut_across_unavailable_panels_or_changed_controls(changed, monkeypatch, cause):
    p = changed
    original = prices.panel
    monkeypatch.setattr(prices, "panel", lambda *a: original(*a) if p.token else None)
    if cause == "no prior":
        p.token = None

    def snapshot(*_):
        p.token = None if cause == "no replacement" else "after"
        if cause == "old switch":
            monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "changed")
        if cause == "new hold":
            self_audit._STATE.update(gen=12, holds={p.lg: {p.key: {}}})
        return p.snap

    monkeypatch.setattr(sports, "snapshot", snapshot)
    got = p.answer()
    assert p.made == [p.lg, p.lg] and ready._why_not(p.srv, p.lg, got, p.now) is None
    assert got["same"] == ready._sources(p.lg, p.now)[0]


@pytest.fixture
def comparison(changed, monkeypatch):
    p = changed
    monkeypatch.setenv("SCOUT_ONE_ANSWER", "1")
    row = json.loads(p.snap["index"][p.key]["rec"])
    row["offer"].update(platform="novig", offer_id="nv-1", over={"offered": True, "ask": .7},
                        under={"offered": True, "ask": .8})
    row.update(scout={"hold": {"short": "View only"}}, exchange_only=True, comparison_only=True)

    def attach(sport, snap, base, *_):
        tail = b',"comparison_rows":' + listings._dump([row])
        full = base[:-1] + tail + b"}"
        quotes._keep(sport, base, None, (), p.now, p.now + 40, full, p.now + 90, tail)
        return full

    monkeypatch.setattr(api, "_with_comparison", attach)
    # The warm pass pre-reads the snapshot before capturing its source receipt.
    # Move the price publication into the inventory read for both paths.
    monkeypatch.setattr(sports, "snapshot", lambda *_: p.snap)
    view = listings.view

    def publish(*args):
        if p.token == "before":
            p.token = "after"
        return view(*args)

    monkeypatch.setattr(listings, "view", publish)
    monkeypatch.setattr(ready.membudget, "optional_room", lambda: True)
    return p


@pytest.mark.parametrize("during", ["current", "grade replaced", "tail replaced", "tail failed", "tail expired"])
def test_comparison_and_grade_remain_pinned_through_compression(comparison, during):
    p = comparison
    result = ready._assembly(p.srv, p.lg, p.make)
    assert grades._OUT[p.lg, "+"]["body"] is result[0]
    old = p.srv.compress_br

    def compress(*args):
        key = (p.lg, None if during == "grade replaced" else "+")
        if "replaced" in during:
            grades._OUT[key] = dict(grades._OUT[key])
        elif during == "tail failed":
            grades._OUT[key]["failures"] = 1
        elif during == "tail expired":
            grades._OUT[key]["funding"]["donor_until"] = p.now
        return old(*args)

    p.srv.compress_br = compress
    if during == "current":
        got = ready.keep(p.srv, p.lg, *result)
        assert got["body"] == result[0] and got["until"] <= p.now + 90
        assert ready._why_not(p.srv, p.lg, got, p.now) is None
    else:
        with pytest.raises(ready.Superseded):
            ready.keep(p.srv, p.lg, *result)
        assert ready._READY[p.lg] is p.old


def test_a_stale_builder_cannot_replace_the_new_panel(changed):
    p = changed
    stale = ready._assembly(p.srv, p.lg, p.make)
    p.token = "third"
    newer = ready._inline(p.srv, p.lg, p.make, "switch or hold changed")
    assert newer["same"][2][-1] == ("third",)
    with pytest.raises(ready.Superseded):
        ready.keep(p.srv, p.lg, *stale)
    assert ready._READY[p.lg] is newer and p.answer() is newer


@pytest.mark.parametrize("path", ["direct", "first", "replacement", "quiet", "joined"])
@pytest.mark.parametrize("fault", ["lost once", "lost twice", "winner"])
def test_unknown_comparison_or_lost_publication_is_bounded(comparison, monkeypatch, path, fault):
    p = comparison
    if path in ("direct", "first"):
        ready._READY.clear()
        monkeypatch.setattr(ready, "_TRIED", {})
        monkeypatch.setattr(board_handoff, "on", lambda: path == "first")
        monkeypatch.setattr(board_handoff, "first", lambda *_: None)
    before = ready._READY.get(p.lg)
    arrived, proceed = threading.Event(), threading.Event()
    make, winner = p.make, []
    refreshed, errors = ready.STATS["refreshed"], ready.STATS["errors"]

    def race(*args):
        out = make(*args)
        if len(p.made) == 1:
            if path == "joined":
                arrived.set()
                assert proceed.wait(3)
            if fault == "winner":
                p.token = "third"
                other = ready._make_checked(*args, api._league_board)
                winner.append(ready.keep(*args, *other, ready._sources(p.lg, p.now)))
            else:
                quotes.CACHE.clear()
        elif fault == "lost twice":
            quotes.CACHE.clear()
        return out

    p.make = race

    def answer():
        if fault == "lost twice":
            with pytest.raises(board_handoff.NotYet):
                p.answer()
            return None
        return p.answer()

    if path == "quiet":
        assert ready.refresh(p.srv, p.lg, p.make, True) is None
        got = None
    elif path == "joined":
        with ThreadPoolExecutor(max_workers=1) as pool:
            warming = pool.submit(ready.refresh, p.srv, p.lg, p.make, True)
            try:
                assert arrived.wait(2)
                token = ready._RUNNING[p.lg]
                wait = token.wait

                def joined(*args):
                    assert token.demanded
                    proceed.set()
                    return wait(*args)

                monkeypatch.setattr(token, "wait", joined)
                got = answer()
            finally:
                proceed.set()
            assert warming.result(3) is (True if fault == "lost once" else None)
            if not winner:
                assert token.repaired is None
    else:
        got = answer()
    assert p.made == [p.lg] * (1 if winner or path == "quiet" else 2)
    assert ready.STATS["errors"] == errors and not ready._FAILED and not ready._RUNNING
    assert ready.STATS["refreshed"] == refreshed + int(path in ("joined", "first") and fault == "lost once")
    kept = ready._READY.get(p.lg)
    if winner:
        assert kept is winner[0] and kept["same"][2][-1] == ("third",)
    elif path == "quiet" or fault == "lost twice":
        assert kept is before
        return
    if path != "quiet":
        assert got is kept
    assert ready._why_not(p.srv, p.lg, kept, p.now) is None and kept["until"] == p.now + 90
    assert json.loads(kept["body"])["comparison_rows"][0]["offer"]["offer_id"] == "nv-1"


def test_first_shared_retry_honours_capacity(comparison, monkeypatch):
    p = comparison
    ready._READY.clear()
    monkeypatch.setattr(ready, "_TRIED", {})
    monkeypatch.setattr(board_handoff, "on", lambda: True)
    monkeypatch.setattr(board_handoff, "first", lambda *_: None)
    monkeypatch.setattr(ready.membudget, "optional_room", lambda: False)
    make = p.make

    def lose_receipt(*args):
        out = make(*args)
        quotes.CACHE.clear()
        return out

    p.make = lose_receipt
    with pytest.raises(board_handoff.NotYet):
        p.answer()
    assert p.made == [p.lg] and not ready._READY and not ready._FAILED and not ready._RUNNING


@pytest.mark.parametrize("initial", ["lost receipt", "cancelled during assembly"])
def test_even_a_stable_second_panel_checks_the_tail_through_compression(comparison, monkeypatch, initial):
    p = comparison
    ready._READY.clear()
    monkeypatch.setattr(board_handoff, "on", lambda: False)
    make, compress = p.make, p.srv.compress_br
    compressed = []

    def race(*args):
        out = make(*args)
        if len(p.made) == 1:
            if initial == "cancelled during assembly":
                raise ready.Superseded()
            quotes.CACHE.clear()
        return out

    def lose_grade(*args):
        compressed.append(p.token)
        grades._OUT[p.lg, "+"]["funding"]["donor_until"] = p.now
        return compress(*args)

    p.make, p.srv.compress_br = race, lose_grade
    with pytest.raises(board_handoff.NotYet):
        p.answer()
    assert compressed == ["after"] and p.made == [p.lg, p.lg] and not ready._READY


@pytest.mark.parametrize("delta", [0, 1])
def test_newer_publication_inside_lock_keeps_its_own_preview(comparison, monkeypatch, delta):
    p = comparison
    lock = ready._KEEP[p.lg]
    winner, notes = [], []
    monkeypatch.setattr(board_first, "note", lambda *args: notes.append(args[2]))
    monkeypatch.setattr(board_handoff, "drop", lambda *_: notes.append("drop"))

    @contextmanager
    def wait_for_other_pass():
        monkeypatch.setitem(ready._KEEP, p.lg, lock)
        monkeypatch.setattr(time, "time", lambda: p.now + delta)
        other = ready._make_checked(p.srv, p.lg, api._league_board)
        winner.append(ready.keep(p.srv, p.lg, *other, ready._sources(p.lg, time.time())))
        with lock:
            yield

    monkeypatch.setitem(ready._KEEP, p.lg, wait_for_other_pass())
    got = p.answer()
    assert got is winner[0] is ready._READY[p.lg] and p.made == [p.lg]
    assert notes == [got["body"], "drop"]


@pytest.mark.parametrize("path", ["direct", "replacement"])
@pytest.mark.parametrize("reason", ["expiry", "proof", "generation", "switch", "hold", "withdrawal", "future"])
def test_losing_pass_rejects_invalid_successor(changed, monkeypatch, path, reason):
    p = changed
    make = p.make

    def race(*args):
        if p.made:
            raise ready.Superseded()
        out = make(*args)
        p.token = "third"
        other = ready._make_checked(*args, api._league_board)
        winner = ready.keep(*args, *other, ready._sources(p.lg, p.now))
        {
            "expiry": lambda: winner.update(until=p.now),
            "proof": lambda: winner.update(proof_until=p.now),
            "generation": lambda: sports._SNAP.update({p.lg: dict(p.snap, gen=p.snap["gen"] + 1)}),
            "switch": lambda: monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "changed"),
            "hold": lambda: self_audit._STATE.update(gen=12, holds={p.lg: {p.key: {}}}),
            "withdrawal": lambda: _merge(p, p.now - 58, p.rows),
            "future": lambda: winner.update(at=p.now + 1),
        }[reason]()
        return out

    with pytest.raises(board_handoff.NotYet):
        if path == "direct":
            ready._inline(p.srv, p.lg, race, "switch or hold changed")
        else:
            p.make = race
            p.answer()


@pytest.mark.parametrize("at", ["comparison", "compression"])
def test_third_panel_only_publishes_after_its_own_grade(changed, monkeypatch, at):
    p = changed
    p.old["body"] = b"previous"
    original = p.srv.compress_br
    observed = []

    def move():
        assert ready._READY[p.lg] is p.old
        observed.append(grades._OUT[p.lg, None]["listing_panel"])
        p.token = "third"

    if at == "comparison":
        def compare(sport, snap, base, *_):
            move()
            return base
        monkeypatch.setattr(api, "_with_comparison", compare)
    else:
        def compress(*args):
            move()
            return original(*args)
        p.srv.compress_br = compress
    got = p.answer()
    assert observed == [("after",), ("third",)]
    assert got["same"][2][-1] == grades._OUT[p.lg, None]["listing_panel"] == ("third",)
    assert p.made == [p.lg, p.lg]


def test_withdrawal_still_rebuilds_the_remaining_offers(changed, monkeypatch):
    p = changed
    make = p.make

    def pull(*args):
        result = make(*args)
        if len(p.made) == 1:
            assert _merge(p, p.now - 58, p.rows)["omit"] == {p.key}
        return result

    p.make = pull
    got = p.answer()
    assert _keys(got) == _keys(p.old) - {p.key}
    assert p.made == [p.lg, p.lg] and p.answer() is got


@pytest.mark.parametrize("who", ["reader", "warmer"])
def test_joined_requests_get_one_grade_even_when_panel_arrived_during_listing(changed, monkeypatch, who):
    p = changed
    arrived, proceed = threading.Event(), threading.Event()
    old = listings.view

    def wait(*args):
        arrived.set()
        assert proceed.wait(3)
        p.token = "from inventory"
        return old(*args)

    monkeypatch.setattr(listings, "view", wait)
    monkeypatch.setattr(sports, "snapshot", lambda *_: p.snap)
    before = grades.STATS["built"]
    joined = ready.STATS["joined"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        try:
            first = pool.submit(p.answer) if who == "reader" else pool.submit(ready.refresh, p.srv, p.lg, p.make)
            assert arrived.wait(2)
            readers = [pool.submit(p.answer) for _ in range(3)]
            end = time.monotonic() + 2
            while ready.STATS["joined"] < joined + 3 and time.monotonic() < end:
                time.sleep(.005)
            assert ready.STATS["joined"] == joined + 3
        finally:
            proceed.set()
        got = readers[0].result(3)
        assert all(f.result(3) is got for f in readers)
        assert first.result(3) is (got if who == "reader" else True)
    assert got["same"][2][-1] == ("from inventory",)
    assert grades.STATS["built"] == before + 1 and p.made == [p.lg]


def test_real_current_pair_preserves_zero_units_and_original_quote_deadline(expired, monkeypatch):
    p = expired
    source = nba if p.lg == "nba" else nfl
    # Restore the real selector behind the small timing fixture.
    monkeypatch.setattr(prices, "panel", REAL_PANEL)
    monkeypatch.setattr(books, "_PANEL", {})
    monkeypatch.setattr(time, "time", lambda: source.T)
    # The reused withdrawal fixture is dated ten days after these quotes.
    # A pass from the past must not beat an answer from the future.
    ready._READY.clear()
    for flag in ("SCOUT_BOARD_PANEL_PROOF_1231", "SCOUT_SUPPLEMENTAL_BOOKS", "SCOUT_ALL_PROPS",
                 "SCOUT_PRICE_COMPARISON", "SCOUT_NBA_LISTING_PRICES", "SCOUT_NFL_LISTING_PRICES",
                 "SCOUT_BOOK_BETRIVERS", "SCOUT_BOOK_FANDUEL"):
        monkeypatch.setenv(flag, "1")
    a, r, q = source.data()
    p.snap.update(at=source.T - 1)
    p.prev.update(at=source.T, stop=source.T + 300, hold=source.T + 300, body=source.body(a, r),
                  cards={(r["offer"]["platform"], r["offer"]["offer_id"]): (json.dumps(r),)})
    source.publish(dict(q, over=2.25, under=1.6))
    old = source.show(p.prev["body"])[1]["scout"]

    def update(*_):
        source.publish(q)
        return p.snap

    monkeypatch.setattr(sports, "snapshot", update)
    got = ready._inline(p.srv, p.lg, p.make, "switch or hold changed")
    assert ready._READY[p.lg] is got
    assert p.made == [p.lg] and got["proof_until"] == source.T + 200
    row = json.loads(got["body"])["records"][1]
    scout = row["scout"]
    assert scout["listing_price"] == old["listing_price"] == q["book"]
    assert (scout["side"], scout["p_side"]) != (old["side"], old["p_side"])
    assert scout["units"] == scout["units_model"] == 0 and not row["slip_ok"]
    assert scout["donor_until"] == source.T + 200
    grades._OUT.pop((p.lg, None))
    assert grades.board_body(p.lg, p.prev["body"], wait=True) == got["body"]
    source.publish()
    assert ready._why_not(p.srv, p.lg, got, source.T) == "switch or hold changed"
    assert source.show(p.prev["body"])[1]["scout"]["ap"] == "form"
