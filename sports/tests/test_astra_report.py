"""Private worker diagnostics on the bounded results ledger, with no external I/O."""

from contextlib import closing
import json
import sqlite3

import pytest

from sports.model import astra, dispersion


FLAGS = ("SPORTS_AUTO_PIPELINE", "SPORTS_GAMEDAY_DISPERSION", "SPORTS_MARKET_BIAS_LOG")


@pytest.fixture(autouse=True)
def disable_reporting(monkeypatch):
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)


def row(**changes):
    base = dict(model_version="sm-1", artifact_version="fit-A", calibration_version="cal-A",
                event_id="nba:g1", player_id="nba:p1", stat="points", platform="prizepicks",
                offer_id="o1", line=20, rule_version="r1", status="settled", outcome="over",
                actual=22, projection_mean=21.5, p_over=.48, p_under=.32, p_push=.2,
                forecast_at="2026-12-01T19:00:00Z", settled_at="2026-12-01T22:00:00Z")
    return {**base, **changes}


def ledger(*rows, league="nba", as_of="2026-12-01T23:00:00Z"):
    return dict(league=league, as_of=as_of, rows=list(rows))


def test_disabled_writes_nothing(tmp_path):
    root = tmp_path / "private"
    assert astra.flags_key() == "000"
    assert astra.record_ledger(root, "nba", ledger(row())) is None
    assert not root.exists()


@pytest.mark.parametrize("flags", ["100", "010", "001", "111"])
def test_reports_are_opt_in_per_flag(tmp_path, monkeypatch, flags):
    for name, value in zip(FLAGS, flags):
        monkeypatch.setenv(name, value)
    data = ledger(row(), row(model_version="mkt-kalshi", calibration_version=None))
    status = astra.record_ledger(tmp_path, "nba", data)
    assert (status["status"], status["rows_in"], status["rows_out"]) == ("ok", 2, 1)
    with closing(sqlite3.connect(tmp_path / "astra.sqlite")) as db:
        report = json.loads(db.execute("SELECT body FROM report WHERE league='nba'").fetchone()[0])
        assert db.execute("SELECT job_name,status FROM run_ledger").fetchall() == [("results:nba", "ok")]
    assert report["flags"] == flags
    assert report["ledger_rows"] == 2 and report["raw_forecasts"] == 1
    assert ("paired_dispersion" in report) == (flags[1] == "1")
    assert ("source_bias_at_target_line" in report) == (flags[2] == "1")
    assert report == astra.summarize("nba", data)


def test_market_aliases_are_independent_of_target_and_each_other(monkeypatch):
    monkeypatch.setenv(FLAGS[2], "1")
    feed = row(model_version="mkt-oddsapi:fanduel", artifact_version="mc-1:sha",
               projection_mean=None, calibration_version=None)
    report = astra.summarize("nba", ledger(
        feed, dict(feed, platform="underdog", offer_id="new-target"),
        dict(feed, forecast_at="2026-12-01T18:00:00Z", p_over=.32, p_under=.48),
        dict(feed, model_version="mkt-fanduel", p_over=.2, p_under=.6),
        dict(feed, model_version="mkt-kalshi", outcome="push", actual=20),
        dict(feed, model_version="mi-1"), dict(feed, model_version="mc-1"),
    ))
    assert report["raw_forecasts"] == 0
    assert not report["report"]["projection_error"]
    sources = report["source_bias_at_target_line"]
    assert set(sources) == {"oddsapi:fanduel", "fanduel", "kalshi"}
    assert sources["oddsapi:fanduel"]["n_settled"] == 1
    assert sources["oddsapi:fanduel"]["mean_midpoint_over"] == .6
    assert sources["fanduel"]["mean_midpoint_over"] == .25
    assert sources["kalshi"]["n_settled"] == 0
    assert all(not s["measured"] for s in sources.values())


def test_raw_and_dispersion_reports_keep_versions_and_denominators_separate(monkeypatch):
    monkeypatch.setenv(FLAGS[1], "1")
    report = astra.summarize("nba", ledger(
        row(), row(forecast_at="2026-12-01T18:30:00Z", p_over=.1, p_under=.7),
        row(player_id="nba:p2", outcome="push", actual=20),
        row(player_id="nba:p3", calibration_version="cal-B", outcome="under", actual=16,
            p_over=.24, p_under=.56),
        row(player_id="nba:p4", artifact_version="fit-B", projection_mean=None),
        row(player_id="nba:p5", model_version="sm-2"),
        row(player_id="nba:p6", status="void"),
    ))
    assert report["raw_forecasts"] == 4
    raw = {(r["config_hash"], r["calibration_version"]): r for r in report["report"]["probability_payout"]}
    assert set(raw) == {("fit-A", "cal-A"), ("fit-A", "cal-B"), ("fit-B", "cal-A")}
    a, b = raw["fit-A", "cal-A"], raw["fit-A", "cal-B"]
    assert (a["decided"], a["pushes"], a["hit_rate"], a["stated_mean"]) == (1, 1, 1, .6)
    assert b["by_side"]["under"]["stated_mean"] == .7
    paired = report["paired_dispersion"]["projection_error"]
    assert {r["config_hash"] for r in paired} == {"fit-A"}
    assert {(r["calibration_version"], r["model_version"], r["n_settled"]) for r in paired} == {
        (cv, mv, n) for cv, n in [("cal-A", 2), ("cal-B", 1)]
        for mv in ("sm-1", "sm-1+" + dispersion.DISPERSION_VERSION)
    }
    for key in ("report", "paired_dispersion"):
        for block in report[key]["probability_payout"]:
            assert all("units" not in part for part in (block, *block["by_side"].values()))


@pytest.mark.parametrize("probability", [
    (True, 0, 0), ("0.5", .5, 0), (None, .5, .5), (float("nan"), .5, .5),
    (.2, float("inf"), .8), (.4, .7, -.1), (.5, .5, .1), (0, 0, 1), (1, 0, 0), (0, .8, .2),
])
def test_invalid_probability_never_enters_either_report(monkeypatch, probability):
    for name in FLAGS:
        monkeypatch.setenv(name, "1")
    over, under, push = probability
    bad = row(p_over=over, p_under=under, p_push=push)
    report = astra.summarize("nba", ledger(bad, dict(bad, model_version="mkt-oddsapi:fanduel")))
    assert report["raw_forecasts"] == 0
    assert not report["report"]["probability_payout"]
    assert not report["paired_dispersion"]["projection_error"]
    assert not report["source_bias_at_target_line"]


def test_per_league_reports_keep_newest_success_after_stale_replay_and_failure(tmp_path, monkeypatch):
    monkeypatch.setenv(FLAGS[0], "1")
    data = ledger(row())
    expected = astra.summarize("nba", data)
    assert astra.record_ledger(tmp_path, "nba", data)["status"] == "ok"
    assert astra.record_ledger(tmp_path, "nfl", ledger(league="nfl"))["status"] == "ok"
    older = ledger(as_of="2026-12-01T22:59:59Z")
    assert astra.record_ledger(tmp_path, "nba", older)["rows_out"] == 0
    older = ledger(as_of="2026-12-01T23:30:00+01:00")
    assert astra.record_ledger(tmp_path, "nba", older)["rows_out"] == 0

    def fail(*args):
        raise ValueError("invalid report")

    monkeypatch.setattr(astra, "summarize", fail)
    assert astra.record_ledger(tmp_path, "nba", data)["status"] == "failed"
    with closing(sqlite3.connect(tmp_path / "astra.sqlite")) as db:
        records = {lg: json.loads(body) for lg, body in db.execute("SELECT league,body FROM report")}
        assert records["nba"] == expected
        assert records["nfl"]["league"] == "nfl" and records["nfl"]["raw_forecasts"] == 0
        assert db.execute("SELECT kind FROM pipeline_alerts").fetchall() == [("stage_failure",)]
        assert not db.execute("SELECT * FROM stage_locks").fetchall()


def test_mixed_league_or_invalid_times_never_score(monkeypatch):
    monkeypatch.setenv(FLAGS[2], "1")
    with pytest.raises(ValueError):
        astra.summarize("nba", ledger(row(), league="nfl"))
    result = astra.summarize("nba", ledger(
        row(league="nfl"), row(sport="nhl"), row(forecast_at="2026-12-01T19:00:00"),
        row(forecast_at="2026-12-01T19:00:00-05:00"), row(settled_at="2026-12-01T23:00:01Z"),
        row(model_version="mkt-"), row(settled_at="bad"), row(artifact_version=None),
    ))
    assert not result["raw_forecasts"] and not result["source_bias_at_target_line"]


def test_incremental_worker_replays_settlement_when_reporting_flags_change(monkeypatch):
    from argparse import Namespace
    from sports import settlement, snapshots, store, worker
    from sports.tests import helpers as h

    monkeypatch.setenv("SPORTS_INGEST", "1")
    monkeypatch.setattr(snapshots, "now_utc", lambda: "2026-10-24T08:00:00Z")
    args = Namespace(leagues=["nba"], full=False, budget_s=None)
    path = snapshots.snap_root() / "nba" / "astra.sqlite"
    with store.opened() as con:
        offer = h.offer(line=20)
        event = h.event(status="final", observed_at="2026-10-24T03:00:00Z", known_at="2026-10-24T03:00:00Z")
        store.put(con, event)
        rid = store.put(con, offer)["record_id"]
        for mv in ("sm-1", "mkt-oddsapi:fanduel"):
            store.put(con, h.forecast(model_version=mv, artifact_version="fit-A", offer_snapshot_ids=(rid,)))
        settlement.record(con, settlement.settle_offer(offer, {"pts": h.stat()}, event, "2026-10-24T06:00:00Z"))
        off = worker.cmd_results_ledger(args, con)["results"]["nba"]
        assert "astra" not in off and not path.exists()
        monkeypatch.setenv(FLAGS[2], "1")
        # A failed diagnostics write must leave results available and the
        # unchanged event eligible for a retry at the very next assembly.
        def unavailable(*args):
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as scoped:
            scoped.setattr(astra, "record_ledger", unavailable)
            failed = worker.cmd_results_ledger(args, con)["results"]["nba"]
        assert failed["astra"]["status"] == "failed"
        assert failed["settled_by_model"] == off["settled_by_model"]
        on = worker.cmd_results_ledger(args, con)["results"]["nba"]
        assert on["astra"]["status"] == "ok"
        assert on["settled_by_model"] == off["settled_by_model"]
        with closing(sqlite3.connect(path)) as db:
            body = json.loads(db.execute("SELECT body FROM report WHERE league='nba'").fetchone()[0])
            assert body["raw_forecasts"] == 1
            assert body["source_bias_at_target_line"]["oddsapi:fanduel"]["n_settled"] == 1
        monkeypatch.delenv(FLAGS[2])
        assert worker.cmd_results_ledger(args, con)["results"]["nba"] == off
