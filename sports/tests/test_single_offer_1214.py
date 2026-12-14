"""An offered-side trial cannot supply a fictitious opposite quote or release."""

import copy
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from forecast_feedback import event_clock, opportunity as op, single_offer as single
from forecast_feedback.workload_evidence import response
from scripts.opportunity_report import evaluate
from sports import expansion_offers as offers, opportunity_expansion as exp
from sports.new_sports import forecast, settle, store, workload, workload_recovery
from sports.tests import test_workload_1214 as fixtures
from sports.tests.test_expansion_offers import ud_soccer, NOW
from sports.tests.test_opportunity_expansion_1214 import example

T = fixtures.BASE


def source(sport="cbb", side="over", multiplier=1.12):
    f, history = fixtures.data(sport)
    event = sport + ":" + event_clock.SOURCES[sport] + ":777"
    f["identity"]["event_id"] = event
    f.update(
        version=forecast.VERSION,
        artifact_sha256=forecast.ARTIFACT_SHA256,
        evidence="prospective",
        inputs_hash="hash-a",
        shadow={"clock": "wall", "title_id": 3},
        platform="underdog",
        event_id=event,
    )
    q = f["quote"]
    q.update(
        offer_id=f["offer_id"],
        stat=f["market"],
        scope=f["period"],
        line=f["line"],
        platform=f["platform"],
        sides={side: {"multiplier": multiplier}},
    )
    return f, history


def test_plan_and_freshness():
    raw = (Path(__file__).resolve().parents[2] / "gradecore" / "one_side_1214.json").read_text(encoding="utf-8")
    doc = json.loads(raw)
    assert hashlib.sha256(raw.encode()).hexdigest() == single.PROTOCOL
    assert doc["parent"] == op.PROTOCOL and doc["registered"] == single.REGISTERED
    assert set(doc["sports"]) == set(single.SPORTS)
    f, history = source()
    for key, value in [
        ("line", 8.5),
        ("scope", "half"),
        ("offer_id", "wrong"),
        ("stat", "rebounds"),
        ("variant", "demon"),
        ("platform", "prizepicks"),
        ("promotional", True),
        ("fresh", False),
    ]:
        q = dict(f["quote"], **{key: value})
        assert workload.prediction(dict(f, quote=q), history, 3, single=True) is None
    earlier = op.iso(op.ts(single.REGISTERED) - 1)
    assert not workload.prediction(dict(f, forecast_at=earlier), history, 3, single=True)
    assert not workload.prediction(dict(f, quote_known_at=op.iso(T + 1)), history, 3, single=True)
    assert not workload.prediction(dict(f, quote_known_at=op.iso(T - 1801)), history, 3, single=True)


@pytest.mark.parametrize("sport", sorted(fixtures.STATS))
@pytest.mark.parametrize("side", ["under", "over"])
def test_all_series_leave_primary_alone(sport, side):
    f, history = source(sport, side)
    before = copy.deepcopy(f)
    assert not workload.prediction(f, history, 3)
    row = workload.prediction(f, history, 3, single=True)
    assert single.valid(row) and row["sides_offered"] == [side]
    assert row["side_multiplier"] == 1.12 and row["candidate"] is not None
    assert "stake" not in row and "probability" not in row and before == f
    f["quote"]["sides"] = {"over": {}, "under": {}}
    assert not workload.prediction(f, history, 3, single=True)
    assert workload.prediction(f, history, 3)["sides_offered"] == ["over", "under"]


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), 0, -1, True, ""])
def test_reject_malformed_terms(bad):
    f, history = source(multiplier=bad)
    assert not workload.prediction(f, history, 3, single=True)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_exact_expansion_join_with_and_without_price(sport):
    o, f, facts, game = example(sport)
    o.update(
        platform="underdog",
        variant="balanced",
        single_checked=True,
        observed_at=op.iso(T - 6),
        sides={"under": {"multiplier": None}},
        start=fixtures.KICK,
    )
    f.update(platform="underdog", side="under", made_at=op.iso(T - 5), start=o["start"])
    game["start"] = fixtures.KICK
    doc = {"forecasts": {exp.forecasts.offer_key(o): f}}
    research = {exp.research.key(o): facts}
    matches = {(game["competition"], game["event_id"]): game}
    assert not exp._join(sport, o, doc, research, matches, T)
    assert exp._join(sport, o, doc, research, matches, T, single=True)
    assert not exp._join(sport, o, doc, research, matches, T + 295, single=True)
    assert not exp._join(sport, dict(o, single_checked=False), doc, research, matches, T, single=True)
    row = exp._row(sport, o, f, game, exp.version(sport), T, op.skip("thin"), single=True)
    assert single.valid(row) and row["side_multiplier"] is None and op._deadline(row) == T + 294
    f["side"] = "over"
    assert not exp._join(sport, o, doc, research, matches, T, single=True)


def test_true_raw_soccer_options_and_revision():
    data = ud_soccer()
    original = offers.underdog_soccer(data, NOW)[0]
    assert original["single_checked"] is True and original["sides"] == {"over": {"multiplier": 0.86}}
    line = data["over_under_lines"][0]
    line["over_under"]["boost"] = {"active": True}
    boosted = offers.underdog_soccer(data, NOW)[0]
    assert "single_checked" not in boosted and original["revision"] == boosted["revision"]
    del line["over_under"]["boost"]
    line["options"][0]["payout_multiplier"] = "bad"
    assert "single_checked" not in offers.underdog_soccer(data, NOW)[0]
    line["options"][0].pop("payout_multiplier")
    assert offers.underdog_soccer(data, NOW)[0]["single_checked"]
    line["options"] *= 2
    assert "single_checked" not in offers.underdog_soccer(data, NOW)[0]


@pytest.mark.parametrize("side", ["under", "over"])
@pytest.mark.parametrize("actual", [10.0, 9.5, 7.0])
def test_reconciliation_and_clock_without_any_primary_rows(tmp_path, monkeypatch, side, actual):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    f, history = source(side=side)
    store.append(tmp_path / "cbb" / "history.db", history)
    forecast.capture(tmp_path / forecast.DB_NAME, f, captured_at=op.iso(T + 1))
    run = lambda offset: workload_recovery.recover(tmp_path, clock=lambda: T + offset, budget=5, single=True)
    monkeypatch.setenv("SCOUT_OPPORTUNITY_ONE_SIDE", "0")
    assert run(9) == {} and not (tmp_path / single.STORE).exists()
    monkeypatch.setenv("SCOUT_OPPORTUNITY_ONE_SIDE", "1")
    assert run(10)["capture"]["forecast"] == 1
    assert not run(20)["capture"]
    assert not (tmp_path / op.FILE).exists()
    assert response(tmp_path, "cbb", {})[1]["status"] == "no_capture"
    # NBA has its own native basis. The esports journal cannot see CBB observations.
    assert response(tmp_path, "nba", {"basis": "single"})[0] == 400
    assert response(tmp_path, "cs2", {"basis": "single"})[1]["status"] == "no_capture"
    event = dict(
        id=f["event_id"],
        sport="cbb",
        status="scheduled",
        source="espn",
        observed_at=op.iso(T + 30),
        start=f["start_at"],
    )
    monkeypatch.setattr(
        event_clock, "log_schedule", lambda folder, sp, events: real(folder, sp, events, clock=lambda: T + 35)
    )
    assert event_clock.record("schedule", tmp_path, "cbb", [event])["single"]["added"] == 1
    assert not (tmp_path / op.FILE).exists()
    path = tmp_path / settle.DB_NAME
    won = (actual > f["line"]) if side == "over" else (actual < f["line"])
    status = "push" if actual == f["line"] else ("win" if won else "loss")
    result = dict(
        settle_version=settle.VERSION,
        sport="cbb",
        platform=f["platform"],
        offer_id=f["offer_id"],
        line=f["line"],
        event_id=f["event_id"],
        player_id=f["player_id"],
        stat=f["market"],
        scope=f["period"],
        side=side,
        value=actual,
        status=status,
        settled_at=op.iso(T + 4000),
        outcome=1,
        revisions=[],
        reason=None,
        rule=None,
        shadow=dict(clock="wall", forecast_inputs_hash=f["inputs_hash"]),
    )
    settle.record(path, dict(result, side="under" if side == "over" else "over"))
    assert not run(4500)["results"].get("settled")
    settle.record(path, result)
    assert run(6800)["results"]["settled"] == 1
    code, p = response(tmp_path, "cbb", {"basis": "single"})
    assert code == 200
    report = evaluate([p], now=T + 7200)
    (g,) = report["groups"]
    assert not report["automatic_release"] and not g["projection_review"] and not g["probability_review"]
    assert g["played"] == 1 and g["offered_side"] == side and g["offered_wins"] == won
    assert g["offered_losses"] == (status == "loss") and g["pushes"] == (status == "push")
    assert g["actual_entry_roi"] is None
    with pytest.raises(ValueError, match="unexpected supplement"):
        evaluate([dict(p, basis="production")], now=T + 7200)
    with pytest.raises(ValueError, match="wrong supplement"):
        evaluate([dict(p, single_protocol="wrong")], now=T + 7200)
    p["rows"][0]["result"].pop("timing")
    (g,) = evaluate([p], now=T + 7200)["groups"]
    assert not g["played"] and g["timing_unconfirmed"] == 1 and g["mae"]["baseline"] is None
    with (
        closing(sqlite3.connect(tmp_path / single.STORE / op.FILE)) as con,
        pytest.raises(sqlite3.IntegrityError, match="immutable"),
    ):
        assert con.execute("SELECT count(*) FROM pairs").fetchone()[0] == 1
        con.execute("DELETE FROM pairs")


real = event_clock.log_schedule
