"""A complete live capture can outlast an individual join inside a fresh NHL snapshot."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import json
import sqlite3

import pytest

from sports.new_sports import forecast, member, member_research, nhl_refresh, store
from sports.tests.test_nhl_pending_form_1226 import NOW, UD, at, facts
from sports.tests.test_nhl_refresh_1228 import ENV, capture, live, worker


def pending_worker(root, monkeypatch):
    current, receipt, events, players, boxes = facts()
    sibling = dict(current, offer_id="b", revision="b"*64, label="Shots on Goal", stat="shots_on_goal")
    capture(root, [current, sibling], -2)
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp() - 12)
    monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
    store.append(root / "nhl/history.db", boxes)
    with closing(sqlite3.connect(root / forecast.DB_NAME)) as db, db:
        db.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",
                   ("receipt", json.dumps(receipt), "nhl", UD, "a", forecast.VERSION, "ok", at(-115)))
    report = member.run(root, now=NOW, env=ENV, sports=["nhl"])
    counts = report["sports"]["nhl"]["counts"]
    assert counts["nhl_pending_logs"] == 1 and counts["nhl_verified_game_logs"] >= 1
    original = member.read_snapshot(root, "nhl", NOW)
    pending, = [row for row in original["rows"] if row["offer"]["offer_id"] == "a"]
    assert pending["quote"]["missing_reason"] == "refresh_pending"
    return current, sibling, pending


def test_twice_repriced_pending_uses_only_the_same_workers_completed_games(tmp_path, monkeypatch):
    import workspace_newsports as web
    offer, sibling, original = pending_worker(tmp_path, monkeypatch)
    before = deepcopy(original)
    moved = dict(offer, revision="e"*64, line=2.5)
    capture(tmp_path, [moved], 40)
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: pytest.fail("history database opened by quote reader"))
    for switch in ("SCOUT_QUOTE_HISTORY", nhl_refresh.SWITCH):
        assert "research_log" not in live(tmp_path, 41, **{switch: "0"})["rows"][0]
    current = live(tmp_path, 41)
    row, = current["rows"]
    assert current["counts"]["pending_history"] == current["counts"]["nhl_verified_history"] == 1
    assert current["analysis_at"] == at(0) and current["built_at"] == at(40)
    assert row["offer"] == dict(moved, observed_at=at(40))
    assert row["research_log"] == before["research_log"] and original == before
    assert set(row) == {"offer", "row_id", "quote", "no_forecast", "research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"
    public = web._bare_record(row, "nhl")
    assert public["history"]["l10"] == {"n": 1, "over": 0, "under": 1, "push": 0}
    assert public["research_only"] and not public["slip_ok"]
    assert all(public["scout"][k] is None for k in ("projection", "grade", "side", "units", "p_side"))
    # This time the generic quote history pass already supplied one log.
    capture(tmp_path, [moved, dict(sibling, revision="c"*64, line=2.5)], 60)
    mixed = live(tmp_path, 61)
    assert mixed["counts"]["pending_history"] == 2
    assert mixed["counts"]["nhl_verified_history"] == 1
    assert len(mixed["rows"]) == 2 and all("research_log" in r for r in mixed["rows"])


@pytest.mark.parametrize("change", ["repriced", "same"])
def test_independent_games_when_a_join_expires_before_the_snapshot(tmp_path, monkeypatch, change):
    if change == "same":
        monkeypatch.setattr(member, "FORECAST_MAX_AGE_S", 140)
    else:
        monkeypatch.setattr(member, "QUOTE_MAX_AGE_S", 150)
    offer, _ = worker(tmp_path, monkeypatch)
    old, = live(tmp_path, 0)["rows"]
    assert member._instant(old["join"]["expires_at"]) <= NOW + timedelta(seconds=30)
    if change == "repriced":
        offer = dict(offer, revision="e"*64, line=2.5)
    capture(tmp_path, [offer], 40)
    result = live(tmp_path, 41)
    row, = result["rows"]
    assert result["counts"]["nhl_verified_history"] == result["counts"]["pending_history"] == 1
    assert row["link"] == {k: old["identity"][k] for k in nhl_refresh.IDS}
    assert row["research_log"]["history_at"] == at(0)
    assert row["research_log"]["games"] == [[g["event_id"], g["start"], None, g["value"]] for g in old["history"]["games"]]
    assert row["quote"]["missing_reason"] == "refresh_pending" and "forecast" not in row
    assert "policy" not in row and "point" not in row["research_log"]


@pytest.mark.parametrize("fault", [
    "refusal", "worker_version", "new_generation", "missing_worker_row", "source_expired", "source_future",
    "duplicate", "games", "club", "link", "event", "role", "player", "period", "market", "locked",
    "revision_only", "price_only", "time", "wrong_provider", "broken_proof", "incomplete_inventory",
])
def test_fresh_worker_or_provider_refusal_always_wins(tmp_path, monkeypatch, fault):
    offer, _, _ = pending_worker(tmp_path, monkeypatch)
    original = deepcopy(member.read_snapshot(tmp_path, "nhl", NOW))
    pending, = [r for r in original["rows"] if r["offer"]["offer_id"] == "a"]
    current = dict(offer, revision="e"*64, line=2.5)
    if fault == "refusal":
        pending["quote"]["missing_reason"] = "forecast_not_ok"
    if fault == "worker_version":
        original["version"] = "archived"
    if fault == "new_generation":
        original["built_at"] = at(1)
    if fault == "missing_worker_row":
        original["rows"].remove(pending)
    if fault == "source_expired":
        original["source"]["last_success"] = at(-member.SOURCE_MAX_AGE_S + 50)
    if fault == "source_future":
        original["source"]["last_success"] = at(2)
    if fault == "duplicate":
        original["rows"].append(pending)
    if fault == "games":
        pending["research_log"]["games"][0][3] = 99
    if fault == "club":
        current["team"], current["opponent"] = offer["opponent"], offer["team"]
    if fault == "link":
        pending["link"] = {"player_id": "nhl:nhl:99"}
    if fault == "event":
        current["event_id"] = "nhl:underdog:999"
    if fault == "role":
        current["role"] = "C"
    if fault == "player":
        current["player_id"] = "nhl:underdog:bb000011-04c9-11c7-ab34-131a6315a8bf"
    if fault == "period":
        current["scope"] = "first_period"
    if fault == "market":
        current["stat"] = "points"
    if fault == "locked":
        original["rows"][0]["source_lock"] = at(90)
    if fault == "revision_only":
        current["line"] = offer["line"]
    if fault == "price_only":
        current["revision"] = offer["revision"]
    if fault == "time":
        current["start"] = at(7000)
    if fault == "wrong_provider":
        current["event_id"] = "nhl:prizepicks:45"
    if fault == "broken_proof":
        path = tmp_path / "nhl" / nhl_refresh.NAME
        path.write_bytes(path.read_bytes()[:-1])
    member.write(tmp_path / "nhl" / member.SNAPSHOT_NAME, original)
    capture(tmp_path, [current], 40, **({"inventory_rows": 2} if fault == "incomplete_inventory" else {}))
    result = live(tmp_path, 41)
    if fault == "incomplete_inventory":
        assert result == original
    else:
        row, = result["rows"]
        assert row["quote"]["missing_reason"] == "refresh_pending"
        assert not (set(row) & {"research_log", "link", "forecast", "policy"})
        if fault == "locked":
            assert row["source_lock"] == row["quote"]["expires_at"] == at(90)


def test_price_change_without_revision_does_not_pass_through_generic_restore(tmp_path, monkeypatch):
    offer, _ = worker(tmp_path, monkeypatch)
    capture(tmp_path, [dict(offer, line=2.5)], 25)
    row, = live(tmp_path, 26)["rows"]
    assert "research_log" not in row and "link" not in row and "forecast" not in row
