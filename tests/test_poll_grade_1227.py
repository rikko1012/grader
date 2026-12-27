"""A confirmed poll may save a grade, but may never move its original eligibility boundary."""
import json

import pytest

import grade_every as ge
import workspace_listings as wl
import workspace_sports as ws
from tests.test_explicit_allocation_1227 import opened_index
from tests.test_grade_every_1223 import NOW, body, on  # noqa: F401


def setup_board(monkeypatch, sport="nfl", at=NOW, age=0, stop=225):
    rec, cache, x = opened_index(monkeypatch)
    rec["sport"] = sport
    rec["player"]["id"] = x["pid"] = sport + ":p1"
    wire = body(rec, sport=sport)
    cache.update(at=at-age, body=wire, gen=2, as_of=None, etags={"primary":"p","view":"v"}, ua=ws.units_all.key())
    monkeypatch.setattr(ws, "_SNAP", {sport: cache})
    monkeypatch.setattr(ws, "_feeds", lambda *args: cache["feeds"])
    monkeypatch.setattr(wl, "LIVE", {sport: dict(tag="i", gen=2, at=at, full_at=at, hold=at+100,
                                                limit=at+400, stop=at+stop, omit=set(), payouts={}, again={})})
    monkeypatch.setattr(ge.time, "time", lambda: at)
    monkeypatch.setattr(wl, "skip_on", lambda: True)

    def poll(offset, view=ws._NOT_MODIFIED):
        monkeypatch.setattr(ge.time, "time", lambda: at+offset)
        monkeypatch.setattr(ws, "call", lambda srv, path, query, **kw:
                            (ws._NOT_MODIFIED if query["part"] == "primary" else view, None))
        assert ws._build(None, sport)[0] == 200
        assert cache["at"] == at+offset

    def answer():
        return ge.board_body(sport, wire, wait=True)
    return answer, cache, poll


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_unchanged_worker_and_inventory_reads_keep_one_grade_but_not_a_new_clock(monkeypatch, sport):
    answer, cache, poll = setup_board(monkeypatch, sport)
    first = answer()
    mark = ge.mark(sport)
    assert mark and json.loads(first)["records"][0]["scout"].get("stake_basis") == "board"
    for second in (1, 7, 30):
        poll(second)
        assert answer() is first and ge.mark(sport) == mark
        wl.LIVE[sport] = wl._again(wl.LIVE[sport], 2, "i", NOW+second)
        assert answer() is first and ge.mark(sport) == mark
    monkeypatch.setattr(ge.time, "time", lambda: NOW+119.999)
    assert ge.mark(sport) == mark
    monkeypatch.setattr(ge.time, "time", lambda: NOW+120)
    assert ge.mark(sport) is None


@pytest.mark.parametrize("changed", ["at", "missing_view", "earlier", "future", "index", "payouts", "omit", "again", "price_due", "gen", "feed"])
def test_other_changes_do_not_reuse_proof(monkeypatch, changed):
    answer, cache, poll = setup_board(monkeypatch)
    answer()
    assert ge.mark("nfl")
    poll(1, None if changed == "missing_view" else ws._NOT_MODIFIED)
    if changed in ("at", "earlier", "future"):
        cache["at"] = NOW + {"at": .5, "earlier": -1, "future": 2}[changed]
    elif changed == "index":
        cache["index"] = {}
    elif changed in ("payouts", "omit", "again"):
        wl.LIVE["nfl"][changed] = {("underdog", "o2"): NOW+1}
    elif changed == "price_due":
        cache["price_due"] = NOW+1
    elif changed == "gen":
        cache["gen"] += 1
    elif changed == "feed":
        cache["feeds"]["underdog"]["state"] = "stale"
    assert ge.mark("nfl") is None


def test_stale_denial_is_reconsidered_after_poll(monkeypatch):
    answer, cache, poll = setup_board(monkeypatch, age=121)
    assert not json.loads(answer())["records"][0]["scout"].get("stake_basis")
    poll(1)
    assert ge.mark("nfl") is None
    assert json.loads(answer())["records"][0]["scout"]["stake_basis"] == "board"


@pytest.mark.parametrize("case", ["midnight", "stop", "expired"])
def test_old_deadline_still_stands(monkeypatch, case):
    at = (NOW // 86400 + 1)*86400 - 1 if case == "midnight" else NOW
    answer, cache, poll = setup_board(monkeypatch, at=at, stop=1 if case == "stop" else 225)
    if case == "expired":
        cache["price_due"] = at+1
    answer()
    assert ge.mark("nfl")
    poll(1)
    assert ge.mark("nfl") is None

def test_a_private_earlier_deadline_still_expires_after_confirmations(monkeypatch):
    answer, cache, poll = setup_board(monkeypatch)
    cache["index"][("underdog", "o2")]["expires_at"] = NOW+5
    sc = json.loads(answer())["records"][0]["scout"]
    assert sc["stake_until"] == NOW+5
    mark = ge.mark("nfl")
    poll(1)
    assert mark and ge.mark("nfl") == mark
    poll(5)
    assert ge.mark("nfl") is None
    assert not json.loads(answer())["records"][0]["scout"].get("stake_basis")


def test_a_confirmed_read_never_hides_recovery_of_the_private_offer(monkeypatch):
    answer, cache, poll = setup_board(monkeypatch)
    original = cache["index"]
    cache["index"] = {}
    assert not json.loads(answer())["records"][0]["scout"].get("stake_basis")
    cache["index"] = original
    poll(1)
    assert ge.mark("nfl") is None
    assert json.loads(answer())["records"][0]["scout"]["stake_basis"] == "board"


@pytest.mark.parametrize("update", ["backward", "late", "early", "changed_clock"])
def test_inventory_clock_without_exact_poll_is_not_a_confirmation(monkeypatch, update):
    answer, cache, poll = setup_board(monkeypatch)
    answer()
    assert ge.mark("nfl")
    poll(1)
    view = wl.LIVE["nfl"]
    if update == "changed_clock":
        view["at"] += .25
    elif update == "backward":
        view["at"] -= 1
    elif update == "early":
        view["stop"] = NOW+1
    else:
        view["at"] = NOW+2
    assert ge.mark("nfl") is None


def test_changing_only_an_inventory_deadline_cannot_preserve_old_grades(monkeypatch):
    answer, _, poll = setup_board(monkeypatch)
    answer()
    mark = ge.mark("nfl")
    poll(2)
    assert mark and ge.mark("nfl") == mark
    wl.LIVE["nfl"]["stop"] += 90  # No matching inventory confirmation.
    assert ge.mark("nfl") is None


def test_full_view_reset_between_two_confirmations_is_not_a_continuous_read(monkeypatch):
    answer, _, poll = setup_board(monkeypatch)
    answer()
    mark = ge.mark("nfl")
    poll(2)
    assert mark and ge.mark("nfl") == mark
    poll(3, None)  # Primary unchanged, no confirmation of the view.
    poll(4)
    assert ge.mark("nfl") is None
    assert json.loads(answer())["records"][0]["scout"]["stake_basis"] == "board"
    assert ge.mark("nfl") != mark


def test_both_reads_confirmed_do_not_extend_a_previous_offer_clock(monkeypatch):
    answer, cache, poll = setup_board(monkeypatch, age=116)
    answer()
    mark = ge.mark("nfl")
    assert mark
    for offset in (1, 2, 3):
        poll(offset)
        wl.LIVE["nfl"] = wl._again(wl.LIVE["nfl"], 2, "i", NOW+offset)
        assert ge.mark("nfl") == mark
    poll(4)
    assert ge.mark("nfl") is None
    assert json.loads(answer())["records"][0]["scout"]["stake_basis"] == "board"
    assert ge.mark("nfl") != mark


@pytest.mark.parametrize("deadline", ["start_utc", "lock_utc", "seen_at", "expires_at", "market", "upcoming"])
def test_poll_never_keeps_a_grade_past_another_rows_deadline(monkeypatch, deadline):
    from datetime import datetime, timezone
    from tests.test_explicit_allocation_1227 import quote
    _, cache, poll = setup_board(monkeypatch)
    current = json.loads(cache["body"])["records"][0]
    other = quote("nfl", n=8)
    stamp = datetime.fromtimestamp(NOW+5, timezone.utc).isoformat()
    if deadline in ("start_utc", "lock_utc"):
        other["event"][deadline] = stamp
    elif deadline == "market":
        other["market_chance"] = {"p_over": .52, "p_under": .48, "seen_at": NOW-30, "expires_at": stamp}
    elif deadline == "upcoming":
        other["offer"]["seen_at"] = stamp
    elif deadline == "seen_at":
        other["offer"]["seen_at"] = NOW + 5 - ws.STALE_S
    else:
        other["offer"]["expires_at"] = stamp
    wire = body(current, other, sport="nfl")
    ge.board_body("nfl", wire, wait=True)
    mark = ge.mark("nfl")
    poll(1)
    assert mark and ge.mark("nfl") == mark
    poll(5)
    assert ge.mark("nfl") is None


def test_poll_during_grading_cannot_cache_a_mixed_read(monkeypatch):
    answer, _, poll = setup_board(monkeypatch)
    original, steps = ge.view, []

    def change(*args, **kwargs):
        if not steps:
            poll(.25)
        steps.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(ge, "view", change)
    assert not json.loads(answer())["records"][0]["scout"].get("stake_basis")
    assert ge.mark("nfl") is None
    poll(3)
    assert json.loads(answer())["records"][0]["scout"]["stake_basis"] == "board"


def test_early_forecast_time_is_rechecked_after_confirmed_read(monkeypatch):
    from datetime import datetime, timezone
    _, cache, poll = setup_board(monkeypatch)
    r = json.loads(cache["body"])["records"][0]
    r["scout"]["forecast_at"] = datetime.fromtimestamp(NOW+2, timezone.utc).isoformat()
    wire = body(r, sport="nfl")
    assert not json.loads(ge.board_body("nfl", wire, wait=True))["records"][0]["scout"].get("stake_basis")
    poll(3)
    assert ge.mark("nfl") is None
    assert json.loads(ge.board_body("nfl", wire, wait=True))["records"][0]["scout"]["stake_basis"] == "board"
