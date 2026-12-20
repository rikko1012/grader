"""The schedule-only recovery uses the new quote and a fresh prior-series calculation."""

import json
from datetime import timedelta

import pytest

from sports.new_sports import (
    current_quotes,
    forecast,
    identity,
    member,
    shadow,
    store,
    vlr_shift,
)
from sports.tests.test_vlr_refresh_1215 import (
    EARLY,
    EID,
    LATER,
    NOW,
    PID,
    catalog,
    games,
    inventory,
    offer,
    receipts,
)

AT = NOW + timedelta(minutes=2)


def previous(root):
    event, players = catalog(root)
    original = offer()
    data = [r for n in range(6) for r in games(0, n)]
    pop = [r for p in range(1, 14) for n in range(6) for r in games(p, n)]
    proof = identity.resolve(original, [event], players, now=NOW.isoformat())
    forecast_row = forecast.forecast(original, proof, data, pop, forecast_at=NOW.isoformat())
    assert forecast_row["status"] == "ok"
    forecast_row["shadow"] = {"clock": "wall", "offer": {k: original.get(k) for k in shadow.OFFER_KEYS}}
    assert forecast.capture(root / forecast.DB_NAME, forecast_row, captured_at=NOW.isoformat()) == "inserted"
    return receipts(root)[0]


def prepare(root, monkeypatch, *, n=4):
    old = previous(root)
    inventory(root, [offer(AT, LATER)], AT)
    catalog(root, AT)
    monkeypatch.setattr(member, "source_success", lambda *_: AT.timestamp())
    # The new history is deliberately different from the old forecast.
    history = [r for i in range(n) for r in games(0, i)]
    for r in history:
        r["stats"]["kills"] = 19
    store.append(root / "valorant" / "history.db", history + games(0, 10, (1, 3)) + games(4, 11))
    return old


def build(root, **kwargs):
    raw = member.build(root, "valorant", now=AT, **kwargs)
    assert not raw["counts"].get("reschedule_research_unavailable"), raw["counts"]
    return raw


def test_price_never_crosses_the_schedule_change_and_no_reread(tmp_path, monkeypatch):
    from sports.tests.service_contract_1215 import web_record

    old = prepare(tmp_path, monkeypatch)
    doc = build(tmp_path)
    assert doc["counts"]["withheld_transient"] == doc["counts"]["reschedule_logs"] == 1
    assert doc["counts"]["rows_joined"] == 0 and doc["counts"]["reschedule_points"] == 1
    (row,) = doc["rows"]
    assert not {"identity", "link", "join", "policy", "forecast", "history"} & set(row)
    assert row["offer"]["revision"] == "second" and row["offer"]["start"] == LATER
    assert row["source_lock"] == row["research_log"]["schedule_difference"] == EARLY
    log = row["research_log"]
    assert (log["player_id"], log["event_id"]) == (PID, EID)
    assert [g[-1] for g in log["games"]] == [57] * 4
    assert log["point"]["n"] == 4
    assert old["projection"] != 57 and receipts(tmp_path) == [old]
    member.write(tmp_path / "valorant" / member.SNAPSHOT_NAME, doc)
    env = {member.SNAPSHOT_ENV: "1"}
    for offset in [0, 35]:
        now = AT + timedelta(seconds=offset)
        inventory(tmp_path, [offer(now, LATER)], now)
        (fresh,) = current_quotes.current(tmp_path, "valorant", env, now=now)["rows"]
        assert fresh["quote"]["missing_reason"] == "refresh_pending"
        record = web_record("valorant", fresh)
        assert record["point_estimate"]["projection"] == 57 and record["event"]["lock_utc"] == EARLY
        assert record["scout"]["validation"]["label"] == "No forecast"
        assert record["research_only"] and not record["slip_ok"]
        assert all(record["scout"][k] is None for k in ("projection", "p_over", "grade", "units", "side"))
    # An additional market change cannot inherit the point.
    at = AT + timedelta(seconds=40)
    inventory(tmp_path, [dict(offer(at, LATER), line=55.5, revision="other")], at)
    (changed,) = current_quotes.current(tmp_path, "valorant", env, now=at)["rows"]
    assert changed["source_lock"] == EARLY and "research_log" not in changed


def test_sparse_logs_never_manufacture_a_point_and_siblings_lock(tmp_path, monkeypatch):
    prepare(tmp_path, monkeypatch, n=2)
    sibling = dict(offer(AT, LATER), offer_id="missing", player_id="valorant:underdog:11", player="Absent")
    inventory(tmp_path, [sibling, offer(AT, LATER)], AT)
    doc = build(tmp_path)
    assert len(doc["rows"]) == 2 and all(r["source_lock"] == EARLY for r in doc["rows"])
    assert doc["counts"]["reschedule_points"] == 0
    logs = [row["research_log"] for row in doc["rows"] if row.get("research_log")]
    assert len(logs) == 1 and "point" not in logs[0] and len(logs[0]["games"]) == 2
    limited = build(tmp_path, max_rows=1)
    assert limited["rows"][0]["offer"]["offer_id"] == "missing"
    assert not limited["counts"].get("reschedule_logs")


@pytest.mark.parametrize(
    "change",
    [
        {"start": EARLY},
        {"start": "2026-12-16T20:00:01+00:00"},
        {"start": "2026-12-16T18:15:00+00:00"},
        {"stat": "deaths"},
        {"scope": "maps1_2"},
        {"player": "Other"},
        {"player_id": "valorant:underdog:201"},
        {"team": "RED"},
        {"opponent": "NEW"},
        {"event_id": "valorant:underdog:777"},
        {"revision": "first"},
        {"line": 43.5},
        {"sides": {"under": {"multiplier": 1.0}}},
        {"platform": "prizepicks"},
    ],
)
def test_no_recovery_on_any_other_change(tmp_path, change):
    old = previous(tmp_path)
    queue = []
    vlr_shift.stage(queue, "test", dict(offer(AT, LATER), **change), old, AT)
    assert not queue


@pytest.mark.parametrize(
    "case",
    [
        "roster",
        "time",
        "source",
        "different_player",
        "different_team",
        "scope",
        "identity",
        "disagreement",
        "short",
        "clock",
        "budget",
        "bytes",
        "switch",
        "bridge",
        "retracted",
        "earlier_lock",
    ],
)
def test_no_proof_no_release(tmp_path, monkeypatch, case):
    old = prepare(tmp_path, monkeypatch)
    event, players = catalog(tmp_path, AT)
    kwargs = {}
    if case == "roster":
        players.pop()
    if case == "time":
        event["start"] = LATER
    if case == "source":
        monkeypatch.setattr(member, "source_success", lambda *_: AT.timestamp() - 21601)
    if case == "different_player":
        players[0]["id"] = "valorant:vlr:888"
    if case == "different_team":
        event["teams"][0]["id"] = "alternate"
        for p in players[:5]:
            p["team_id"] = "alternate"
    if case == "scope":
        inventory(tmp_path, [dict(offer(AT, LATER), scope="maps1_2")], AT)
    if case == "identity":
        inventory(tmp_path, [dict(offer(AT, LATER), team_name="Other")], AT)
    if case == "disagreement":
        players[2]["name"] = "Player0"
    if case == "short":
        event["observed_at"] = (AT - timedelta(hours=7)).isoformat()
    if case == "clock":
        players[8]["observed_at"] = (AT + timedelta(minutes=1)).isoformat()
    if case == "budget":
        kwargs["budget_s"] = 0
    if case == "bytes":
        kwargs["max_bytes"] = 900
    if case == "switch":
        kwargs["env"] = {"SPORTS_VAL_RESCHEDULE_FORM": "0"}
    if case == "bridge":
        kwargs["env"] = {"SCOUT_NEWSPORT_CURRENT_QUOTES": "0"}
    if case == "retracted":
        event["status"] = "live"
    if case == "earlier_lock":
        queue = []
        vlr_shift.stage(queue, "test", offer(AT, LATER), old, identity.instant(EARLY))
        assert not queue
        return
    (tmp_path / "valorant" / "upcoming" / "880.json").write_text(json.dumps({"event": event, "players": players}))
    doc = build(tmp_path, **kwargs)
    assert not doc["rows"] and not doc["counts"].get("reschedule_logs")
