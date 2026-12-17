"""Exercise actual prospective receipts, reads, paired journal and worker timing."""

from contextlib import closing
import json
import sqlite3
import time

import pytest

from forecast_feedback import opportunity as op, event_clock, workload_evidence
from scripts import opportunity_report
from sports.new_sports import (
    counts_1 as model,
    counts_trial as trial,
    forecast,
    shadow,
    store,
    workload,
    settle,
    workload_recovery as retry,
)
from sports.tests.test_counts_1 import T, fixture, identifier


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-service")
    for k in (
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_OPPORTUNITY_VALORANT",
        "SCOUT_OPPORTUNITY_COD",
        "SCOUT_NS_COUNTS_TRIAL",
        "SCOUT_NS_COUNTS_VALORANT",
        "SCOUT_NS_COUNTS_COD",
    ):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")


def setup_offers(root, sp, clock="wall"):
    now = time.time()
    at = op.iso(now - 5)
    start = op.iso(now + 3600)
    pid = identifier(sp, 100)
    rows = fixture(sp)
    for r in rows:
        r.pop("_revision")
        r["start"] = op.iso(now - T + op.ts(r["start"]))
        r["observed_at"] = r["known_at"] = op.iso(now - T + op.ts(r["observed_at"]))
    store.append(root / sp / "history.db", rows)
    offers = []
    forecasts = {}
    for k in sorted(model.TRIALS[sp]):
        o = dict(
            sport=sp,
            platform="prizepicks",
            offer_id=f"{sp}-{k}",
            event_id="provider-event",
            player_id="provider-player",
            stat=k,
            scope="maps1_2",
            line=22.5,
            variant="standard",
            sides=["over", "under"],
            start=start,
            observed_at=op.iso(now - 20),
            revision=1,
        )
        proof = dict(
            resolved=True,
            sport=sp,
            source=model.SOURCE[sp],
            player_id=pid,
            event_id=identifier(sp, 999),
            checked_at=op.iso(now - 8),
            source_start=start,
            team_id="A",
            opponent_id="B",
            proof=dict(
                provider_event_id=o["event_id"],
                provider_player_id=o["player_id"],
                player_observed_at=o["observed_at"],
                event_observed_at=o["observed_at"],
            ),
        )
        title = 14 if sp == "cod" else None
        f = forecast.forecast(
            o, proof, [r for r in rows if r["player_id"] == pid][::-1], rows, forecast_at=at, title_id=title
        )
        assert f["status"] == "ok", (f["status"], f.get("detail"))
        f["shadow"] = dict(clock=clock, offer=o, title_id=title)
        assert forecast.capture(root / forecast.DB_NAME, f, captured_at=op.iso(now - 1)) == "inserted"
        offers.append(o)
        forecasts[k] = f
    path = root / sp / "offers.json"
    path.write_text(json.dumps(dict(sport=sp, built_at=at, offers=offers)))
    return forecasts


def pairs(root):
    with closing(op.reader(root)) as db:
        return [op.verified(*r)["forecasts"][0] for r in db.execute("SELECT body,receipt FROM pairs")]


@pytest.mark.parametrize("sp", ["valorant", "cod"])
def test_two_native_controls_per_sport_one_eligible_scan(tmp_path, sp, monkeypatch):
    controls = setup_offers(tmp_path, sp)
    scans = []
    original = trial._stream

    def instrument(*a, **kw):
        scans.append(a[1])
        return original(*a, **kw)

    monkeypatch.setattr(trial, "_stream", instrument)
    out = trial.capture(tmp_path, room=lambda: True)
    assert out and out[sp].get("saved", {}).get("forecast") == 2, out
    assert trial.capture(tmp_path, room=lambda: True) == {}
    assert scans == [sp]
    reports = pairs(tmp_path)
    assert len(reports) == 2
    for r in reports:
        control = controls[r["stat"]]
        ref = workload.reference(control)
        assert r["version"] == forecast.VERSION + "@" + forecast.ARTIFACT_SHA256
        assert r["candidate_version"] == trial.VERSION != workload.VERSION
        assert r["ref"] == op.digest([sp, ref]) and r["locator"] == dict(
            identity=list(ref), inputs=control["inputs_hash"]
        )
        assert r["candidate"] > 0 and r["baseline"] == control["projection"]
        assert r["revision"] == control["quote_hash"]
        assert not {"stake", "letter", "grade", "side", "slip_ok"} & set(r)
        assert op.ts(r["baseline_at"]) <= op.ts(r["issued"]) < op.ts(r["start"])

        facts = r["evidence"]["counts"]
        assert facts["as_of"] == control["forecast_at"] and facts["artifact"] == model.ARTIFACT_SHA
        assert op.ts(facts["known_through"]) <= op.ts(r["baseline_at"])
        assert op.ts(facts["index_ready"]) <= op.ts(facts["issued_at"]) <= op.ts(r["issued"])


def test_cancel_without_eligible_history_reads(tmp_path, monkeypatch):
    setup_offers(tmp_path, "valorant")
    setup_offers(tmp_path, "cod", clock="supplied")
    monkeypatch.setattr(trial, "_build", lambda *a: pytest.fail("ineligible scan"))
    assert trial.capture(tmp_path, room=lambda: False) == {}
    assert trial.capture(tmp_path, room=lambda: True, env={"SCOUT_NS_COUNTS_VALORANT": "0"}) == {}
    assert trial.capture(tmp_path, room=lambda: True, sports=["nhl"]) == {}
    path = tmp_path / "valorant" / "offers.json"
    data = json.loads(path.read_text())
    for o in data["offers"]:
        o.update(line=32.5)
    path.write_text(json.dumps(data))
    assert trial.capture(tmp_path, room=lambda: True) == {}
    assert not (tmp_path / op.FILE).exists()


def test_refuse_quote_change_during_scan(tmp_path, monkeypatch):
    setup_offers(tmp_path, "cod")
    original = trial._build

    def live_changes(*a, **kw):
        profile = original(*a, **kw)
        (tmp_path / "cod" / "offers.json").write_text("{}")
        return profile

    monkeypatch.setattr(trial, "_build", live_changes)
    result = trial.capture(tmp_path, room=lambda: True)
    assert result["cod"]["paired"] == 0
    assert not (tmp_path / op.FILE).is_file() or not pairs(tmp_path)


def test_imported_mapping_is_ranked_only_after_delivery(tmp_path):
    f = setup_offers(tmp_path, "cod")["deaths"]
    cut = op.ts(f["forecast_at"])
    with closing(sqlite3.connect(tmp_path / "cod" / "history.db")) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS import_availability(revision TEXT PRIMARY KEY,imported_at TEXT)"
        )
        _, sp, p, e, sc, start, _, raw = db.execute("SELECT * FROM observations LIMIT 1").fetchone()
        db.execute(
            "INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)",
            ("late", sp, p, e, sc, start, op.iso(cut - 3), raw),
        )
        db.execute(
            "INSERT INTO import_availability(revision,imported_at) VALUES(?,?)", ("late", op.iso(cut + 30))
        )

        def revisions(when):
            return {
                r["_revision"] for r in trial._stream(db, sp, when, [p], time.monotonic() + 5, lambda: True)
            }

        assert "late" not in revisions(cut)
        assert "late" in revisions(cut + 40)


def test_worker_integration_and_wall_only(tmp_path, monkeypatch):
    env = {shadow.ENV_FLAG: "1", "SCOUT_MODEL_SIDE_RECORD": "0", "SCOUT_RESULT_INVENTORY": "0"}

    def capture(*a, **kw):
        assert 0 < kw["budget"] <= 16 and kw["room"]()
        return {"called": True}

    monkeypatch.setattr(trial, "capture", capture)

    def run(**kw):
        return shadow.run(tmp_path, env=env, sports=["valorant"], rss=lambda: 32, budget_s=20, **kw)

    assert run()["counts_trial"] == {"called": True}
    assert "counts_trial" not in run(now=op.now())
    env["SCOUT_NS_COUNTS_VALORANT"] = "0"
    assert "counts_trial" not in run()


@pytest.mark.parametrize("sp", ["valorant", "cod"])
def test_actual_settlement_links_and_corrects_in_existing_report(tmp_path, sp):
    controls = setup_offers(tmp_path, sp)
    assert trial.capture(tmp_path, room=lambda: True)[sp]["saved"]["forecast"] == 2
    f = controls["deaths"]
    at = op.ts(f["forecast_at"])
    evidence = dict(
        sport=sp,
        source=model.SOURCE[sp],
        id=f["event_id"],
        start=f["start_at"],
        status="scheduled",
        observed_at=op.iso(at + 200),
    )
    assert event_clock.log_schedule(tmp_path, sp, [evidence], clock=lambda: at + 210) == 1
    receipt = dict(
        settle_version=settle.VERSION,
        sport=sp,
        platform=f["platform"],
        offer_id=f["offer_id"],
        line=f["line"],
        event_id=f["event_id"],
        player_id=f["player_id"],
        stat=f["market"],
        scope=f["period"],
        side="over",
        value=29,
        status="win",
        settled_at=op.iso(at + 4500),
        outcome=1,
        revisions=[],
        reason=None,
        rule=None,
        shadow=dict(clock="wall", forecast_inputs_hash=f["inputs_hash"]),
    )
    settle.record(tmp_path / settle.DB_NAME, receipt)
    assert retry.recover(tmp_path, budget=4, clock=lambda: at + 4600)["results"]["settled"] == 1
    settle.record(tmp_path / settle.DB_NAME, dict(receipt, value=25, settled_at=op.iso(at + 5000)))
    assert retry.recover(tmp_path, budget=4, clock=lambda: at + 7000)["results"]["corrected"] == 1
    status, page = workload_evidence.response(tmp_path, sp, {"basis": "production"})
    assert status == 200
    report = opportunity_report.evaluate([page], now=at + 7100)
    assert report["automatic_release"] is False
    (row,) = [
        r for r in report["groups"] if r["candidate_version"] == trial.VERSION and r["stat"] == "deaths"
    ]
    assert row["verified_matched"]["decisions"] == 1
    (pair,) = [
        r for r in pairs(tmp_path) if r["candidate_version"] == trial.VERSION and r["stat"] == "deaths"
    ]
    assert row["verified_matched"]["mae"]["candidate"] == pytest.approx(abs(pair["candidate"] - 25))


def test_defer_whole_sport_on_archive_overlap(tmp_path, monkeypatch):
    setup_offers(tmp_path, "valorant")
    monkeypatch.setattr(trial.source_archive, "_relevant", lambda *a: [{"segment": 1}])
    assert trial.capture(tmp_path, room=lambda: True) == {"valorant": {"error": "ArchiveOverlap"}}
    assert not (tmp_path / op.FILE).exists()


def test_windows_same_tick_preserves_real_issue_and_fails_closed(monkeypatch):
    # Actual Windows tick 1797519653.6675515 produces two adjacent stamps.
    early = "2026-12-17T15:00:53.667551+00:00"
    later = "2026-12-17T15:00:53.683176+00:00"
    index = {"ready_at": "2026-12-17T15:00:53.667552+00:00"}
    end = time.monotonic() + 5
    seen = []
    monkeypatch.setattr(trial.time, "sleep", lambda seconds: seen.append(seconds))
    stamps = iter((early, later))
    monkeypatch.setattr(op, "now", lambda: next(stamps))
    monkeypatch.setattr(trial.time, "time", lambda: op.ts(later))
    assert trial._issue_time(index, end, lambda: True) == later
    assert seen == [0.016]
    assert index["ready_at"].endswith("667552+00:00")
    monkeypatch.setattr(op, "now", lambda: early)
    with pytest.raises(TimeoutError, match="stalled"):
        trial._issue_time(index, end, lambda: True)
    with pytest.raises(TimeoutError, match="resource"):
        trial._issue_time(index, time.monotonic(), lambda: True)
    with pytest.raises(TimeoutError, match="reversed"):
        trial._issue_time({"ready_at": later}, end, lambda: True)
    assert seen == [0.016, 0.016]


def test_float_tick_rounds_ahead_of_current_wall_clock(monkeypatch):
    rounded = "2026-12-17T15:01:36.881874+00:00"
    raw = 1797519696.8818738
    assert op.ts(rounded) > raw
    index = {"ready_at": rounded}
    seen = []
    monkeypatch.setattr(trial.time, "sleep", lambda seconds: seen.append(seconds))
    monkeypatch.setattr(op, "now", lambda: rounded)
    stamps = iter((raw, raw + 0.016))
    monkeypatch.setattr(trial.time, "time", lambda: next(stamps))
    assert trial._issue_time(index, time.monotonic() + 5, lambda: True) == rounded
    monkeypatch.setattr(trial.time, "time", lambda: raw)
    with pytest.raises(TimeoutError, match="stalled"):
        trial._issue_time(index, time.monotonic() + 5, lambda: True)
    assert seen == [0.016, 0.016]


def test_archive_manifest_and_count_rows_share_one_read_snapshot(tmp_path, monkeypatch):
    """A newer revision arriving during the window check belongs to the next read."""
    f = setup_offers(tmp_path, "cod")["deaths"]
    path = tmp_path / "cod" / "history.db"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        before = db.execute("SELECT COUNT(*) FROM observations").fetchone()[0]

    original = trial.source_archive._relevant
    inspected = []

    def concurrent_arrival(con, *args):
        assert con.in_transaction and con.execute("PRAGMA query_only").fetchone()[0]
        assert con.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == before
        result = original(con, *args)
        with closing(sqlite3.connect(path, timeout=1)) as other:
            other.execute("INSERT INTO observations SELECT ?,sport,player,event,scope,start,observed,payload "
                          "FROM observations LIMIT 1", ("after-check",))
            other.commit()
        return result

    def observe(sp, at, population, players, older, budget_s):
        inspected.extend(r["_revision"] for r in population)
        inspected.extend(r["_revision"] for r in older)
        return {}

    monkeypatch.setattr(trial.source_archive, "_relevant", concurrent_arrival)
    monkeypatch.setattr(trial.model, "build_index", observe)
    trial._build(tmp_path, "cod", [f], time.monotonic() + 8, lambda: True)
    assert inspected and "after-check" not in inspected
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == before + 1
        fresh = trial._stream(db, "cod", op.ts(f["forecast_at"]), [f["player_id"]],
                              time.monotonic() + 8, lambda: True)
        assert "after-check" in {r["_revision"] for r in fresh}
