"""A default request must reach the shared answer before reading a single board.
Two market reads may ask for different entries but share one price computation.
"""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import threading
import time

import pytest

from gradecore import ev_board
from tests.book_rules_fixture import like_the_app
from tests.test_pickem_ev import book, rec, snap
import workspace_ev as ev
import workspace_live_prices as live
import workspace_market_research as research
import workspace_listings as listing


@pytest.fixture
def clean(monkeypatch):
    for name in ("_LEGS", "_FAIR", "_KNOWN", "_LAST", "_FIT"):
        monkeypatch.setattr(ev, name, {})
    like_the_app(monkeypatch)
    monkeypatch.setattr(listing, "enabled", lambda: False)
    monkeypatch.setattr(live, "active", lambda *a: {})
    monkeypatch.setattr(live, "suffix", lambda *a: ())
    monkeypatch.setattr(research, "direct_books", lambda *a: ())
    rows = [(rec("p1", 20.5), [book(b, 20.5, 1.7, 2.25, 10) for b in ("fanduel", "betrivers")])]
    board = snap(rows)
    monkeypatch.setattr(ev.wb, "records",
                        lambda _, s: ([rows[0][0]], board) if s == "nba" else (None, None))
    return board


@pytest.mark.parametrize("q", [{}, {"app": "underdog"}, {"preset": "custom"}, {"w": "fanduel:2"},
                               {"method": "worst", "min_books": "1"}, {"entry": "power", "open": "1"}])
def test_default_hit_never_reopens_the_boards(clean, monkeypatch, q):
    monkeypatch.setattr(ev.wb, "records", lambda *_: pytest.fail("cache hit called underlying sport"))
    got = []
    srv = SimpleNamespace(shared=lambda key, compute, ttl: got.append(key) or (200, b"cached"))
    assert ev.shared(srv, q, {"nba": True, "nfl": False}) == (200, b"cached")
    assert got == [("ws_pickem_ev", ev.params(q), ("nba",))]


@pytest.mark.parametrize("q", [{"req": "fanduel,betrivers"}, {"preset": "custom", "w": "fanduel:0,betrivers:0"}])
def test_filtered_read_still_validates_members_own_books(clean, monkeypatch, q):
    allowed, vis, got = {"nba": True, "nfl": False}, [], []
    srv = SimpleNamespace(shared=lambda key, compute, ttl: got.append(key) or (200, b"ok"))
    monkeypatch.setattr(ev, "known_books", lambda s, a: vis.append(a) or ["fanduel"])
    assert ev.shared(srv, q, allowed) == (200, b"ok")
    assert vis == [allowed] and got[0][1] == ev.params(q, ["fanduel"])


def test_different_entries_in_a_cold_burst_prepare_one_ledger_and_one_price_per_side(clean, monkeypatch):
    attached, prices = [], []
    real_attach, real_price = live.attached, ev_board.price_leg

    def attach(*a, **kw):
        attached.append(a[1])
        time.sleep(.04)
        return real_attach(*a, **kw)

    def price(*a, **kw):
        prices.append(a[1])
        time.sleep(.02)
        return real_price(*a, **kw)
    monkeypatch.setattr(live, "attached", attach)
    monkeypatch.setattr(ev_board, "price_leg", price)
    start = threading.Barrier(8)
    now = time.time()

    def read(i):
        p = ev.params({"app": ev.APPS[i % 2]})
        start.wait(5)
        return ev._priced(None, p, now, with_time=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(read, range(8)))
    assert attached == ["nba"]
    assert sorted(prices) == ["over", "under"]
    rows, scores, at = results[0]
    assert len(rows) == len(scores) == 2 and at == now
    assert all(r is rows and s is scores and t == at for r, s, t in results)
    assert not ev._SCANNING


def test_revision_and_filter_change_do_not_share_prices(clean):
    p = ev.params({})
    now = time.time()
    first = ev._priced(None, p, now)
    assert first[1] == ev._priced(None, p, now + .1)[1]
    second = ev._priced(None, ev.params({"min_books": "4"}), now)
    assert second[0] is first[0] and second[1] is not first[1]
    clean["body"] += b" "
    third = ev._priced(None, p, now + .2)
    assert third[0] is not first[0] and third[1] is not first[1]
    late = ev._priced(None, p, now + ev.TTL + 1)
    assert late[1] is not third[1]


def test_failure_releases_the_slot_and_never_publishes_a_partial_scan(clean, monkeypatch):
    p = ev.params({})
    with monkeypatch.context() as c:
        c.setattr(ev_board, "price_leg", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stop")))
        with pytest.raises(RuntimeError, match="stop"):
            ev._priced(None, p, time.time())
    assert not ev._FAIR and not ev._SCANNING
    assert len(ev._priced(None, p, time.time())[1]) == 2
    assert not ev._SCANNING


def test_a_background_scan_pacing_itself_cannot_hold_up_a_member(clean, monkeypatch):
    p = ev.params({})
    now, entered, go = time.time(), threading.Event(), threading.Event()
    price = ev_board.price_leg

    def stalled(*a, **kw):
        if getattr(ev._PACE, "fn", None):
            entered.set()
            assert go.wait(5)
        return price(*a, **kw)
    monkeypatch.setattr(ev_board, "price_leg", stalled)

    def delayed():
        ev._PACE.fn = lambda: None
        return ev._priced(None, p, now)
    with ThreadPoolExecutor(max_workers=2) as pool:
        bg = pool.submit(delayed)
        try:
            assert entered.wait(5)
            member = pool.submit(ev._priced, None, p, now + .2)
            assert len(member.result(2)[1]) == 2
        finally:
            go.set()
        assert bg.result(2)
    # The older pass may give its own caller its answer but cannot roll the shared clock back.
    assert ev._priced(None, p, now + 1, with_time=True)[2] == now + .2
    assert not ev._SCANNING
