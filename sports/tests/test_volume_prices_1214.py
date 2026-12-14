"""Supplementary research must not change any recommendation or counterfeit a primary model."""

from copy import deepcopy
import sqlite3
from types import SimpleNamespace as Obj

import pytest

from gradecore import volume_prices as vp
from sports.contracts import SideQuote
from sports.model import fwdrec, nop1

AT = "2026-12-15T10:00:00Z"
START = "2026-12-15T13:00:00Z"
LATE = "2026-12-15T14:30:00Z"
DAY = "2026-12-16T00:00:00Z"


def offer(book="prizepicks", sport="nba", **over):
    state = dict(
        league=sport,
        stat="pra" if sport == "nba" else "pass_att",
        scope="full_game",
        player_id="p",
        event_id="e",
        rule_version=book + "-v1",
        platform=book,
        line=31.5,
        known_at=AT,
        observed_at=AT,
        source_updated_at=None,
        promotional=False,
        variant="standard" if book == "prizepicks" else "main",
        availability="open",
        sides=(SideQuote("over", True, "decimal", 1.94), SideQuote("under", True, "decimal", 1.90)),
        listed_start_utc=START,
        listed_time_kind="start",
        offer_id="offer1",
    )
    return Obj(**dict(state, **over))


def record(o):
    return dict(
        event=o.event_id,
        player=o.player_id,
        offer_record_id="target",
        line=o.line,
        platform=o.platform,
        variant=o.variant,
        sport=o.league,
        period=o.scope,
        stat=o.stat,
        issued=AT,
        start=START,
        environment="production",
        first_observation=True,
        candidate=32.0,
        raw_candidate_over=0.54,
        raw_candidate_push=0.0,
        known=AT,
        forecast_at=AT,
        offer=o.offer_id,
        revision="3",
        protocol="frozen",
        candidate_version=("n8r-1:alpha" if o.league == "nba" else "nop-1:beta+rvs-2:abc"),
        flags=[],
    )


def slate(o, others=None, at=AT, last=AT, **kw):
    others = others if others is not None else [offer(b, o.league) for b in ("fanduel", "betrivers")]
    rows = [("target", o)] + [("source" + str(i), q) for i, q in enumerate(others)]
    times = {k: (last if k == "target" else at, None) for k, _ in rows}
    ctx = Obj(**dict(dict(stamp=1, rows=rows, by_id=times, league=o.league), **kw))
    return vp.collect(ctx, at)


def bind(db, o, **kw):
    worker = Obj(forecast_at=AT, con=db, PREFIX="n8r1" if o.league == "nba" else "nop1", c={})
    with vp.current(slate(o, **kw)):
        return vp.begin(worker)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("SPORTS_VOLUME_PRICES", "1")
    monkeypatch.setenv("SPORTS_MARKET_RIVALS", "1")
    conn = sqlite3.connect(":memory:")
    conn.executescript(fwdrec.schema("n8r1") + fwdrec.SETTLE_SCHEMA + fwdrec.schema("nop1") + nop1.EXTRA_SCHEMA)
    yield conn
    conn.close()


def test_pair_without_primary_or_selection_side_effects(db):
    o = offer()
    row = record(o)
    before = deepcopy(row)
    trial = bind(db, o)
    trial.attach(row, o, None)
    p = row.pop("volume_prices")
    assert row == before and p["reason"] is None
    assert p["estimates"]["statistical"] == 0.54 and 0.48 < p["estimates"]["market"] < 0.51
    assert p["unavailable"]["hybrid"] == "warmup" and p["prior"]["market_residual"] == [0, 0]
    assert "raw_baseline_over" not in p and "grade" not in p
    assert p["protocol"] == vp.PROTOCOL and p["model"] == "n8r-1:alpha"


def test_nfl_context_is_not_a_second_independent_market(db):
    o = offer(sport="nfl")
    trial = bind(db, o)
    row = record(o)
    trial.attach(row, o, AT)
    p = row["volume_prices"]
    assert p["route"] == "with_game_price" and p["estimates"].keys() == {"market"}
    assert p["unavailable"]["hybrid"] == "no_independent"
    assert not set(row).intersection(nop1.NO_BASELINE_KEYS)
    raw = record(o)
    trial.attach(raw, o, None)
    assert raw["volume_prices"]["estimates"]["statistical"] == 0.54
    assert len(trial.fits) == 2


def test_reference_respects_family_and_scope(db):
    o = offer()
    row = record(o)
    trial = bind(
        db,
        o,
        others=[
            offer("fanduel", line=33.5),
            offer("betrivers"),
            offer("oddsapi:betrivers"),
            offer("fanduel", scope="first_half"),
            offer("unibet_au"),
            offer("fanduel", event_id="other"),
        ],
    )
    trial.attach(row, o, None)
    p = row["volume_prices"]
    assert p["reason"] == "one_independent_price" and "market" not in p["estimates"]
    assert len(p["prices"]) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"issued": START},
        {"environment": "dev"},
        {"first_observation": False},
        {"known": "2026-12-15T10:00:01Z"},
        {"event": "other"},
        {"platform": "underdog"},
        {"candidate": None},
        {"line": 24.5},
        {"candidate_version": "nba8-1:alpha"},
        {"stat": "stocks"},
        {"raw_candidate_over": float("nan")},
        {"revision": None},
        {"offer_record_id": "not-the-target"},
        {"issued": "2026-12-15T10:15:00Z"},
    ],
)
def test_bad_cohort_does_not_affect_native_pair(db, change):
    o = offer()
    row = dict(record(o), **change)
    bind(db, o).attach(row, o, None)
    assert "volume_prices" not in row


@pytest.mark.parametrize(
    "change",
    [
        {"promotional": True},
        {"variant": "alternate"},
        {"availability": "closed"},
        {"listed_start_utc": AT},
        {"sides": (SideQuote("over", True, "decimal", 1.91),)},
    ],
)
def test_special_source_excluded(db, change):
    o = offer(**change)
    row = record(o)
    bind(db, o).attach(row, o, None)
    assert "volume_prices" not in row


def test_incomplete_input_window_and_rollback(monkeypatch, db):
    o = offer()
    assert not slate(o, stamp=None)
    assert not slate(o, at="2026-12-14T00:00:00Z")
    worker = Obj(PREFIX="n8r1", con=db, forecast_at=AT, c={})
    assert vp.begin(worker) is None
    with vp.current(slate(o)):
        assert vp.begin(worker)
        with vp.current(None):
            assert vp.begin(worker) is None
    assert vp.begin(worker) is None
    monkeypatch.setenv("SPORTS_VOLUME_PRICES", "0")
    assert not slate(o)
    assert bind(db, o) is None


def result(row):
    return dict(
        {k: row[k] for k in fwdrec.IDENTITY},
        issued=AT,
        status="played",
        available=LATE,
        actual=32,
        actual_start=fwdrec._timing(
            {
                "not_started": {"seen_at": "2026-12-15T11:00:00Z", "record_id": "before", "observed_at": AT},
                "first_live": {"observed_at": START, "record_id": "opened", "status": "in_progress"},
            },
            AT,
            AT,
        )[0],
        scheduled_start=START,
        event_start_at_result=START,
        sealed=AT,
        timing_unresolved=False,
        line=row["line"],
        candidate_version=row["candidate_version"],
        protocol=row["protocol"],
    )


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_eligible_comparison_requires_exact_verified_resolution(db, sport):
    o = offer(sport=sport)
    row = record(o)
    bind(db, o).attach(row, o, None)
    res = result(row)
    check = lambda d: vp.previous(row, d, LATE, DAY)
    assert check(res).actual == 32
    assert vp.previous(row, res, LATE, LATE) is None
    for changes in (
        {"actual_start": AT},
        {"revision": "4"},
        {"stat": "unexpected"},
        {"event_start_at_result": LATE},
        {"candidate_version": "old"},
        {"status": "void"},
        {"timing_unresolved": True},
        {"issued": START},
        {"sealed": START},
        {"actual": 31.5},
        {"actual_start": None},
        {"protocol": "other"},
    ):
        assert check(dict(res, **changes)) is None
    row["candidate"] = 0
    assert check(res) is None
    row["candidate"] = 32.0
    row["volume_prices"]["prices"] = []
    assert check(res) is None


def test_real_unchanged_identity_and_digest_after_annotations(tmp_path, monkeypatch):
    from sports.tests.test_n8r1_1214 import _controls, START as tip, AT as run
    from sports.model import n8r1
    from forecast_feedback import workload_evidence
    from scripts import opportunity_report
    from forecast_feedback import opportunity

    parent, up, path, offers = _controls(tmp_path, monkeypatch)
    for native in offers.values():
        native.observed_at = native.known_at = run
        native.source_updated_at = None
        native.listed_time_kind = "start"
        native.listed_start_utc = tip
        native.availability = "open"
        native.league = "nba"
        native.rule_version = "ud-basketball-1"
    rows = list(offers.items())
    for i, book in enumerate(("fanduel", "betrivers")):
        o = offers["pra"]
        rows.append(
            (
                f"q{i}",
                offer(
                    book,
                    event_id=o.event_id,
                    player_id=o.player_id,
                    listed_start_utc=tip,
                    observed_at=run,
                    known_at=run,
                    line=o.line,
                ),
            )
        )
    ctx = Obj(rows=rows, stamp=1, league="nba", by_id={k: (run, None) for k, o in rows})
    from sports.model import forward

    with forward._scoped_prices(vp.collect(ctx, run)):
        report = n8r1.run(parent, up, path=path)
    assert report["written"] == 8
    assert report["market_rivals"] == {"consensus": 1, "no_verified_prices": 7}
    code, page = workload_evidence.response(tmp_path, "nba", {"basis": "history"})
    assert code == 200
    assert len(opportunity_report.evaluate([page], now=opportunity.ts(tip))["groups"]) == 8
    assert all(x["row"]["volume_prices"]["identity"] == vp._id(x["row"]) for x in page["rows"])
    assert n8r1.run(parent, up, path=path)["unchanged"] == 8


@pytest.mark.parametrize("sport,prefix", [("nba", "n8r1"), ("nfl", "nop1")])
def test_native_resolution_will_be_selected_once_on_a_later_day(db, sport, prefix):
    import json

    o = offer(sport=sport)
    r = record(o)
    bind(db, o).attach(r, o, None)
    res = result(r)
    assert res["actual_start"]["value"] is None
    for n in range(2):
        key = f"test{n}"
        db.execute(
            f"INSERT INTO {prefix}_rows (row_id,batch_id,seq,row_json) VALUES (?,?,?,?)",
            (key, "b", n, json.dumps(r)),
        )
        if prefix == "nop1":
            db.execute(
                "INSERT INTO nop1_results VALUES (?, 'e', 'x', ?, 'played', 0, ?)", (key, LATE, json.dumps(res))
            )
        else:
            db.execute(
                "INSERT INTO fwd_results VALUES ('n8r1',?, 'e', 'x', ?, 'played', 0, ?)",
                (key, LATE, json.dumps(res)),
            )
    assert not vp._history(db, prefix, LATE)
    history = vp._history(db, prefix, DAY)
    assert sum(map(len, history.values())) == 1
    item = next(iter(history.values()))[("e", "p")]
    assert item.actual == 32
    assert item.offer.market_p is not None
    assert item.offer.count_mean == 32.0


@pytest.mark.parametrize(
    "change",
    [
        {"not_started_seen_at": "2026-12-15T09:59:59Z"},
        {"first_live_observed_at": AT},
        {"not_started_source": {}},
        {"first_live_observed_at": None},
    ],
)
def test_clock_evidence_requires_real_pregame_sighting(db, change):
    o = offer()
    r = record(o)
    bind(db, o).attach(r, o, None)
    res = result(r)
    res["actual_start"].update(change)
    assert vp.previous(r, res, LATE, DAY) is None


def test_price_writer_owned_by_runner_and_cleared_after_failure():
    from sports.model import forward

    assert fwdrec._price_writer.get() is None
    with pytest.raises(ValueError, match="forced"):
        with forward._scoped_prices(slate(offer())):
            assert fwdrec._price_writer.get() is vp.begin
            with forward._scoped_prices(None):
                assert fwdrec._price_writer.get() is None
            assert fwdrec._price_writer.get() is vp.begin
            raise ValueError("forced")
    assert fwdrec._price_writer.get() is None


def test_nfl_native_write_no_publish_no_retrofit_or_duplicate(tmp_path, monkeypatch):
    import numpy as np
    from forecast_feedback import workload_evidence
    from scripts import opportunity_report
    from forecast_feedback import opportunity
    from sports.model import forward

    monkeypatch.setenv("RENDER_SERVICE_ID", "test")
    monkeypatch.setattr(fwdrec, "_now", lambda: AT)
    o = offer(sport="nfl")
    path = tmp_path / "shadow.db"
    with forward._scoped_prices(slate(o)):
        recorder = nop1.Recorder(None, None, AT, path=path, art=nop1.load())
    assert recorder.rivals is not None
    trial = Obj(player_id="p")
    v = dict(
        ok=True,
        mean=32.0,
        model_mean=32.0,
        pmf=np.array([0.25, 0.50, 0.25]),
        lo=31,
        box_known_at=AT,
        line_at=AT,
        components={},
        flags=[],
    )
    data = [
        (
            "target",
            o,
            dict(game_id="g", player_id=trial.player_id),
            START,
            v,
            None,
            dict(revision=3, observed_at=AT),
        )
    ]
    assert recorder._write("pass_att", data) == 1
    assert recorder._write("pass_att", data) == 0
    summary = recorder.close()
    assert summary["written"] == 1 and summary["unchanged"] == 1
    code, page = workload_evidence.response(tmp_path, "nfl", {"basis": "line"})
    assert code == 200
    assert len(opportunity_report.evaluate([page], now=opportunity.ts(START))["groups"]) == 1
    r = page["rows"][0]["row"]
    assert r["volume_prices"]["route"] == "with_game_price"
    assert r["volume_prices"]["reason"] is None
    assert not set(r).intersection(nop1.NO_BASELINE_KEYS)
    assert "hybrid" not in r["volume_prices"]["estimates"]


def test_future_and_suspended_book_cannot_be_reused(db):
    o = offer()
    for future in (offer("betrivers", known_at=START), offer("betrivers", availability="suspended")):
        r = record(o)
        bind(db, o, others=[offer("fanduel"), future]).attach(r, o, None)
        assert r["volume_prices"]["reason"] == "one_independent_price"


def test_old_target_or_future_recheck_does_not_generate_price_claim(db):
    for checked in (START, "2026-12-15T09:40:00Z"):
        t = offer(known_at="2026-12-15T09:30:00Z", observed_at="2026-12-15T09:30:00Z")
        row = record(t)
        bind(db, t, last=checked).attach(row, t, None)
        assert "volume_prices" not in row


def test_earlier_same_event_outcomes_cannot_train_current_model(db, monkeypatch):
    o = offer()
    row = record(o)
    bind(db, o).attach(row, o, None)
    key = vp._offer(row, row["volume_prices"])
    entry = vp.pt.Outcome(key, 31, vp.mr._at(LATE))
    prior = {key.cohort: {("e", "p"): entry}}
    monkeypatch.setattr(vp, "_history", lambda *args: prior)
    row = record(o)
    bind(db, o).attach(row, o, None)
    assert row["volume_prices"]["prior"]["calibrated"] == [0, 0]
