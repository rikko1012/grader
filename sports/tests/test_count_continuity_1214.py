"""Counterexamples to tail reversals, real recorder rollback and matched scoring."""

import json
from contextlib import closing

import numpy as np
import pytest

from forecast_feedback import opportunity as op
from scripts import count_continuity_report as report
from sports.model import count_continuity as cc, fwdrec as fr, dists

CASES = [(s, k) for s, grids in cc.PLAN["grids"].items() for k in grids]
ISSUE = op.iso(op.ts(cc.PLAN["registered"]) + 60)
START = op.iso(op.ts(ISSUE) + 600)


def receipt(sport="nfl", stat="rush_att", point=12.43, line=12.5):
    lo, _ = dists.grid(stat)
    raw, push = cc._probabilities(cc._raw(sport, stat, [point])[0], lo, line)
    return dict(
        sport=sport,
        stat=stat,
        period="full_game",
        environment="production",
        first_observation=True,
        protocol=op.PROTOCOL,
        protocol_id="opportunity-1214-v1",
        event="fixture",
        player="p",
        version=cc.PLAN["base"][sport],
        candidate_version="fixture-1",
        baseline_forecast_id="test",
        baseline=point,
        candidate=point - 0.1,
        line=line,
        raw_baseline_over=raw,
        raw_baseline_push=push,
        start=START,
        lock=START,
        issued=ISSUE,
        known=ISSUE,
        forecast_at=ISSUE,
        input_cutoff=ISSUE,
        baseline_at=ISSUE,
        platform="prizepicks",
        variant="standard",
        offer="u",
        revision="1",
        promotional=False,
        sides_offered=["over", "under"],
        components_sha="fixture",
    )


@pytest.mark.parametrize("sport,stat", CASES)
def test_original_has_reversals_and_projection_is_monotone_at_every_threshold(sport, stat):
    step, upper = cc.PLAN["grids"][sport][stat]
    mu = np.arange(1, round(upper / step) + 1) / round(1 / step)
    raw = np.vstack([cc._raw(sport, stat, mu[i : i + 48]) for i in range(0, len(mu), 48)])
    fixed = cc.table(sport, stat)
    assert raw.shape == fixed.shape
    assert np.min(np.diff(np.cumsum(raw[:, ::-1], axis=1), axis=0)) < -0.001
    assert not fixed.flags.writeable and np.min(fixed) >= 0
    assert np.allclose(fixed.sum(axis=1), 1.0, rtol=0, atol=1e-12)
    assert np.min(np.diff(np.cumsum(fixed[:, ::-1], axis=1), axis=0)) >= -1e-10
    assert np.allclose(cc.distribution(sport, stat, step), fixed[0])
    assert np.allclose(cc.distribution(sport, stat, upper), fixed[-1])
    assert np.allclose(cc.distribution(sport, stat, 1.5 * step), (fixed[0] + fixed[1]) / 2)
    for bad in [None, True, 0.0, -1.0, float("inf"), float("nan"), upper + 0.01]:
        with pytest.raises(ValueError):
            cc.distribution(sport, stat, bad)
    lo, _ = dists.grid(stat)
    for line in (3, 3.5):
        pairs = [cc._probabilities(p, lo, line) for p in fixed]
        defined = [p for p in pairs if p is not None]
        assert np.all(np.diff([p for p, tie in defined]) >= -1e-9)
        assert (max(tie for p, tie in defined) > 0) == (line == 3)


def test_pooling_weights_are_grid_points_and_ordering_respects_ties():
    assert np.allclose(cc._column([1, 5, 4, 0, 7]), [1, 3, 3, 3, 7])
    assert np.allclose(cc._column([5, 3, 1, 2]), [2.75] * 4)
    for a in (np.eye(1), np.ones((2, 2)), np.full((2, 2), np.nan), np.array([[1.0, 0.0], [1.2, -0.2]])):
        with pytest.raises(ValueError):
            cc._ordered(a)
    with pytest.raises(ValueError):
        cc._checked(cc.REG_FILE, "invalid")


@pytest.mark.parametrize(
    "change",
    [
        dict(platform="prizepicks", variant="balanced"),
        dict(promotional=True),
        dict(sides_offered=["under"]),
        dict(period="h1"),
        dict(environment="dev"),
        dict(flags=["nonstandard_offer"]),
        dict(stat="rush_yds"),
        dict(first_observation=False),
        dict(revision=None),
        dict(protocol="wrong"),
        dict(lock=ISSUE),
        dict(issued=cc.PLAN["registered"]),
        dict(known=START),
        dict(input_cutoff=START),
        dict(baseline_at=START),
        dict(start=ISSUE),
        dict(forecast_at="not a timestamp"),
        dict(line=float("nan")),
    ],
)
def test_reject_bad_identity_or_pregame_evidence(change):
    assert cc.predict(dict(receipt(), **change)) is None


def test_unreproducible_controls_are_abstentions_and_never_silently_replaced():
    row = receipt(line=12)
    original = op.digest(row)
    q = cc.predict(row)
    assert q["push"] > 0 and 0 <= q["over"] <= 1 and op.digest(row) == original
    assert cc.predict(dict(row, platform="underdog", variant="balanced")) == q
    assert cc.predict(dict(row, baseline=72))["missing"] == "outside_grid"
    assert cc.predict(dict(row, raw_baseline_push=None))["missing"] == "invalid_control"
    assert cc.predict(dict(row, raw_baseline_over=0.999))["missing"] == "control_mismatch"
    assert cc.predict(dict(row, raw_baseline_push=0.8))["missing"] == "control_mismatch"
    assert cc.predict(dict(row, version="sm-1:new"))["missing"] == "changed_control"


@pytest.mark.parametrize("sport,stat,prefix", [("nba", "points", "nmr1"), ("nfl", "rush_att", "rvs2")])
def test_first_real_sqlite_seal_refresh_and_rollback(monkeypatch, tmp_path, sport, stat, prefix):
    class Recording(fr.Recorder):
        PREFIX = prefix
        PROTOCOLS = {"*": {"id": "opportunity-1214-v1", "hash": op.PROTOCOL, "registration": op.REGISTERED}}
        VERSION = "simulated"
        SPORT = sport

    row = receipt(sport, stat)
    rec = Recording(None, None, ISSUE)
    rec.art = {"sha": "fixture"}
    rec.rivals = None
    monkeypatch.setenv("SPORTS_COUNT_CONTINUITY", "1")
    monkeypatch.setattr(op, "on", lambda sport: True)
    monkeypatch.setattr(fr, "_now", lambda: ISSUE)
    monkeypatch.setattr(rec, "_row", lambda *args: (dict(row), {}))
    with closing(fr.db(prefix, tmp_path / "trial.db")) as con:
        rec.con = con
        pending = [("unique", None, None, START, None, None, None)]
        assert rec._write(stat, pending) == 1
        saved = json.loads(con.execute(f"SELECT row_json FROM {prefix}_rows").fetchone()[0])
        assert saved["count_continuity"] == cc.predict(row)
        assert fr._forecast_content(saved) == fr._forecast_content(row)
        checksum = con.execute(f"SELECT digest FROM {prefix}_seals").fetchone()[0]
        assert checksum == fr.digest(dict(registered=op.REGISTERED, sealed=ISSUE, forecasts=[saved]))
        monkeypatch.setenv("SPORTS_COUNT_CONTINUITY", "0")
        assert rec._write(stat, pending) == 0
        assert rec._write(stat, [("different", *pending[0][1:])]) == 1
        more = con.execute(f"SELECT row_json FROM {prefix}_rows ORDER BY rowid").fetchall()
        assert len(more) == 2 and json.loads(more[0][0]) == saved
        assert "count_continuity" not in json.loads(more[1][0])


def test_failure_isolation(monkeypatch):
    monkeypatch.setenv("SPORTS_COUNT_CONTINUITY", "1")
    monkeypatch.setattr(op, "on", lambda sport: True)

    def broken(row):
        raise ArithmeticError("private data")

    monkeypatch.setattr(cc, "predict", broken)
    row = receipt()
    c = {}
    assert fr._count_diagnostic(row, c) == dict(row, count_continuity_error="ArithmeticError")
    assert c == {"count_continuity_errors": 1}


def test_scoring_keeps_abstentions_and_separates_push_void_and_unverified():
    r = receipt()
    a = cc.predict(r)
    played = dict(verified=True, actual=13, status="played")
    wrong = dict(verified=True, actual=9, status="played")
    absent = cc.predict(dict(r, baseline=900))
    push = receipt(line=12)
    rows = [
        (dict(r, count_continuity=a), played),
        (dict(r, count_continuity=absent), wrong),
        (dict(push, count_continuity=cc.predict(push)), dict(played, actual=12)),
        (dict(r, count_continuity=a), dict(played, status="void", actual=None)),
        (dict(r, count_continuity=a), dict(wrong, verified=False)),
        (dict(r, count_continuity=a), None),
    ]
    got = report.summarize(rows)
    g = got["cohorts"][0]
    assert not got["automatic_release"] and g["raw_only"]
    assert g["outcomes"] == dict(decided=2, push=1, void=1, unresolved=1, timing_unverified=1)
    assert g["abstentions"] == {"outside_grid": 1}
    assert g["candidate"]["n"] == g["baseline"]["n"] == 2
    assert g["candidate"]["brier"] == pytest.approx(((1 - a["over"]) ** 2 + r["raw_baseline_over"] ** 2) / 2)
    for change in [dict(push=0.01), dict(over=-1), dict(protocol="changed"), dict(model="changed")]:
        with pytest.raises(ValueError):
            report.summarize([(dict(r, count_continuity=dict(a, **change)), played)])


def test_local_requires_evidence_through_later_seal(tmp_path, monkeypatch):
    from scripts import opportunity_report as rp

    row = receipt()
    body = dict(registered=op.REGISTERED, sealed=ISSUE, forecasts=[row])
    actual = dict(not_started_seen_at=ISSUE, first_live_observed_at=START)
    result = dict(
        row,
        status="played",
        actual=15,
        available=START,
        scheduled_start_changed=False,
        scheduled_start=START,
        sealed=ISSUE,
        timing_unresolved=False,
        actual_start=actual,
    )
    fact = dict(
        batch="test",
        row=row,
        digest=op.digest(body),
        count=1,
        seq=0,
        registered=op.REGISTERED,
        sealed=ISSUE,
        result=result,
        settled_at=START,
    )
    page = dict(
        sport=row["sport"], basis="production", protocol=op.PROTOCOL, status="ok", rows=[fact], next=None
    )
    seal = op.iso(op.ts(ISSUE) + 60)
    entry = dict(
        sport=row["sport"],
        key=op.identity(row).hex(),
        receipt=op.digest(row),
        source_batch=fact["digest"],
        original=ISSUE,
        seq=0,
        prediction=cc.predict(row, local=True),
        over=row["raw_baseline_over"],
        push=row["raw_baseline_push"],
    )
    meta = dict(model=cc.VERSION, protocol=cc.PROTOCOL, sealed=seal)
    private = dict(meta, observations=[entry])
    proof = tmp_path / "sealed.json"
    proof.write_bytes(op.encode(private))
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(op.encode(dict(meta, private_file_sha256=op.digest(private), observations=1)))
    monkeypatch.setattr(report, "MANIFEST", manifest)

    def run():
        return report.local_report(proof, {"nfl": [page]}, now=op.ts(START) + 100)["cohorts"][0]

    assert rp._result(fact, op.ts(START) + 100)["verified"]
    assert run()["outcomes"] == {"timing_unverified": 1}
    actual["not_started_seen_at"] = op.iso(op.ts(seal) + 1)
    assert run()["outcomes"] == {"decided": 1}
    result["scheduled_start_changed"] = True
    assert run()["outcomes"] == {"timing_unverified": 1}
    proof.write_bytes(proof.read_bytes() + b" ")
    with pytest.raises(ValueError, match="changed local"):
        run()
