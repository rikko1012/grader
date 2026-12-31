"""An NHL supplemental quote can end before the rest of the publication."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import math

import pytest

import grade_every
import league_ready as lr
import server
import supplemental_quotes as sq
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_ready_1223 import Req, site, text  # noqa: F401


@pytest.fixture
def board(site, monkeypatch):
    s = site
    for name in ("SCOUT_BOARD_GRACE", "SCOUT_LEAGUES_READY_WARM", "SCOUT_PRICE_ROWS_KEEP"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(lr, "_first_page", lambda *args: None)
    monkeypatch.setattr(lr.membudget, "optional_turn", lambda mb: nullcontext(True))
    now = s["now"][0]
    snap = wn._SNAP["nhl"]
    snap.update(price_due=now+95, history_until=now+91, hold_rev=44, price_flags=wn._price_flags("nhl"))
    lr._ASKED["nhl"] = now
    first = now + 12.123456
    second = first + 6.5

    def line(book, name, end):
        return dict(sport="nhl", comparison_only=True, slip_ok=False,
                    scout=dict(grade="C", units=0, hold={"reason": '}, "comparison_rows":[ test'}),
                    offer=dict(platform=book, offer_id=name, seen_at=sq._iso(now-10), expires_at=sq._iso(end)))

    rows = [line("novig", "n1", first), line("novig", "n2", second), line("splash", "s1", first),
            line("splash", "s2", first+60)]
    base = snap["body"]

    def publish(end=first, fresh=rows):
        extra = sq._tail(fresh)
        attached = base[:-1] + extra + b"}"
        sq._keep("nhl", base, None, None, now, end, attached, end, extra, extra)
        return lr._keep(server, "nhl", attached, snap, lr._sources("nhl", now))

    return s, snap, rows, first, second, publish


def test_each_expiry_removes_only_its_own_rows_once_and_never_renews_grace(board, monkeypatch):
    s, snap, rows, first, second, publish = board
    original = publish()
    start = lr._weight(original)
    s["now"][0] = math.nextafter(first, -math.inf)
    assert s["get"]("nhl") is original
    calls = []
    compress = server.compress_br

    def once(body, ctype):
        calls.append(len(body))
        return compress(body, ctype)

    monkeypatch.setattr(server, "compress_br", once)
    s["now"][0] = first
    with ThreadPoolExecutor(max_workers=6) as pool:
        answers = list(pool.map(lambda _: s["get"]("nhl"), range(24)))
    kept = answers[0]
    assert len(calls) == 1 and all(result is kept for result in answers)
    assert kept["hard"] == second and original["hard"] == first and lr._READY["nhl"] is original
    assert text(kept) == snap["body"][:-1] + sq._tail([rows[1], rows[3]]) + b"}"
    assert kept["etag"] != original["etag"] and lr._weight(original) == start + lr._weight(kept)
    old = Req(etag=original["etag"])
    lr.send(old, server, kept)
    assert old.code == 200
    same = Req(etag=kept["etag"])
    lr.send(same, server, kept)
    assert same.code == 304
    s["now"][0] = second
    later = s["get"]("nhl")
    assert text(later) == snap["body"][:-1] + sq._tail([rows[3]]) + b"}"
    assert len(calls) == 2 and s["n"] == 0 and "nhl" in lr._DUE
    s["now"][0] = math.nextafter(first+wr.GRACE_S, -math.inf)
    assert s["get"]("nhl") is later
    s["now"][0] = first+wr.GRACE_S
    assert lr._nhl_comparisons(server, original) is None


def test_hidden_card_deadline_keeps_the_same_bytes_until_a_visible_price_ends(board):
    s, snap, rows, first, second, publish = board
    e = publish(first-2)
    weight = lr._weight(e)
    s["now"][0] = first-2
    kept = s["get"]("nhl")
    assert kept["br"] is e["br"] and kept["etag"] == e["etag"] and kept["hard"] == first
    assert lr._weight(e) == weight
    s["now"][0] = first
    assert s["get"]("nhl")["hard"] == second


def test_no_comparisons_left_keeps_only_the_original_graded_core(board):
    s, snap, rows, first, _, publish = board
    publish(first, [rows[0], rows[2]])
    s["now"][0] = first
    assert text(s["get"]("nhl")) == snap["body"]


@pytest.mark.parametrize("reason", [
    "withdrawal", "source", "switch", "hold", "body", "proof", "history", "price", "document",
    "snapshot", "moved", "publication", "price_flags", "warming", "grace", "keeping", "age", "late", "timeback",
])
def test_source_read_cannot_cross_another_boundary_even_after_filtering(board, monkeypatch, reason):
    s, snap, _, first, second, publish = board
    e = publish()
    s["now"][0] = first
    source = lr._sources

    def race(sport, now):
        same, have, prices = source(sport, now)
        if reason == "withdrawal": have = {"different"}
        if reason == "source": prices = ("other",)
        if reason == "switch": same = ("different",)
        if reason == "hold": snap["hold_rev"] += 1
        if reason == "body": snap["body"] += b" "
        if reason == "proof": e["proof_until"] = first
        if reason == "history": snap["history_until"] = first
        if reason == "price": snap["price_due"] = first
        if reason == "document": snap["built_at"] -= wn.SNAPSHOT_MAX_AGE_S
        if reason == "snapshot": wn._SNAP["nhl"] = dict(snap)
        if reason == "moved": snap["at"] += 1
        if reason == "publication": lr._READY["nhl"] = dict(e)
        if reason == "price_flags": snap["price_flags"] = ("old",)
        if reason == "warming": monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "0")
        if reason == "grace": monkeypatch.setenv("SCOUT_BOARD_GRACE", "0")
        if reason == "keeping": monkeypatch.setenv("SCOUT_PRICE_ROWS_KEEP", "0")
        if reason == "age": s["now"][0] = snap["at"] + wr.BOARD_S
        if reason == "late": s["now"][0] = second
        if reason == "timeback": s["now"][0] = math.nextafter(first, -math.inf)
        return same, have, prices

    monkeypatch.setattr(lr, "_sources", race)
    assert lr._nhl_comparisons(server, e) is None


@pytest.mark.parametrize("reason", ["core", "proof", "retry", "memory", "unknown", "naive", "nonprice", "future"])
def test_noncomparison_stop_or_ambiguous_clock_requires_normal_repair(board, monkeypatch, reason):
    s, snap, rows, first, second, publish = board
    if reason == "core": snap["price_due"] = first
    if reason == "proof": monkeypatch.setattr(grade_every, "cache_limits", lambda *a: (first, first))
    if reason == "retry": monkeypatch.setattr(grade_every, "cache_limits", lambda *a: (first, None))
    if reason == "memory": monkeypatch.setattr(lr.membudget, "optional_turn", lambda mb: nullcontext(False))
    if reason == "unknown": del rows[2]["offer"]["expires_at"]
    if reason == "naive": rows[3]["offer"]["expires_at"] = sq._iso(first)[:-1]
    if reason == "nonprice": rows[2]["comparison_only"] = False
    if reason == "future": rows[1]["offer"]["seen_at"] = sq._iso(first+2)
    e = publish()
    s["now"][0] = first
    assert lr._nhl_comparisons(server, e) is None
    assert lr._READY["nhl"]["hard"] == first


def test_clock_crossed_by_compression_returns_the_filtered_new_repair(board, monkeypatch):
    s, snap, rows, first, second, _ = board
    before = s["now"][0]
    base = snap["body"]
    extra = sq._tail(rows)
    attached = base[:-1] + extra + b"}"
    sq._keep("nhl", base, None, None, before, first, attached, first, extra, extra)
    compress = server.compress_br

    def slow(body, kind):
        result = compress(body, kind)
        s["now"][0] = first
        return result

    monkeypatch.setattr(server, "compress_br", slow)
    got = lr._first(server, "nhl", lambda *_: (attached, snap), before, repair=True)
    assert got["hard"] == second and text(got) == base[:-1] + sq._tail([rows[1], rows[3]]) + b"}"
    assert lr._READY["nhl"]["hard"] == first


def test_expiry_during_source_or_recompression_is_never_used(board, monkeypatch):
    s, snap, rows, first, second, publish = board
    e = publish()
    source = lr._sources
    compress = server.compress_br

    def slow_source(sport, now):
        s["now"][0] = max(first, now)
        return source(sport, now)

    def slow_compress(body, kind):
        s["now"][0] = second
        return compress(body, kind)

    s["now"][0] = first - .1
    monkeypatch.setattr(lr, "_sources", slow_source)
    assert s["get"]("nhl")["hard"] == second
    e.pop("remainder")
    monkeypatch.setattr(server, "compress_br", slow_compress)
    assert lr._nhl_comparisons(server, e) is None
    assert text(s["get"]("nhl")) == snap["body"][:-1] + sq._tail([rows[3]]) + b"}"


def test_a_surviving_comparisons_own_donor_is_always_a_hard_stop(board):
    s, _, rows, first, second, publish = board
    rows[-1]["scout"]["donor_until"] = first + .125
    e = publish()
    s["now"][0] = first
    assert s["get"]("nhl")["hard"] == first + .125
    s["now"][0] = first + .125
    assert lr._nhl_comparisons(server, e) is None
