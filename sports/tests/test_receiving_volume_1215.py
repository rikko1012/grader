"""Whole receipt tests for the NFL receiving trial, with no production or provider access."""

from __future__ import annotations

import copy
import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace as Obj

import numpy as np
import pytest

from forecast_feedback import opportunity as op
from forecast_feedback import workload_evidence
from scripts import opportunity_report as report
from sports.model import dists, fwdrec, rvs2
from sports.model import receiving_volume as rv
from sports.tests.test_fwd1214 import BURDEN, RP, _ro
from sports.tests.test_fwd1214 import bxf as bxf  # noqa: PLC0414 - shared fixture
from sports.tests.test_fwd1214 import hist as hist  # noqa: PLC0414 - shared fixture
from sports.tests.test_market_rivals_1214 import AT, KICK, quote

END = "2026-12-15T19:00:00Z"
EID = "nfl:espn:999"
PID = "nfl:player:espn:" + BURDEN
OFFER = "pp:999"
RID = "offer:prizepicks:pp:999:r1:fixture"
GAME = "test-chi"
EVENT = Obj(league="nfl", event_id=EID, status="scheduled", known_at=AT, start_utc=KICK)


@pytest.fixture
def case(hist, bxf):
    with closing(_ro(hist)) as db:
        bx, ids = bxf
        row = {
            "team": "CHI",
            "opp": "SEA",
            "home": 0,
            "player_id": ids[BURDEN],
            "start_utc": KICK,
            "game_id": GAME,
        }
        trial = rv.Trial(db, AT, rvs2.load())
        volume = rvs2.forecast(bx, RP, row, AT, "rec_yds")
        assert volume["ok"]
        yield Obj(db=db, bx=bx, row=row, volume=volume, trial=trial)


def test_registered_sources_and_rollback(case, monkeypatch):
    assert rv.PLAN["release"] is False
    assert rv.PLAN["volume"] == rvs2.VERSION + ":" + rvs2.load()["sha"]
    assert not rv.enabled(op.iso(rv.REGISTERED - 1))
    with pytest.raises(rv.Missing, match="outside_registration"):
        rv.Trial(case.db, op.iso(rv.REGISTERED - 1), rvs2.load())
    with pytest.raises(rv.Missing, match="changed_volume"):
        rv.Trial(case.db, AT, dict(rvs2.load(), sha="other"))
    monkeypatch.setitem(rv.PLAN["source_sha256_lf"], "rvs2.py", "changed")
    with pytest.raises(rv.Missing, match="unregistered_source"):
        rv.Trial(case.db, AT, rvs2.load())
    monkeypatch.setenv("SPORTS_SHADOW_NFL_RECEIVING", "0")
    assert not rv.enabled(AT)


@pytest.mark.parametrize("mu", [0.03, 0.9, 4.0, 10.0])
def test_zero_catches_and_signed_gains_are_exact(mu):
    alpha = RP["dispersion"]["rec"]["alpha"]
    mass, p0, catches = rv.distribution({-1: 2, 0: 1, 3: 1}, 1.25, mu, alpha)
    low, grid = dists.grid("rec_yds")
    assert not mass.flags.writeable and np.isclose(mass.sum(), 1)
    assert mass[grid < 0].sum() > 0
    frozen, _, counts = rvs2.pmf_of("rec", mu, RP)
    assert mass[-low] > p0 == pytest.approx(frozen[0], abs=1e-14)
    assert catches == pytest.approx(frozen @ counts, abs=1e-14)
    assert mass @ grid == pytest.approx(1.25 * catches, abs=1e-7)
    po, pu, pp = dists.line_probs(mass, low, 0)
    assert pp == pytest.approx(mass[-low])
    assert dists.line_probs(mass, low, -0.5)[0] == pytest.approx(po + pp)
    assert dists.line_probs(mass, low, 0.5)[1] == pytest.approx(pu + pp)
    assert dists.line_probs(mass, low, 0.5)[2] == 0


def test_insufficient_or_bad_inputs_abstain(case):
    with pytest.raises(rv.Missing, match="unattainable_efficiency"):
        rv.distribution({1: 1, 3: 2}, 5, 2, 0.25)
    with pytest.raises(rv.Missing, match="invalid_volume"):
        rv.distribution({-1: 2, 3: 2}, 2, float("nan"), 0.25)
    for fields, reason in [
        ({"ok": False}, "volume_abstained"),
        ({"box_known_at": KICK}, "future_box"),
        ({"availability_observed_at": KICK}, "future_availability"),
        ({"line_at": AT}, "ambiguous_game_line"),
    ]:
        assert case.trial.predict(case.row, EVENT, dict(case.volume, **fields)) == reason
    assert case.trial.predict(dict(case.row, start_utc=END), EVENT, case.volume) == "event_clock"
    assert case.trial.predict(case.row, Obj(**vars(EVENT), observed_at=END), case.volume) == "event_clock"
    tampered = copy.deepcopy(case.volume)
    tampered["components"]["efficiency"]["expected_targets"] += 0.001
    assert case.trial.predict(case.row, EVENT, tampered) == "unreconciled_targets"
    tampered["components"]["efficiency"]["expected_targets"] = 0
    assert case.trial.predict(case.row, EVENT, tampered) == "no_target_opportunity"
    case.trial.history.singles["WR"].clear()
    assert case.trial.predict(case.row, EVENT, case.volume) == "role_shape_short"
    case.trial.elapsed = rv.MAX_SECONDS
    assert case.trial.predict(case.row, EVENT, case.volume) == "time_budget"


def test_actual_snaps_team_and_repeated_opportunity(case):
    p = case.trial.predict(case.row, EVENT, case.volume)
    q = case.trial.predict(case.row, EVENT, case.volume)
    assert p.facts == q.facts and np.array_equal(p.pmf, q.pmf)
    assert p.player == PID and p.event == EID and p.facts["availability"] == "unknown"
    rows, pool = case.trial.history.sample(
        GAME, op.ts(KICK), "CHI", "SEA", case.row["player_id"], BURDEN, "WR"
    )
    assert len(rows) == 12 and all(x.snaps and x.espn == BURDEN and x.team == "CHI" for x in rows)
    assert all(
        x.position == "WR"
        and x.catches == 1
        and x.espn != BURDEN
        and x.available <= op.ts(AT)
        and not {x.team, x.opponent}.intersection({"CHI", "SEA"})
        for x in pool
    )
    assert p.facts["snaps"] == sum(x.snaps for x in rows)
    assert p.facts["catch_rate"] == pytest.approx(
        (sum(x.catches for x in rows) + 20 * RP["priors"]["catch"]["WR"])
        / (sum(x.targets for x in rows) + 20)
    )
    assert p.facts["point"] == pytest.approx(p.pmf @ dists.grid("rec_yds")[1])
    with pytest.raises(rv.Missing, match="ambiguous_player"):
        case.trial.history.sample(GAME, op.ts(KICK), "CHI", "SEA", case.row["player_id"], "other", "WR")


def test_verified_game_line_and_absence_used_once(case):
    def availability(ids):
        target = next(i for i in ids if i and i != BURDEN)
        out = {
            "out": "out",
            "out_observed_at": AT,
            "out_since": AT,
            "out_source": {},
            "status": "Out",
            "fantasy_status": "OUT",
            "return_date": None,
        }
        return {
            "state": "known",
            "why": "fresh_league_report",
            "report_read_at": AT,
            "newest_observed": AT,
            "players": {target: out},
        }

    volume = rvs2.forecast(
        case.bx, RP, case.row, AT, "rec_yds", {"team_spread": -7, "implied_total": 24}, availability
    )
    info = volume["components"]
    assert volume["ok"] and info["share"]["teammates_out"]
    pred = case.trial.predict(case.row, EVENT, dict(volume, line_at=AT))
    expected = info["team_volume"]["targets"] * info["share"]["after"]
    assert pred.facts["game_line"] and pred.facts["availability"] == "known"
    assert pred.facts["expected_targets"] == pytest.approx(expected)
    assert case.trial.predict(case.row, EVENT, dict(volume, line_at=KICK)) == "future_game_line"
    assert (
        case.trial.predict(case.row, EVENT, dict(volume, line_at=AT, availability_observed_at=None))
        == "missing_availability_clock"
    )
    info["share"]["teammates_out"][0]["observed_at"] = END
    assert case.trial.predict(case.row, EVENT, dict(volume, line_at=AT)) == "future_availability"


def test_late_boxes_cannot_change_the_sample():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            "CREATE TABLE games(game_id, start_utc, known_at, observed_at, home, away, league, status)"
        )
        db.execute(
            "CREATE TABLE nfl_pg(game_id,player_id,espn_id,team,opp,position,targets,rec,rec_yds,offense_snaps)"
        )
        for i, (ago, known, observed, snaps) in enumerate(
            [
                (1, AT, AT, 30),
                (7, AT, AT, 0),
                (8, END, AT, 18),
                (9, AT, END, 25),
                (12, AT, AT, 27),
                (401 * 24, AT, AT, 35),
            ]
        ):
            db.execute(
                "INSERT INTO games VALUES(?,?,?,?, 'X','Y','nfl','final')",
                (i + 1, op.iso(op.ts(AT) - ago * 3600), known, observed),
            )
            db.execute("INSERT INTO nfl_pg VALUES(?, 'id', 'espn', 'X','Y','WR',1,1,12,?)", (i + 1, snaps))
        hist = rv.History(db, op.ts(AT))
        assert [x.game for x in hist.singles["WR"]] == [5]
        with pytest.raises(rv.Missing, match="volume_box_clock"):
            hist.sample(GAME, op.ts(KICK), "X", "B", "id", "espn", "WR")


@pytest.fixture
def run(case, tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "fixture")
    for key in (
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_OPPORTUNITY_NFL",
        "SPORTS_SHADOW_NFL_RECEIVING",
    ):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SPORTS_COUNT_CONTINUITY", "0")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    monkeypatch.setattr(fwdrec, "news_con", lambda: None)
    monkeypatch.setattr(fwdrec, "_now", lambda: AT)
    monkeypatch.setattr(fwdrec, "_offer_meta", lambda db, rid: {"observed_at": AT, "revision": 1})
    recorder = rvs2.Recorder(None, case.db, AT, path=tmp_path / "shadow.db", art=rvs2.load())
    fields = {
        "league": "nfl",
        "event_id": EID,
        "player_id": PID,
        "stat": "rec_yds",
        "line": 44.0,
        "scope": "full_game",
    }
    base = Obj(
        **fields,
        model_version="sm-1",
        reason_codes=("statistical_only",),
        forecast_at=AT,
        forecast_id="fc-original",
        artifact_version=rv.PLAN["control"],
        projection_mean=44.2,
        p_over=0.55,
        p_under=0.43,
        p_push=0.02,
        input_snapshot_ids=(RID,),
        offer_snapshot_ids=(RID,),
    )
    offer = quote("prizepicks", **fields, variant="standard", offer_id=OFFER, source_stat="Receiving Yards")

    def write():
        n = recorder.market("rec_yds", [(RID, offer, case.row, None, base)], {EID: EVENT})
        assert recorder.c["errors"] == 0, recorder.error
        return n

    def read():
        code, page = workload_evidence.response(tmp_path, "nfl", {})
        assert code == 200
        return page

    yield Obj(recorder=recorder, base=base, offer=offer, write=write, read=read)
    recorder.close()


def test_native_frozen_parent_unchanged_refresh_and_no_backfill(run):
    assert run.write() == 1
    first = run.read()["rows"][0]
    row = first["row"]
    item = row["receiving_volume"]
    rv.verify(row, item)
    assert item["point"] > 0 and item["push"] > 0 and item["until"] == op.ts(KICK)
    assert "receiving_volume_error" not in row
    assert row["baseline"] == 44.2 and row["version"] == rv.PLAN["control"]
    assert row["candidate_version"] == rv.PLAN["volume"]
    old = dict(row)
    old.pop("receiving_volume")
    assert fwdrec._forecast_content(row) == fwdrec._forecast_content(old)
    assert run.write() == 0
    run.base.projection_mean += 0.01
    assert run.write() == 1
    first_again, second = run.read()["rows"]
    assert first == first_again and not second["row"]["first_observation"]
    assert "receiving_volume" not in second["row"]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        run.recorder.con.execute("UPDATE rvs2_rows SET line=0")
    run.recorder.con.rollback()


@pytest.mark.parametrize(
    "target,field,value,reason",
    [
        ("base", "event_id", "other", "different_target"),
        ("base", "reason_codes", ("statistical_only", "pmf_cap:0.9"), "mixed_control"),
        ("base", "input_snapshot_ids", (RID, "other"), "mixed_control"),
        ("base", "artifact_version", "changed", "changed_parent"),
        ("offer", "player_id", "nfl:player:espn:123", "different_target"),
        ("offer", "known_at", KICK, "future_quote"),
        ("offer", "listed_start_utc", AT, "expired_quote"),
        ("offer", "availability", "suspended", "wrong_quote"),
    ],
)
def test_wrong_control_and_expired_sources_abstain(run, target, field, value, reason):
    setattr(getattr(run, target), field, value)
    assert run.write() == 1
    page = run.read()
    row = page["rows"][0]["row"]
    item = row["receiving_volume"]
    assert item["missing"] == reason and not {"point", "over", "push"}.intersection(item)
    with pytest.raises(rv.Missing, match="invalid_abstention"):
        rv.verify(row, dict(item, over=0.42))
    assert _report(page)["abstained"] == {reason: 1}


@pytest.mark.parametrize(
    "switch",
    [
        "SCOUT_SETTLED_FEEDBACK",
        "SCOUT_OPPORTUNITY_TRIALS",
        "SCOUT_OPPORTUNITY_NFL",
        "SPORTS_SHADOW_NFL_RECEIVING",
        "RENDER_SERVICE_ID",
        "one_sided",
        "promo",
    ],
)
def test_no_capture_when_disabled_or_wrong_population(run, monkeypatch, switch):
    if switch == "RENDER_SERVICE_ID":
        monkeypatch.delenv(switch)
    elif switch == "one_sided":
        run.offer.sides = run.offer.sides[:1]
    elif switch == "promo":
        run.offer.promotional = True
    else:
        monkeypatch.setenv(switch, "0")
    assert run.write() == 1
    row = run.read()["rows"][0]["row"]
    assert "receiving_volume" not in row and "receiving_volume_error" not in row


@pytest.mark.parametrize("method", ["Trial", "annotate"])
def test_failed_extension_keeps_original_controls_and_abstains(run, monkeypatch, method):
    def fail(*args):
        raise RuntimeError("sensitive test contents")

    monkeypatch.setattr(rv, method, fail)
    assert run.write() == 1
    page = run.read()
    row = page["rows"][0]["row"]
    assert "sensitive test contents" not in json.dumps(page)
    assert row["candidate"] and row["baseline"] == 44.2
    if method == "Trial":
        assert _report(page)["abstained"] == {"setup:RuntimeError": 1}
    else:
        assert _report(page)["errors"] == {"RuntimeError": 1}


def _report(page):
    return report.evaluate([page], now=op.ts(END))["groups"][0]["receiving_volume"]


def _settle(page, actual):
    fact = page["rows"][0]
    fact["settled_at"] = END
    fact["result"] = dict(
        fact["row"],
        status="played" if actual is not None else "void",
        actual=actual,
        available=END,
        sealed=AT,
        scheduled_start=KICK,
        event_start_at_result=KICK,
        scheduled_start_changed=False,
        timing_unresolved=False,
        actual_start={"not_started_seen_at": AT, "first_live_observed_at": KICK},
    )
    return fact["result"]


def test_pending_void_time_and_push_cannot_enter_conditional_scores(run):
    assert run.write() == 1
    page = run.read()
    assert _report(page)["counts"] == {"pending": 1}
    _settle(page, None)
    assert _report(page)["counts"] == {"void": 1}
    result = _settle(page, 0)
    result["scheduled_start_changed"] = True
    assert _report(page)["counts"] == {"timing_unconfirmed": 1}
    result["scheduled_start_changed"] = False
    result["actual_start"]["first_live_observed_at"] = None
    assert _report(page)["counts"] == {"timing_unconfirmed": 1}
    _settle(page, 44)
    group = _report(page)["groups"][0]
    assert group["counts"] == {"push": 1} and group["mae"]["line"] == 0
    assert group["versus_sm1"]["candidate"]["brier"] is None
    assert group["versus_rvs2"]["candidate"]["log_loss"] is None


def test_matched_both_controls_move_brier_and_sealed_changes_are_rejected(run):
    assert run.write() == 1
    page = run.read()
    _settle(page, 0)
    group = _report(page)["groups"][0]
    row = page["rows"][0]["row"]
    item = row["receiving_volume"]
    assert not group["automatic_release"] and not group["sample_minimum_only"]
    assert group["counts"] == {"decided": 1} and group["zero_yards"]["actual"] == 1
    assert group["mae"]["receiving"] == abs(item["point"]) and group["mae"]["line"] == 44
    assert group["versus_sm1"]["baseline"]["brier"] == pytest.approx(row["raw_baseline_over"] ** 2)
    assert group["versus_rvs2"]["baseline"]["brier"] == pytest.approx(row["raw_candidate_over"] ** 2)
    assert group["versus_rvs2"]["candidate"]["brier"] == pytest.approx(item["over"] ** 2)
    with pytest.raises(rv.Missing, match="unmatched_receipt"):
        rv.verify(dict(row, revision="2"), item)
    item["point"] += 1
    with pytest.raises(ValueError, match="changed batch"):
        _report(page)


def test_offer_lock_before_seal_never_counts_even_if_scheduled_event_is_later(run, monkeypatch):
    run.offer.listed_start_utc = op.iso(op.ts(AT) + 1)
    times = iter([AT, op.iso(op.ts(AT) + 2)])
    monkeypatch.setattr(fwdrec, "_now", lambda: next(times))
    assert run.write() == 1
    data = _report(run.read())
    assert data["counts"] == {"expired_before_seal": 1} and not data["groups"]
