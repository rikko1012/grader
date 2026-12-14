"""Period-specific research forecasts must come from admissible inputs only."""

from copy import deepcopy
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from forecast_feedback import event_clock, opportunity as op, period_receipts as contract
from forecast_feedback.workload_evidence import response, sports
from scripts.opportunity_report import evaluate
from sports.new_sports import member, period_model as proof, period_workload as pw, splits, store, usage_trials
from sports.tests.test_usage_trials_1214 import T, stamp, _fixture


def test_protocol():
    path = Path(__file__).resolve().parents[2] / "gradecore/verified_period_1214.json"
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == contract.PROTOCOL
    d = json.loads(raw)
    assert d["registered"] == contract.REGISTERED and d["parent"] == op.PROTOCOL


def _example(root, sport, group, field):
    facts, doc, box = _fixture(root, sport)
    path = root / sport
    row = doc["rows"][0]
    o, log = row["offer"], row["research_log"]
    old = log["event_id"]
    facts[0][0]["id"] = log["event_id"] = old.replace(":next", ":8675309")
    if group != "two_sided":
        o.update(
            platform="underdog",
            player_id=sport + ":underdog:p",
            event_id=sport + ":underdog:g",
            sides={group: {"multiplier": 0.81}},
        )
        row["row_id"] = member.row_id(sport, "underdog", o["offer_id"])
    if field:
        period, stat = field.split(":")
        o.update(stat=stat, scope=period, line=2.5 if stat.endswith("_yds") else 0.5)
        row["no_forecast"] = member.coverage(sport, stat, period)
        log.update(stat=stat, scope=period, verified_splits=True)
        base = store.history(path / "history.db", sport, log["player_id"], 40, as_of=stamp(0))
        values = [7, 0, -2, 12] if stat.endswith("_yds") else [0, 1, 0, 0]
        detail = [splits._detail(r, {field: v}, r["observed_at"]) for r, v in zip(base, values)]
        store.append(path / "splits" / "history.db", detail)
        for g, x in zip(log["games"], values):
            g[3] = x
        row["meetings"] = deepcopy(log["games"])
    log["point"] = proof.history_point.estimate(
        [(g[0], g[1], g[3]) for g in log["games"]], log["event_id"], before=stamp(0)
    )
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))

    def play(value, hour):
        whole = box(0, 77 if sport == "cfb" else -1, hour, 3)
        whole["event_id"] = log["event_id"]
        store.append(path / "history.db", [whole])
        if field:
            store.append(path / "splits" / "history.db", [splits._detail(whole, {field: value}, stamp(hour))])

    return facts, doc, play


def _run(root, known, offset=0):
    return usage_trials.run_one(
        root,
        known[0][0]["sport"],
        clock=lambda: T + timedelta(hours=offset),
        budget=5,
        known=known,
        supplemental=True,
    )


@pytest.mark.parametrize(
    "sport,group,field",
    [
        ("cfb", "over", "q1:rush_yds"),
        ("cfb", "under", "first_half:rush_yds"),
        ("cfb", "two_sided", "full_game:first_td_scorer"),
        ("nhl", "over", "full_game:first_goal_scorer"),
        ("nhl", "two_sided", "full_game:power_play_points"),
        ("nhl", "under", None),
        ("cfb", "two_sided", None),
    ],
)
def test_registered_end_to_end(tmp_path, monkeypatch, sport, group, field):
    monkeypatch.setenv("RENDER_SERVICE_ID", "test-only")
    root = tmp_path / "new_sports"
    fixtures, doc, play = _example(root, sport, group, field)
    path = root / sport
    before = (path / member.SNAPSHOT_NAME).read_bytes()
    run = _run(root, fixtures)
    assert run.get("forecast") == 1, run
    assert _run(root, fixtures).get("seen") == 1
    assert not (path / op.FILE).exists()
    q = {"basis": "period", "sport": sport}
    assert sports(SimpleNamespace(query=q, role="member"), tmp_path)[0] == 403
    assert response(path, sport, {"basis": "history"})[1]["status"] == "no_capture"
    status, page = sports(SimpleNamespace(query=q, role="admin"), tmp_path)
    assert status == 200
    (r,) = page["rows"]
    row = r["row"]
    assert contract.valid(row) and row["baseline"] == doc["rows"][0]["research_log"]["point"]["projection"]
    assert row["period"] == doc["rows"][0]["offer"]["scope"]
    assert not {"slip_ok", "grade", "units", "candidate_over", "chance"} & row.keys()
    if field and field.endswith("_scorer"):
        assert row["evidence"]["method"] == "binary_jeffreys" and 0 < row["candidate"] < 1
    if field and field.endswith("rush_yds"):
        assert 0 < row["candidate"] < 12
    event = dict(fixtures[0][0], observed_at=stamp(1))
    assert event_clock.log_schedule(path / contract.STORE, sport, [event], clock=lambda: op.ts(stamp(1))) == 1
    play(0, 7)
    _run(root, fixtures, 8)
    page = response(path, sport, q)[1]
    result = evaluate([page], now=op.ts(stamp(9)))
    (g,) = result["groups"]
    assert not result["automatic_release"] and not g["projection_review"] and not g["probability_review"]
    assert g["offered_side"] == group and g["played"] == 1 and g["events"] == 1
    assert g["timing_unconfirmed"] == 0 and g["actual_entry_roi"] is None
    if field:
        assert g["mae"]["candidate"] == abs(row["candidate"])
        play(1, 10)
        _run(root, fixtures, 11)
        new = response(path, sport, q)[1]
        assert new["rows"][0]["result"]["actual"] == 1
        assert new["rows"][0]["row"] == row
    with pytest.raises(ValueError, match="unexpected period"):
        evaluate([dict(page, basis="history")], now=op.ts(stamp(9)))
    with pytest.raises(ValueError, match="wrong period protocol"):
        evaluate([dict(page, period_protocol="")], now=op.ts(stamp(9)))
    page["rows"][0]["result"].pop("timing")
    (g,) = evaluate([page], now=op.ts(stamp(9)))["groups"]
    assert g["timing_unconfirmed"] == 1 and g["played"] == 0
    assert before == (path / member.SNAPSHOT_NAME).read_bytes()


@pytest.mark.parametrize(
    "problem",
    [
        "switched_off",
        "stale",
        "promo",
        "multiplier",
        "removed",
        "duplicate",
        "wrong_log",
        "special",
        "single_off",
        "bad_point",
        "not_a_book",
    ],
)
def test_no_unsafe_offer(tmp_path, monkeypatch, problem):
    facts, doc, _ = _example(tmp_path, "cfb", "over", "q1:rush_yds")
    row = doc["rows"][0]
    o = row["offer"]
    if problem == "switched_off":
        monkeypatch.setenv("SCOUT_VERIFIED_PERIOD", "0")
    if problem == "single_off":
        monkeypatch.setenv("SCOUT_OPPORTUNITY_ONE_SIDE", "0")
    if problem == "stale":
        row["quote"]["expires_at"] = stamp(0)
    if problem == "promo":
        o["promotional"] = True
    if problem == "multiplier":
        o["sides"]["over"]["multiplier"] = 0
    if problem == "removed":
        o["sides"]["over"]["offered"] = False
    if problem == "duplicate":
        doc["rows"].append(deepcopy(row))
    if problem == "wrong_log":
        row["research_log"]["games"][0][-1] = 80
    if problem == "special":
        o["variant"] = "demon"
    if problem == "bad_point":
        row["research_log"]["point"]["projection"] = 444
    if problem == "not_a_book":
        o["platform"] = "other"
    (tmp_path / "cfb" / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    assert not _run(tmp_path, facts).get("forecast")
    assert response(tmp_path / "cfb", "cfb", {"basis": "period"})[1]["status"] == "no_capture"
    assert response(tmp_path / "cfb", "nba", {"basis": "period"})[0] == 400


def test_no_false_denominator_or_new_role(tmp_path):
    facts, doc, _ = _example(tmp_path, "cfb", "over", "full_game:first_td_scorer")
    rec = proof.history_pair(tmp_path / "cfb", "cfb", doc, known=facts)(doc["rows"][0])
    log = doc["rows"][0]["research_log"]["games"]
    boxes = store.history(tmp_path / "cfb" / "history.db", "cfb", rec["players"][0], 40, as_of=stamp(0))
    assert pw.estimate(dict(rec, team_tag="OTHER"), log, boxes)["missing"] == "short_verified_workload"
    assert pw.estimate(rec, log, boxes + boxes[:1])["missing"] == "conflicting_box_revisions"
    assert pw.estimate(rec, log + [log[0]], boxes)["missing"] == "duplicate_observations"
    for box in boxes:
        box["stats"] = {"pass_att": 20, "pass_td": 5}
    assert pw.estimate(rec, log, boxes)["missing"] == "short_verified_workload"
    for box in boxes:
        box["stats"]["rec"] = 1
    assert set(pw.estimate(rec, log, boxes)["evidence"]["components"]) == {"rec"}
    boxes[0]["imported_at"] = stamp(1)
    assert pw.estimate(rec, log, boxes)["missing"] == "history_revision_changed"


def test_exact_formula_and_smoothing():
    vals = [(4, 0), (8, 1), (2, 0)]
    p, d = pw._kernel(vals, True)
    expected = (4 + 8 * 2 ** (-0.25) + 2 * 2 ** (-0.5)) / (1 + 2 ** (-0.25) + 2 ** (-0.5))
    weights = [2 ** (-i / 6) / (1 + abs(math.log((1 + x) / (1 + expected)))) for i, (x, _) in enumerate(vals)]
    n = sum(weights) ** 2 / sum(w**2 for w in weights)
    assert p == pytest.approx((weights[1] / sum(weights) * n + 0.5) / (n + 1))
    assert d["matches"] == 3
