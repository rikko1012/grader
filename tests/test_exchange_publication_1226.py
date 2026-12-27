"""A withdrawn exchange quote is not a current member offer. Nothing else is excused."""
from copy import deepcopy

import pytest

import grade_every
import publication_watch as watch

NOW = 1798329188


def offer(rid="private-id", book="polymarket"):
    return dict(sport="nfl", player={"key": "private-player"},
                event={"start_utc": "2026-12-27T18:00:00Z", "status": "scheduled"},
                market={"stat": "rec", "period": "full_game"}, state={"kind": "ok"},
                offer={"platform": book, "offer_id": rid, "line": .5, "seen_at": "2026-12-26T23:22:17Z",
                       "over": {"offered": True}, "under": {"offered": False}},
                scout={"model_version": "sm-1", "forecast_at": "2026-12-26T17:42:33Z"},
                history={"l10": {"n": 7}})


def withdrawn(prior):
    row = deepcopy(prior)
    row["offer"]["over"]["offered"] = False
    row["offer"]["seen_at"] = "2026-12-26T23:40:43Z"
    row["scout"] = {}
    return row


def cycle(previous, *rows, at=NOW):
    return {"publication_watch": watch.advance(previous, rows, at), "built_at": at}


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_PUBLICATION_WATCH", "1")


@pytest.mark.parametrize("book", ["polymarket", "kalshi"])
def test_exact_offline_quote_departure_counted_not_a_dated_forecast_gap(book):
    prior = offer(book=book)
    closed = withdrawn(prior)
    assert not grade_every.empty(prior) and grade_every.empty(closed)
    first = cycle(None, prior, at=NOW-30)
    gap = cycle(first, closed)
    doc = watch.summary(gap)
    assert doc["unavailable_exchange"] == 1 and not doc["active"] and not doc["closed"]
    level, note, pending = watch.judge("nfl", {"publication": doc}, {}, NOW, "good", "", False, 540)
    assert level == "good" and not pending and "both sides unavailable 1" in note
    assert "private" not in repr(doc) + note
    assert not watch.summary(cycle(gap, prior, at=NOW+60))


@pytest.mark.parametrize("case", ["over", "under", "stale", "held", "missing", "unknown", "reference",
                                  "not_exchange", "missing_status", "disabled"])
def test_other_losses_remain_visible(monkeypatch, case):
    old = offer(book="underdog" if case == "not_exchange" else "polymarket")
    current = withdrawn(old)
    if case in ("over", "under"):
        current["offer"][case]["offered"] = True
    if case == "stale":
        current["state"]["kind"] = "stale"
    if case == "held":
        current["state"]["kind"] = "held"
    if case == "missing":
        del current["offer"]["under"]
    if case == "unknown":
        current["offer"]["under"]["offered"] = None
    if case == "reference":
        current["extra"] = {"reference_only": True}
    if case == "missing_status":
        del current["event"]["status"]
    if case == "disabled":
        monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    state = cycle(cycle(None, old, at=NOW-1), current)
    doc = watch.summary(state)
    assert doc["active"] == 1 and doc["losses"]["dated_forecast_only"] == 1
    assert "unavailable_exchange" not in doc
    assert watch.judge("nfl", {"publication": doc}, {}, NOW+59, "good", "", False, 540)[0] == "look"
    assert watch.judge("nfl", {"publication": doc}, {}, NOW+60, "good", "", False, 540)[0] == "wrong"


def test_real_gap_while_another_line_is_removed_and_retirement_never_marks_recovery():
    one, two = offer("first"), offer("second")
    first = cycle(None, one, two, at=NOW-1)
    active = deepcopy(two)
    active["history"] = {}
    gap = cycle(first, withdrawn(one), active)
    doc = watch.summary(gap)
    assert doc["unavailable_exchange"] == doc["active"] == doc["losses"]["history_only"] == 1
    left = watch.summary(cycle(gap, withdrawn(one), withdrawn(two), at=NOW+30))
    assert left["closed"] == [(NOW, NOW+30, 1, 1)] and left["unavailable_exchange"] == 2
    state = {}
    for dt in (50, 700):
        watch.judge("nfl", {"publication": dict(left, at=NOW+dt)}, state, NOW+dt, "good", "", False, 540)
    assert not state.get("coverage_recovered")
