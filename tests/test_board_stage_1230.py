"""A real board timeout has an observable stage, no offer data or user identifiers."""
import threading

import pytest

import board_handoff as bh
import league_ready as lr
import workspace_ready as wr
from tests.test_league_ready_1223 import site, text  # noqa: F401
from tests.test_nhl_repair_1229 import held  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(bh, "_RETRIES", {})
    monkeypatch.setattr(bh, "_WAITING_FOR", {})
    monkeypatch.setattr(wr, "_RUNNING", {})
    monkeypatch.setattr(wr, "_PANELS", {})


def test_sample_at_refusal_has_no_private_content_and_does_not_leak_to_next_run():
    flight = wr._RUNNING["nba"] = threading.Event()
    with wr.reporting(flight, "snapshot"):
        wr.phase("listing")
        bh.note_retry("nba", bh.NotYet("offer withdrawn"))
        with wr.reporting(threading.Event(), "repair"):
            wr.phase("grades")
            assert flight.stage == "listing"
        wr.phase("comparison")
        bh.note_retry("nba", bh.NotYet())
    wr.phase("ignored")
    assert flight.stage == "comparison"
    flight.stage = "private text"
    bh.note_retry("nba", bh.NotYet())
    del wr._RUNNING["nba"]
    bh.note_retry("nba", bh.NotYet())
    before = bh.state()["board_waiting_for"]
    assert before == {"nba": {"listing": 1, "comparison": 1, "starting": 1, "no active pass": 1}}
    before["nba"].clear()
    assert bh.state()["board_waiting_for"]["nba"]["listing"] == 1


def test_panel_poll_clock_is_observation_only_and_out_of_order_reads_do_not_rewind_it():
    from types import SimpleNamespace
    wr._observe_panel("nba", None, 0)
    for now, p in [(2, "one"), (11, "one"), (8, "late"), (19, "two"), (20, "two")]:
        wr._observe_panel("nba", p, now)
    srv = SimpleNamespace(_board_stale=lambda k: 60)
    assert wr.state(srv)["panels"]["nba"] == {"changes": 2, "last_gap_s": 17}


@pytest.mark.parametrize("changed", [False, True])
def test_timeout_checks_the_actual_hockey_publication_not_the_housekeeping_event(held, monkeypatch, changed):
    s, old, body = held
    published, release = threading.Event(), threading.Event()
    import workspace_newsports as wn
    def stalled(*args):
        if changed:
            wn._SNAP["nhl"]["hold_rev"] += 1
        published.set()
        release.wait(5)
    monkeypatch.setattr(lr, "_first_page", stalled)
    try:
        if changed:
            with pytest.raises(bh.NotYet):
                s["get"]("nhl")
        else:
            assert text(s["get"]("nhl")) == body
        assert published.is_set() and lr._RUNS["nhl"].stage == "publication"
    finally:
        release.set()


@pytest.mark.parametrize("boards, sport", [(lr, "nhl"), (wr, "nba")])
@pytest.mark.parametrize("case", ["verified", "withdrawn", "replaced", "absent"])
def test_cold_timeout_never_extends_deadlines_or_uses_a_replaced_board(monkeypatch, boards, sport, case):
    entry = {"at": 120}
    monkeypatch.setattr(boards, "_READY", {})
    monkeypatch.setattr(boards, "_FAILED", {})
    monkeypatch.setattr(wr, "_TRIED", {})
    monkeypatch.setattr(wr, "_start", lambda *a, **kw: threading.Event())
    monkeypatch.setattr(lr, "_RUNS", {sport: threading.Event()})
    monkeypatch.setattr(bh, "on", lambda: True)
    monkeypatch.setattr(bh, "first", lambda *a: None)

    def wait(run):
        if case != "absent":
            boards._READY[sport] = entry
        raise bh.NotYet()

    def reject(*args):
        assert args[-2] is entry
        if case == "replaced":
            boards._READY[sport] = dict(entry)
        return "offer withdrawn" if case == "withdrawn" else None

    monkeypatch.setattr(bh, "wait_first", wait)
    monkeypatch.setattr(boards, "_why_not", reject)
    monkeypatch.setattr(wr, "WAITED", {})
    if case == "verified":
        assert boards._first(None, sport, None, 999999) is entry
    else:
        with pytest.raises(bh.NotYet):
            boards._first(None, sport, None, 999999)
