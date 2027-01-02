"""Hot leagues share one renewal worker without changing feed cutoffs."""
import threading

import pytest

import league_ready as ready
import server
import workspace_newsports as wn
from tests.test_league_ready_1223 import site  # noqa: F401
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def boards(site, monkeypatch, limits):
    monkeypatch.setenv("SCOUT_LEAGUE_DUE_0102", "1")
    monkeypatch.setenv("SCOUT_LEAGUE_ROTATE_0102", "1")
    monkeypatch.setattr(ready, "_WAKE", threading.Event())
    for sport in ("cfb", "cbb", "nhl"):
        assert site["get"](sport)
    site["now"][0] += 60
    return site


def test_due_time_breaks_ties_without_suppressing_any_league(boards):
    ready._READY["nhl"]["snap_at"] -= 16
    ready._READY["cbb"]["snap_at"] -= 7
    assert boards["warm"]() == ["nhl", "cbb", "cfb"]


def test_explicit_interest_takes_priority_even_when_others_older(boards):
    ready._ASKED.pop("nhl")
    ready._READY["nhl"]["snap_at"] -= 16
    ready._READY["cbb"]["snap_at"] -= 7
    assert boards["warm"]() == ["cbb", "cfb", "nhl"]


def test_expiring_quotes_go_before_an_older_board(boards):
    ready._READY["nhl"]["until"] = boards["now"][0] + 1
    ready._READY["cbb"]["snap_at"] -= 7
    assert boards["warm"]() == ["nhl", "cbb", "cfb"]


def test_disable_retains_order(boards, monkeypatch):
    monkeypatch.setenv("SCOUT_LEAGUE_DUE_0102", "0")
    ready._READY["nhl"]["snap_at"] -= 16
    assert boards["warm"]() == ["cfb", "cbb", "nhl"]


def published(boards, sport):
    ready._YIELDED.add(sport)
    snap = wn._SNAP[sport]
    snap.update(at=boards["now"][0] - 25, built_at=boards["now"][0] - 26)
    return snap


@pytest.mark.parametrize("sport", ["cfb", "cbb", "nhl"])
def test_an_identical_publication_after_a_yield_needs_no_second_wait(boards, sport, monkeypatch):
    s = published(boards, sport)
    previous = ready._READY[sport]
    before = previous["until"]
    waited = []
    monkeypatch.setattr(ready, "_renewal", lambda *a: (waited.append(1), boards["now"][0] + 30))
    assert ready.refresh(server, sport, boards["make"], lambda *_: s, scheduled=True, peers=True) is True
    assert not waited and boards["n"] == 3 and sport not in ready._YIELDED
    assert ready._READY[sport] is previous and previous["snap_at"] == s["at"]
    assert previous["until"] == before


@pytest.mark.parametrize("condition", ["no advance", "later poll", "retired", "new body", "hold", "price",
                                        "soft", "expiry", "other", "no yield", "partial"])
def test_will_still_wait_for_a_real_change_or_close_deadline(boards, condition):
    s = published(boards, "cfb")
    now = boards["now"][0]
    current = ready._READY["cfb"]
    if condition == "no advance":
        s["at"] = current["snap_at"] = now - 28
    elif condition == "later poll":
        s["at"] = now - ready.WARM_S
    elif condition == "retired":
        current["nhl_retired"] = True
    elif condition == "new body":
        s["body"] += b" "
    elif condition == "hold":
        s["hold_rev"] = 1
    elif condition == "price":
        s["price_due"] = now + 1
    elif condition == "soft":
        current["until"] = now + 1
    elif condition == "expiry":
        current["hard"] = now + 1
    elif condition == "other":
        s = dict(s)
    elif condition == "no yield":
        ready._YIELDED.clear()
    elif condition == "partial":
        s["quote_only"] = True
    assert not ready._renewed_while_waiting("cfb", s, now)


def test_same_snapshot_still_rebuilds_on_source_change(boards):
    snap = published(boards, "cfb")
    boards["inputs"] = (("new",), (), None, None, ())
    assert ready.refresh(server, "cfb", boards["make"], lambda *_: snap, scheduled=True, peers=True) is True
    assert boards["n"] == 4
