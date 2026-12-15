"""Pregame receipt, identity, price and clock tests with isolated synthetic games."""

from __future__ import annotations

import copy
import sqlite3
from types import SimpleNamespace as Obj

import pytest

from forecast_feedback import opportunity as op
from forecast_feedback import workload_evidence
from scripts import opportunity_report
from sports.model import fwdrec, rvs2
from sports.model import qb_workload as qb
from sports.tests.test_market_rivals_1214 import quote

NOW = "2026-12-16T01:00:00Z"
START = "2026-12-17T01:00:00Z"
END = "2026-12-17T07:00:00Z"
OLD = "2026-12-14T07:00:00Z"
EID = "nfl:espn:100"
PLAYER = "nfl:player:espn:351"
RID = "offer:prizepicks:pp:999:r1:fixture"
U = {
    "player_id": "backup",
    "team": "CHI",
    "opp": "SEA",
    "position": "QB",
    "home": 0,
    "game_id": "new",
    "start_utc": START,
}
EV = Obj(event_id=EID, league="nfl", status="scheduled", start_utc=START, known_at=NOW, observed_at=NOW)


@pytest.fixture
def db():
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE games (game_id, start_utc, observed_at, known_at, home, away, league, status,
                        home_score, away_score, espn_id);
    CREATE TABLE nfl_pg (game_id, player_id, espn_id, team, opp, pass_att, pass_yds, offense_pct, position);
    """)
    for n in range(32):
        key = str(n)
        ts = op.iso(op.ts(OLD) - (n + 1) * 7 * 86400)
        db.execute(
            "INSERT INTO games VALUES(?,?,?,?,?,?,'nfl','final',21,14,?)",
            (key, ts, OLD, OLD, "SEA", "CHI", key),
        )
        for player, eid, team, other, att, yds, share in (
            ("primary", "777", "CHI", "SEA", 30, 185 + 25 * (n % 6), 0.91),
            ("other", "888", "SEA", "CHI", 33, 184 + 33 * (n % 5), 1),
            ("backup", "351", "CHI", "SEA", 2, 5, 0.09),
        ):
            db.execute(
                "INSERT INTO nfl_pg VALUES(?,?,?,?,?,?,?,?,'QB')",
                (key, player, eid, team, other, att, yds, share),
            )
    db.execute(
        "INSERT INTO games VALUES('new',?,?,?,'SEA','CHI','nfl','scheduled',NULL,NULL,'100')",
        (START, NOW, END),
    )
    db.commit()
    yield db
    db.close()


def test_full_role_excludes_cameos_and_uses_prior_attempts(db):
    trial = qb.Trial(db, NOW)
    f = trial.predict(U, EV)
    assert f.facts["prior_full"] == 0
    assert f.facts["recent_attempts"] == 2 and f.facts["sample"] == 64
    assert 180 < f.facts["point"] < 300
    assert 25 < f.facts["attempts"] < 40
    assert f.chance(195.5)[0] > f.chance(264.5)[0]
    assert f.chance(195.5)[1] == 0
    assert 0 < f.chance(f.cdf[0][3])[1] < 1
    db.execute("UPDATE nfl_pg SET pass_yds=350 WHERE player_id='backup'")
    assert qb.Trial(db, NOW).predict(U, EV) == f
    db.execute("UPDATE nfl_pg SET pass_att=40 WHERE player_id='primary'")
    assert qb.Trial(db, NOW).predict(U, EV).facts["attempts"] > f.facts["attempts"]


def test_time_cut_and_verified_identity(db):
    db.execute("UPDATE games SET observed_at=? WHERE game_id='0'", (END,))
    db.execute("UPDATE games SET known_at=? WHERE game_id='1'", (END,))
    db.execute("UPDATE games SET start_utc=? WHERE game_id='2'", (NOW,))
    db.execute("UPDATE games SET known_at=NULL WHERE game_id='3'")
    f = qb.Trial(db, NOW).predict(U, EV)
    assert f.facts["sample"] == 56
    db.execute("UPDATE nfl_pg SET pass_yds=555 WHERE game_id IN ('0','1','2','3')")
    assert qb.Trial(db, NOW).predict(U, EV) == f
    db.execute("UPDATE nfl_pg SET espn_id='351' WHERE player_id='other'")
    with pytest.raises(qb.rv.Missing, match="ambiguous_player"):
        qb.Trial(db, NOW).predict(U, EV)


def test_no_guessing_wrong_event_teams_or_cutoff(db):
    trial = qb.Trial(db, NOW)
    for key, value in (
        ("team", "SEA"),
        ("position", "WR"),
        ("game_id", "4"),
        ("start_utc", END),
        ("home", 1),
    ):
        with pytest.raises(qb.rv.Missing):
            trial.predict(dict(U, **{key: value}), EV)
    with pytest.raises(qb.rv.Missing, match="late_schedule"):
        trial.predict(U, Obj(**dict(vars(EV), observed_at=START)))
    with pytest.raises(qb.rv.Missing, match="late_schedule"):
        trial.predict(U, Obj(**dict(vars(EV), source_updated_at=START)))
    with pytest.raises(qb.rv.Missing, match="not_registered"):
        qb.Trial(db, OLD)
    db.execute("UPDATE games SET start_utc=? WHERE game_id='new'", (END,))
    with pytest.raises(qb.rv.Missing, match="different_fixture"):
        qb.Trial(db, NOW).predict(U, EV)


@pytest.fixture
def run(db, tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test")
    for key in (
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_OPPORTUNITY_NFL",
        "SPORTS_SHADOW_NFL_QB",
    ):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    monkeypatch.setenv("SPORTS_COUNT_CONTINUITY", "0")
    monkeypatch.setattr(fwdrec, "news_con", lambda: None)
    monkeypatch.setattr(fwdrec, "_now", lambda: NOW)
    monkeypatch.setattr(fwdrec, "_offer_meta", lambda db, rid: {"observed_at": NOW, "revision": 1})
    rec = rvs2.Recorder(None, db, NOW, path=tmp_path / "shadow.db", art=rvs2.load())
    monkeypatch.setattr(rec, "_prepare", lambda: None)
    monkeypatch.setattr(
        rec, "_candidate", lambda *a: {"ok": False, "reason": "qb_starter_unconfirmed", "flags": []}
    )
    fields = {
        "league": "nfl",
        "event_id": EID,
        "player_id": PLAYER,
        "stat": "pass_yds",
        "line": 175.0,
        "scope": "full_game",
    }
    base = Obj(
        **fields,
        model_version="sm-1",
        reason_codes=("statistical_only", "outside_validated_population"),
        forecast_at=NOW,
        forecast_id="fc-original",
        artifact_version=qb.PLAN["control"],
        projection_mean=81.0,
        p_over=0.04,
        p_under=0.95,
        p_push=0.01,
        input_snapshot_ids=(RID,),
        offer_snapshot_ids=(RID,),
    )
    book = quote(
        "prizepicks",
        **fields,
        variant="standard",
        offer_id="pp:999",
        listed_start_utc=START,
        observed_at=NOW,
        known_at=NOW,
        source_updated_at=OLD,
    )

    def write():
        total = rec.market("pass_yds", [(RID, book, U, None, base)], {EID: EV})
        assert rec.c["errors"] == 0, rec.error
        return total

    def read():
        status, page = workload_evidence.response(tmp_path, "nfl", {})
        assert status == 200
        return page

    try:
        yield Obj(rec=rec, book=book, base=base, write=write, read=read)
    finally:
        rec.close()


def test_primary_receipt_and_holds_do_not_change(run):
    assert run.write() == 1
    first = run.read()["rows"][0]
    row = first["row"]
    assert row["missing"] == "qb_starter_unconfirmed" and row["candidate"] is None
    assert row["baseline"] == 81.0
    trial = row["qb_workload"]
    qb.verify(row, trial)
    assert "missing" not in trial and 0.5 < trial["over"] <= 1
    without = dict(row)
    del without["qb_workload"]
    assert fwdrec._forecast_content(row) == fwdrec._forecast_content(without)
    assert run.write() == 0 and run.read()["rows"] == [first]
    assert qb.PLAN["release"] is False


@pytest.mark.parametrize("field,value", [("variant", "demon"), ("promotional", True)])
def test_nonstandard_not_enrolled(run, field, value):
    setattr(run.book, field, value)
    run.write()
    assert "qb_workload" not in run.read()["rows"][0]["row"]


def test_kill_switch_and_failure_isolation(run, monkeypatch):
    monkeypatch.setenv("SPORTS_SHADOW_NFL_QB", "0")
    monkeypatch.setattr(qb, "Trial", lambda *a: pytest.fail("unexpected historical read"))
    assert run.write() == 1
    assert "qb_workload" not in run.read()["rows"][0]["row"]


def test_failure_and_budget_only_affect_trial(run, monkeypatch):
    monkeypatch.setattr(qb, "MAX_ROWS", 2)
    assert run.write() == 1
    row = run.read()["rows"][0]["row"]
    assert row["missing"] == "qb_starter_unconfirmed"
    assert row["qb_workload"]["missing"] == "read_budget"
    assert "over" not in row["qb_workload"]


@pytest.mark.parametrize(
    "obj,key,value",
    [
        ("base", "artifact_version", "sm-1:other"),
        ("book", "listed_start_utc", END),
        ("book", "source_updated_at", END),
        ("book", "availability", "closed"),
        ("base", "player_id", "nfl:player:espn:wrong"),
    ],
)
def test_untrusted_estimates_never_enter_comparison(run, obj, key, value):
    setattr(getattr(run, obj), key, value)
    run.write()
    item = run.read()["rows"][0]["row"]["qb_workload"]
    assert "missing" in item and not set(item) & {"point", "over", "attempts"}


def _settle(page, actual, timing=True):
    receipt = page["rows"][0]
    receipt["settled_at"] = END
    receipt["result"] = dict(
        receipt["row"],
        status="void" if actual is None else "played",
        verified=True,
        actual=actual,
        available=END,
        sealed=NOW,
        scheduled_start=START,
        event_start_at_result=START,
        scheduled_start_changed=False,
        timing_unresolved=not timing,
        actual_start=({"not_started_seen_at": NOW, "first_live_observed_at": START} if timing else None),
    )


def _score(page):
    return opportunity_report.evaluate([page], now=op.ts(END))["groups"][0]["qb_workload"]


def test_signed_outcomes_pushes_and_missing_kickoff(run):
    run.write()
    record = run.read()
    summary = _score(record)
    assert summary["counts"] == {"pending": 1}
    assert summary["groups"][0]["score"] is None
    for score, timing, state in [
        (220, True, "decided"),
        (175, True, "push"),
        (100, False, "timing_unconfirmed"),
        (None, True, "void"),
    ]:
        page = copy.deepcopy(record)
        _settle(page, score, timing)
        res = _score(page)
        assert res["automatic_release"] is False and res["counts"] == {state: 1}
        group = res["groups"][0]
        assert group["workload"] == "under_15" and group["baseline_timing"] == "same_time"
        if state in ("decided", "push"):
            assert group["score"]["mae"]["sm1"] == abs(81 - score)
            assert group["score"]["probability"]["candidate"]["n"] == int(state == "decided")
        else:
            assert group["score"] is None
    record["rows"][0]["row"]["qb_workload"]["point"] = 300
    with pytest.raises(ValueError):
        _score(record)


def test_no_mixing_older_baseline(run):
    run.base.forecast_at = OLD
    run.write()
    assert _score(run.read())["groups"][0]["baseline_timing"] == "older_baseline"


def test_annotation_cannot_consume_last_capacity_for_existing_record(run, monkeypatch):
    calls = []

    def cap(n, size):
        calls.append(size)
        return size > calls[0] - 50

    monkeypatch.setattr(run.rec, "_over_cap", cap)
    assert run.write() == 1
    row = run.read()["rows"][0]["row"]
    assert "qb_workload" not in row and row["baseline"] == 81
    assert len(calls) == 2 and 50 < calls[0] - calls[1] < qb.LIMIT + 30
    assert run.rec.c["cap_skipped"] == 0


def test_never_override_existing_cap(run, monkeypatch):
    monkeypatch.setattr(run.rec, "_over_cap", lambda n, size: True)
    assert run.write() == 0 and run.rec.c["cap_skipped"] == 1
