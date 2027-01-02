"""The ready-slip scan reads and prices the boards once for all its entries, and ends when nobody can use its answer (2027-01-02)."""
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
    new = auto.ev_part(server, NBA)
    once = dict(n)
    monkeypatch.setenv("SCOUT_AUTO_ONE_READ_0102", "0")
    old = auto.ev_part(server, NBA)
    entries = len(auto._ev_entries())
    assert once == {"read": 1, "price": 1} and n["price"] - 1 == entries and n["read"] - 1 == entries
    assert any(e["slips"] for e in new["entries"]) and plain(new) == plain(old)
    assert {k: v for k, v in new.items() if k != "entries"} == {k: v for k, v in old.items() if k != "entries"}


def test_the_reading_is_this_scans_only_and_is_renewed_after_a_first_change(board):
    server, n = board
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


@pytest.mark.parametrize("why", ["changed", "late"])
def test_a_scan_ends_when_its_answer_is_of_no_use(board, monkeypatch, why):
    server, _ = board
    done = []
    real = auto._entry_slips
    monkeypatch.setattr(auto, "_entry_slips", lambda *a: done.append(1) or real(*a))
    if why == "late":
        monkeypatch.setattr(auto, "MEMBER_SCAN_S", -1)
        monkeypatch.setattr(auto, "_revision", lambda *a: 1)
    else:
        monkeypatch.setattr(auto, "_revision", lambda *a: len(done))      # every entry finds new inputs
    assert auto._build_part(server, ("ev", ("nba",))) is None
    assert len(done) <= 3 and getattr(auto._SCAN, "go_on", None) is None and not auto._PARTS


def test_the_page_and_the_scan_agree_on_the_wait():
    assert auto.MEMBER_SCAN_S < 30 < auto.SERVE_MAX_S and we.PIN_S <= auto.SERVE_MAX_S
