"""CFB full-game QB form from existing player logs, without a grading decision."""

from copy import deepcopy
import json
import time
import pytest

import workspace_newsports as web
from history_point import cfb_usage as usage, cfb_usage_features as features, cfb_form
from sports.new_sports import member, identity, member_research, store, period_model
from sports.tests.test_usage_trials_1214 import _fixture, T, stamp


@pytest.fixture(autouse=True)
def enabled(monkeypatch):
    for key in (
        "SCOUT_CFB_USAGE_FORM",
        "SCOUT_CFB_USAGE_PASS_YDS",
        "SCOUT_CFB_USAGE_PASS_RUSH_YDS",
        "SCOUT_CFB_PRICE_FORM",
    ):
        monkeypatch.setenv(key, "1")


def build(tmp_path, monkeypatch, market="pass_yds", *, dual=False, source_age=10, invalid=None):
    fixtures, doc, box = _fixture(tmp_path, "cfb")
    base = tmp_path / "cfb"
    offer = doc["rows"][0]["offer"]
    offer.update(stat=market, line=204.5, player="Player Fixture", role="QB")
    events, players = fixtures
    for folder, name, content in (
        ("calendar", "today", {"events": events}),
        ("rosters", "11", {"players": players}),
    ):
        (base / folder).mkdir(exist_ok=True)
        (base / folder / (name + ".json")).write_text(json.dumps(dict(content, observed_at=stamp(0))))
    boxes = []
    for i in range(1, 8):
        record = box(7 * i, 0, -7 * 24 * i + 5)
        record["stats"] = dict(
            pass_att=42 - i * 3,
            pass_cmp=26 - i * 2,
            pass_yds=295 - 17 * i,
            rush_att=3 + i,
            rush_yds=4 * i - 12,
        )
        if invalid:
            invalid(record, i)
        boxes.append(record)
    store.append(base / "history.db", boxes)
    offers = [offer]
    if dual:
        offers.append(dict(offer, offer_id="other", stat="pass_rush_yds"))
    (base / "offers.json").write_text(json.dumps(dict(sport="cfb", offers=offers, built_at=stamp(0))))
    monkeypatch.setattr(member, "source_success", lambda *_: T.timestamp() - source_age)
    doc = member.build(tmp_path, "cfb", now=T)
    return doc, fixtures


def unpack(root, row):
    base = root / "cfb"
    at = stamp(0)
    events, players = member_research.discover.load(base, at)
    proof = identity.resolve(row["offer"], events, players, now=at)
    prior = store.history(base / "history.db", "cfb", proof["player_id"], 40, as_of=at)
    return proof, prior


def test_worker_member_and_prior_receipt_unchanged(tmp_path, monkeypatch):
    doc, fixtures = build(tmp_path, monkeypatch, dual=True)
    assert len(doc["rows"]) == 2
    source = deepcopy(doc)
    for row in doc["rows"]:
        assert web._row_problem(row, "cfb", T.timestamp()) is None
        record = web._record(row, "cfb")
        point = record["point_estimate"]
        control = row["research_log"]["point"]
        assert control["model"] == "history-p1" and point["reference"] == control
        assert point["model"] == usage.VERSION and point["projection"] != control["projection"]
        assert point["version"] == usage.VERSION_SHA and point["n"] == control["n"] == 7
        assert record["research_only"] and not record["slip_ok"] and "forecast" not in row
        assert all(
            record["scout"][key] is None
            for key in ("side", "grade", "units", "projection", "p_side", "p_over", "p_under", "forecast_at")
        )
    assert source == doc
    monkeypatch.setenv("SCOUT_CFB_USAGE_FORM", "0")
    without = member.build(tmp_path, "cfb", now=T)
    for r in source["rows"]:
        assert r["research_log"].pop("cfb_usage")
    assert without["rows"] == source["rows"]


@pytest.mark.parametrize("market", ["pass_yds", "pass_rush_yds"])
def test_usage_sample_included_without_changing_control(tmp_path, monkeypatch, market):
    doc, fixtures = build(tmp_path, monkeypatch, market)
    (row,) = doc["rows"]
    prior = deepcopy(row)
    prior["research_log"].pop("cfb_usage")
    verify = period_model.history_pair(tmp_path / "cfb", "cfb", doc, known=fixtures)
    assert verify(row) == verify(prior)
    monkeypatch.setenv("SCOUT_CFB_USAGE_" + market.upper(), "0")
    assert web._record(row, "cfb") == web._record(prior, "cfb")


@pytest.mark.parametrize(
    "field",
    [
        "future_observed",
        "future_import",
        "early_known",
        "bad_revision",
        "changed_attempts",
        "missing_aux",
        "duplicate",
        "unplayed",
        "other_period",
        "other_source",
        "same_event",
        "tampered_log",
        "mixed_player",
        "new_opponent",
        "unbound",
        "wrong_team",
        "stale_check",
        "other_start",
        "source_lock",
        "substitution",
        "late",
        "decision",
        "side_unknown",
        "expired",
        "quote_differs",
        "stale_forecast",
        "provider",
        "different_offer",
        "missing_teams",
        "old_trial",
    ],
)
def test_worker_rejects_invalid_evidence(tmp_path, monkeypatch, field):
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    log = row["research_log"]
    del log["cfb_usage"]
    proof, history = unpack(tmp_path, row)
    r = next(h for h in history if "pass_yds" in h["stats"])
    as_of = stamp(0)
    if field == "future_observed":
        r.update(observed_at=stamp(1))
    elif field == "future_import":
        r.update(imported_at=stamp(1))
    elif field == "early_known":
        r.update(known_at=r["start"])
    elif field == "bad_revision":
        r.update(_revision="bad")
    elif field == "changed_attempts":
        r["stats"]["pass_att"] += 1
    elif field == "missing_aux":
        del r["stats"]["pass_cmp"]
    elif field == "duplicate":
        history.append(deepcopy(r))
    elif field == "unplayed":
        r["context"]["did_not_play"] = True
    elif field == "other_period":
        r["scope"] = "q1"
    elif field == "other_source":
        r["source"] = "wrong"
    elif field == "same_event":
        r["event_id"] = log["event_id"]
    elif field == "tampered_log":
        log["games"][0][3] += 1
    elif field == "mixed_player":
        r["player_id"] = "cfb:espn:other"
    elif field == "new_opponent":
        proof["opponent_id"] = proof["team_id"]
    elif field == "unbound":
        proof.update(resolved=False)
    elif field == "wrong_team":
        proof["source"] = "mlb"
    elif field == "stale_check":
        proof["checked_at"] = stamp(-9)
    elif field == "other_start":
        proof["source_start"] = stamp(2)
    elif field == "source_lock":
        row["source_lock"] = stamp(2)
    elif field == "substitution":
        log["prior_only"] = True
    elif field == "late":
        log["late_roster_at"] = stamp(1)
    elif field == "decision":
        row["forecast"] = {"projection": 1.0}
    elif field == "side_unknown":
        row["offer"]["sides"] = {}
    elif field == "expired":
        row["quote"]["expires_at"] = stamp(0)
    elif field == "quote_differs":
        row["quote"]["missing_reason"] = "quote_differs"
    elif field == "stale_forecast":
        row["quote"]["missing_reason"] = "forecast_stale"
    elif field == "provider":
        row["offer"]["player_id"] = "cfb:prizepicks:other"
    elif field == "different_offer":
        row["offer"]["offer_id"] = "other"
    elif field == "missing_teams":
        del proof["team_id"]
    elif field == "old_trial":
        as_of = stamp(-72)
    assert usage.attach([(row, proof, history)], as_of, 5000, time.monotonic() + 1) == 0
    assert "cfb_usage" not in log


def test_rechecked_receipt_bound_to_exact_terms(tmp_path, monkeypatch):
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    proof, history = unpack(tmp_path, row)
    log = row["research_log"]
    row["link"] = {k: proof[k] for k in ("player_id", "event_id")}
    row["quote"]["missing_reason"] = "quote_differs"
    del log["cfb_usage"]
    assert "point_estimate" not in web._record(row, "cfb")
    cfb_form.bind(row, log, stamp(0), proof)
    assert cfb_form.verified(row)
    assert usage.attach([(row, proof, history)], stamp(0), 5000, time.monotonic() + 2) == 1
    assert cfb_form.verified(row)
    previous = web._record(row, "cfb")["point_estimate"]
    assert previous["model"] == usage.VERSION
    monkeypatch.setenv("SCOUT_CFB_PRICE_FORM", "0")
    assert "point_estimate" not in web._record(row, "cfb")
    monkeypatch.setenv("SCOUT_CFB_PRICE_FORM", "1")
    row["offer"]["line"] += 0.5
    assert "point_estimate" not in web._record(row, "cfb")
    cfb_form.bind(row, log, stamp(0), proof)
    assert web._record(row, "cfb")["point_estimate"] == log["point"]
    assert usage.attach([(row, proof, history)], stamp(0), 5000, time.monotonic() + 2) == 1
    assert web._record(row, "cfb")["point_estimate"]["projection"] == previous["projection"]


@pytest.mark.parametrize(
    "fault", ["measure", "model", "proof", "date", "start", "sides", "revision", "link", "expired"]
)
def test_tampering_never_shows_the_trial(tmp_path, monkeypatch, fault):
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    log = row["research_log"]
    if fault == "measure":
        log["cfb_usage"][2] += 10
    elif fault == "model":
        log["cfb_usage"][0] = "other"
    elif fault == "proof":
        log["cfb_usage"][3] = "other"
    elif fault == "date":
        log["cfb_usage"][1] = stamp(-24)
    elif fault == "start":
        row["offer"]["start"] = stamp(7)
    elif fault == "sides":
        del row["offer"]["sides"]["under"]
    elif fault == "revision":
        row["offer"]["revision"] = "b" * 64
    elif fault == "link":
        row["link"] = {"event_id": "cfb:espn:other"}
    elif fault == "expired":
        row["quote"]["expires_at"] = stamp(0)
    assert web._record(row, "cfb").get("point_estimate", {}).get("model") != usage.VERSION


def test_malformed_fit_and_no_spare_room_keep_form(tmp_path, monkeypatch):
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    packet = row["research_log"].pop("cfb_usage")
    proof, history = unpack(tmp_path, row)
    assert usage.attach([(row, proof, history)], stamp(0), 150, time.monotonic() + 2) == 0
    assert usage.attach([(row, proof, history)], stamp(0), 100000, time.monotonic()) == 0
    monkeypatch.setattr(usage, "FIT_SHA", "x")
    other = member.build(tmp_path, "cfb", now=T)
    assert other["rows"] == [row]
    assert usage.VERSION_SHA == packet[0] and usage.FIT_SHA != packet[0]


def test_stale_and_non_qb_do_not_capture(tmp_path, monkeypatch):
    d, _ = build(tmp_path, monkeypatch, market="rush_yds")
    (row,) = d["rows"]
    assert "cfb_usage" not in row["research_log"]
    assert web._record(row, "cfb")["point_estimate"]["model"] == "history-p1"
    monkeypatch.setattr(member, "source_success", lambda *_: T.timestamp() - member.SOURCE_MAX_AGE_S - 1)
    (row,) = member.build(tmp_path, "cfb", now=T)["rows"]
    assert "research_log" not in row


def test_prior_workload_affects_only_the_new_estimate(tmp_path, monkeypatch):
    doc, _ = build(tmp_path, monkeypatch)
    (row,) = doc["rows"]
    history = unpack(tmp_path, row)[1]
    h = [g for g in history if "pass_yds" in g["stats"]]
    p1 = row["research_log"]["point"]["projection"]
    k = "pass_yds"
    fit = usage._read()[k]
    old = features.apply(k, p1, features.design(k, h, p1), fit)
    assert old == row["research_log"]["cfb_usage"][2]
    h[0]["stats"]["pass_att"] += 5
    updated = features.apply(k, p1, features.design(k, h, p1), fit)
    assert updated != old and p1 == row["research_log"]["point"]["projection"]
    h[0]["stats"].pop("pass_cmp")
    assert features.design(k, h, p1) is None
