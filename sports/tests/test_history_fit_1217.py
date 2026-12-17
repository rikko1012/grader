"""Regression tests for the independently locked opportunity weights."""

from copy import deepcopy

import pytest

from forecast_feedback import opportunity as op
from sports.new_sports import forecast, store
from sports.new_sports import history_fit_1217 as fit
from sports.new_sports import workload_recovery as retry
from sports.tests.test_ns_deployment_1217 import _pairs, _source
from sports.tests.test_workload_1214 import BASE

SPORTS = tuple(fit.features.SPECS)
AT = op.ts(fit.REGISTERED) + 1200


def fixture(sp):
    f, rows = _source(sp)

    def tick(x):
        if type(x) is str and "T" in x and x.startswith("2026-"):
            return op.iso(op.ts(x) + AT - BASE)
        if type(x) is list:
            return list(map(tick, x))
        if type(x) is dict:
            return {k: tick(v) for k, v in x.items()}
        return x

    f = tick(f)
    rows = tick(rows)
    if sp == "mlb":
        for r in rows:
            r["context"]["batting_order"] = "300"
    f["quote_hash"] = forecast._digest(f["quote"])
    return f, rows


@pytest.mark.parametrize("sport", SPORTS)
def test_late_and_unrelated_results_cannot_change_counts(sport):
    f, rows = fixture(sport)
    original = deepcopy(rows)
    control = fit.prediction(f, rows)
    assert rows == original
    assert control and control["candidate"] > 0
    assert control["candidate_version"] == fit.VERSION
    assert not {"stake", "grade", "letter", "slip_ok"} & control.keys()
    assert control["baseline"] == f["projection"]
    bad0 = dict(rows[0], event_id="prior-event", start=op.iso(AT - 100), known_at=op.iso(AT - 25))
    additions = [
        bad0,
        dict(rows[0], known_at=op.iso(AT + 12)),
        dict(rows[0], observed_at=op.iso(AT + 10)),
        dict(rows[0], imported_at=op.iso(AT + 30)),
        dict(rows[0], event_id=f["event_id"]),
        dict(rows[0], player_id="a stranger"),
        dict(rows[0], sport="other"),
    ]
    for q in additions:
        assert fit.prediction(f, rows + [q]) == control
    with pytest.raises(ValueError, match="ambiguous"):
        fit.prediction(f, rows + [deepcopy(rows[-1])])
    assert fit.prediction(dict(f, inputs_hash=""), rows) is None
    assert fit.prediction(dict(f, market="unseen"), rows) is None
    assert fit.prediction(dict(f, forecast_at=op.iso(AT - 1201)), rows) is None
    assert fit.prediction(dict(f, period="half_1"), rows) is None
    assert fit.prediction(dict(f, quote=dict(f["quote"], sides=["over"])), rows) is None
    assert fit.prediction(dict(f, identity=dict(f["identity"], resolved=False)), rows) is None
    assert fit.prediction(dict(f, line=f["line"] + 1), rows) is None


@pytest.mark.parametrize("sport", SPORTS)
def test_separate_first_receipt_survives_restart(tmp_path, sport, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    monkeypatch.setenv("SCOUT_LINE_FEEDBACK", "0")
    f, rows = fixture(sport)
    store.append(tmp_path / sport / "history.db", rows)
    assert forecast.capture(tmp_path / forecast.DB_NAME, f, captured_at=op.iso(AT + 1)) == "inserted"

    def capture():
        return fit.capture(tmp_path, budget=1, clock=lambda: AT + 8)

    assert retry.capture_deployment(tmp_path, budget=0.8, clock=lambda: AT + 5)["forecast"] == 1
    old = _pairs(tmp_path)
    assert len(old) == 1
    monkeypatch.setenv("SCOUT_RATE_SHAPE", "0")
    assert capture() == {}
    monkeypatch.setenv("SCOUT_RATE_SHAPE", "1")
    assert capture()["forecast"] == 1
    assert not capture()
    pairs = _pairs(tmp_path)
    assert len(pairs) == 2 and old[0] in pairs
    candidate = next(row for row in pairs if row["candidate_version"] == fit.VERSION)
    assert candidate["candidate"] > 0 and candidate["locator"] == old[0]["locator"]
    assert candidate["ref"] == old[0]["ref"]
    assert op.ts(candidate["issued"]) == AT + 8 and candidate["tail_method"] == "pmf_rate_shape"


def test_weights_line_endings_and_corruption():
    raw = fit.WEIGHTS.read_bytes().replace(b"\r\n", b"\n")
    assert fit._read(raw) == fit._read(raw.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="weights changed"):
        fit._read(raw + b" ")
    for sp, market in fit.artifact()["weights"].items():
        assert set(market) == set(fit.features.SPECS[sp])
        assert all(v["events"] >= 30 and v["n"] >= 100 for v in market.values())


def test_conditional_on_appearance_and_history():
    f, rows = fixture("mlb")
    assert fit.candidate(f, rows)["evidence"]["condition"] == "if_starting"
    for row in rows:
        row["context"]["batting_order"] = "301"
    assert fit.candidate(f, rows)["missing"] == "start_not_supported"
    f, rows = fixture("cbb")
    assert fit.candidate(f, rows[:4])["missing"] == "thin_history"
    assert fit.candidate(f, rows) == fit.candidate(dict(f, line=f["line"] + 10), list(reversed(rows)))


def test_learner_reacts_to_opportunity_and_has_per_sport_switch(monkeypatch):
    f, rows = fixture("nhl")
    a = fit.candidate(f, rows)
    rows[0]["stats"]["shots_on_goal"] += 3
    assert a["candidate"] != fit.candidate(f, rows)["candidate"]
    monkeypatch.setenv("SCOUT_RATE_SHAPE_NHL", "0")
    assert fit.prediction(f, rows) is None
    assert fit.eligible("cbb", "points")
    assert not fit.eligible("cod", "kills")
