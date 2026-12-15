"""Private CFB team-share trial. No model joins, picks or changes to the member file."""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from forecast_feedback import cfb_receipts as contract
from forecast_feedback import event_clock
from forecast_feedback import opportunity as op
from forecast_feedback import workload_evidence as owner
from scripts.opportunity_report import evaluate
from sports.new_sports import cfb_receiving as model
from sports.new_sports import cfb_receiving_trial as trial
from sports.new_sports import member, settle, splits, store
from sports.new_sports import period_model as proof
from sports.tests.test_usage_trials_1214 import T, _fixture, stamp


def test_registration():
    data = (
        (Path(__file__).resolve().parents[2] / "gradecore/cfb_receiving_1215.json")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    assert hashlib.sha256(data).hexdigest() == contract.PROTOCOL
    assert json.loads(data)["registered"] == contract.REGISTERED and json.loads(data)["parent"] == op.PROTOCOL


def _example(root, scope="full_game", stat="rec", group="two_sided"):
    fixtures, doc, box = _fixture(root, "cfb")
    path = root / "cfb"
    row = doc["rows"][0]
    o, log = row["offer"], row["research_log"]
    fixtures[0][0]["id"] = log["event_id"] = "cfb:espn:8675309"
    if group != "two_sided":
        o.update(
            platform="underdog",
            player_id="cfb:underdog:p",
            event_id="cfb:underdog:g",
            sides={group: {"multiplier": 0.8}},
        )
        row["row_id"] = member.row_id("cfb", "underdog", o["offer_id"])
    o.update(scope=scope, stat=stat, line=3.5 if stat == "rec" else 0.5)
    row["no_forecast"] = member.coverage("cfb", stat, scope)
    log.update(scope=scope, stat=stat)
    games = []
    for i, (count, attempts, catches, yards) in enumerate(
        ((14, 25, 6, 98), (21, 31, 4, -2), (27, 42, 8, 110), (18, 26, 3, 53)), 1
    ):
        a = box(i, 54, -24 * i + 6)
        a["stats"].update(rec=catches, rec_yds=yards, rec_td=1)
        b = dict(a, player_id="cfb:espn:124", stats={"rec": count - catches, "rec_yds": 134, "rec_td": 1})
        qb = dict(
            a,
            player_id="cfb:espn:125",
            stats={"pass_att": attempts - 2, "pass_cmp": count - 1, "pass_yds": yards + 116, "pass_td": 2},
        )
        backup = dict(
            a, player_id="cfb:espn:126", stats={"pass_att": 2, "pass_cmp": 1, "pass_yds": 18, "pass_td": 0}
        )
        rush = dict(a, player_id="cfb:espn:127", stats={"rush_att": 7, "rush_yds": 29})
        rival = dict(
            a,
            player_id="cfb:espn:128",
            team="RIV",
            opponent="AL",
            context={"completed": True, "opponent_id": "11"},
            stats={"rush_att": 4},
        )
        store.append(path / "history.db", [a, b, qb, backup, rush, rival])
        observed = a["stats"][stat]
        if scope != "full_game":
            extras = {"rec": [3, 1, 2, 0][i - 1], "rec_yds": [18, -4, 11, 0][i - 1], "rec_td": [1, 0, 0, 0][i - 1]}
            values = {scope + ":" + k: v for k, v in extras.items()}
            store.append(path / "splits" / "history.db", [splits._detail(a, values, a["observed_at"])])
            log["verified_splits"] = True
            observed = extras[stat]
        games.append([a["event_id"], a["start"], a["opponent"], observed])
    log["games"] = games
    row["meetings"] = deepcopy(games)
    log["point"] = proof.history_point.estimate(
        [(g[0], g[1], g[3]) for g in games], log["event_id"], before=stamp(0)
    )
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))

    def play(value, hour, offset=3):
        game = box(0, 5, hour, offset)
        game["event_id"] = log["event_id"]
        game["stats"].update(rec=4, rec_td=1, rec_yds=42)
        if scope == "full_game":
            game["stats"][stat] = value
        store.append(path / "history.db", [game])
        if scope != "full_game":
            store.append(
                path / "splits" / "history.db",
                [splits._detail(game, {scope + ":" + stat: value}, game["observed_at"])],
            )

    return fixtures, doc, play


def _run(root, fixtures, hour=0):
    return trial.run(root, known=fixtures, clock=lambda: T + timedelta(hours=hour))


@pytest.mark.parametrize(
    "scope,stat,group",
    [
        ("full_game", "rec", "two_sided"),
        ("full_game", "rec_yds", "two_sided"),
        ("first_half", "rec", "over"),
        ("q1", "rec_yds", "under"),
        ("first_half", "rec_td", "over"),
    ],
)
def test_current_control_progress_and_corrections(tmp_path, monkeypatch, scope, stat, group):
    monkeypatch.setenv("RENDER_SERVICE_ID", "unit-test")
    root = tmp_path / "new_sports"
    fixtures, doc, play = _example(root, scope, stat, group)
    control = doc["rows"][0]["research_log"]["point"]["projection"]
    path = root / "cfb"
    frozen = (path / member.SNAPSHOT_NAME).read_bytes()
    out = _run(root, fixtures)
    assert out.get("forecast") == 1, out
    assert _run(root, fixtures).get("seen") == 1
    assert not (path / op.FILE).exists()
    query = {"basis": contract.BASIS, "sport": "cfb"}
    assert owner.sports(SimpleNamespace(query=query, role="member"), tmp_path)[0] == 403
    assert owner.response(path, "cfb", {"basis": "period"})[1]["status"] == "no_capture"
    status, page = owner.sports(SimpleNamespace(query=query, role="admin"), tmp_path)
    assert status == 200
    row = page["rows"][0]["row"]
    assert contract.valid(row)
    assert row["baseline"] == control and row["candidate_version"] == trial.VERSION + ":" + group
    assert row["evidence"]["games"] == 4
    assert row["evidence"]["observed_catches"] == (21 if scope == "full_game" else 6)
    assert not {"slip_ok", "grade", "units", "candidate_over", "chance"} & row.keys()
    attempts = sum(x * 2 ** (-i / 4) for i, x in enumerate((25, 31, 42, 26))) / sum(
        2 ** (-i / 4) for i in range(4)
    )
    players = (6, 4, 8, 3) if scope == "full_game" else (3, 1, 2, 0)
    expected = sum(x * 2 ** (-i / 3) for i, x in enumerate(players)) / sum(
        x * 2 ** (-i / 3) for i, x in enumerate((14, 21, 27, 18))
    )
    rate = sum(g[3] for g in doc["rows"][0]["research_log"]["games"]) / sum(players)
    assert row["candidate"] == round(attempts * 80 / 124 * expected * rate, 6)
    event = dict(fixtures[0][0], observed_at=stamp(1))
    assert event_clock.log_schedule(path / contract.STORE, "cfb", [event], clock=lambda: op.ts(stamp(1))) == 1
    for hour, value, offset, status in ((7, 0, 3, "played"), (10, 1, 3, "played"), (13, 1, 4, "pending")):
        play(value, hour, offset)
        _run(root, fixtures, hour + 1)
        page = owner.response(path, "cfb", query)[1]
        current = page["rows"][0]
        assert current["row"] == row and current["result"]["status"] == status
        result = evaluate([page], now=op.ts(stamp(hour + 2)))
        summary = result["groups"][0]
        assert (
            not result["automatic_release"]
            and not summary["projection_review"]
            and not summary["probability_review"]
        )
        assert summary["offered_side"] == group
        if status == "played":
            assert summary["played"] == 1 and summary["mae"]["candidate"] == abs(row["candidate"] - value)
            page["rows"][0]["result"].pop("timing")
            held = evaluate([page], now=op.ts(stamp(hour + 2)))["groups"][0]
            assert held["played"] == 0 and held["timing_unconfirmed"] == 1
        else:
            assert summary["played"] == 0
    assert frozen == (path / member.SNAPSHOT_NAME).read_bytes()
    with pytest.raises(ValueError, match="unexpected receiving"):
        evaluate([dict(page, basis="history")], now=op.ts(stamp(16)))


@pytest.mark.parametrize(
    "case",
    [
        "missing_qb",
        "incomplete_receiver",
        "missing_receiver",
        "lateral",
        "rush_only",
        "duplicate",
        "wrong_event",
        "unavailable",
        "wrong_team_id",
        "wrong_opp",
        "late_import",
        "conflicting_start",
    ],
)
def test_unreconciled_teams_are_omitted(tmp_path, case):
    _, doc, _ = _example(tmp_path)
    eid, start, opp, _ = doc["rows"][0]["research_log"]["games"][0]
    boxes = settle.event_rows(tmp_path / "cfb" / "history.db", "cfb", eid, stamp(0))
    assert model.team_box(boxes, eid, start, "11", "AL", opp, T)["totals"]["pass_att"] == 25
    p = {x["player_id"].split(":")[-1]: x for x in boxes}
    if case == "missing_qb":
        boxes.remove(p["125"])
    if case == "incomplete_receiver":
        del p["124"]["stats"]["rec_yds"]
    if case == "missing_receiver":
        boxes.remove(p["124"])
    if case == "lateral":
        p["127"]["stats"].update(rec=0, rec_yds=1, rec_td=0)
    if case == "rush_only":
        p["123"]["stats"] = {"rush_att": 3}
    if case == "duplicate":
        boxes.append(p["125"])
    if case == "wrong_event":
        p["124"]["event_id"] = "cfb:espn:other"
    if case == "unavailable":
        p["126"]["known_at"] = stamp(1)
    if case == "wrong_team_id":
        p["128"]["context"]["opponent_id"] = "99"
    if case == "wrong_opp":
        p["125"]["opponent"] = "OTHER"
    if case == "late_import":
        p["125"]["imported_at"] = stamp(1)
    if case == "conflicting_start":
        p["127"]["start"] = stamp(-50)
    assert model.team_box(boxes, eid, start, "11", "AL", opp, T) is None


def test_abstention_is_first_and_later_quote_cannot_replace_it(tmp_path):
    fixtures, doc, _ = _example(tmp_path)
    path = tmp_path / "cfb"
    for i in [1, 2]:
        first = next(
            r
            for r in settle.event_rows(path / "history.db", "cfb", f"cfb:espn:{i}", stamp(0))
            if r["player_id"] == "cfb:espn:125"
        )
        first = {k: v for k, v in first.items() if not k.startswith("_")}
        first.update(observed_at=stamp(-1), known_at=stamp(-1))
        first["stats"].pop("pass_cmp")
        store.append(path / "history.db", [first])
    out = _run(tmp_path, fixtures)
    assert out.get("missing:short_verified_team_history") == 1, out
    row = doc["rows"][0]
    row["offer"]["revision"] = "changed"
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    assert _run(tmp_path, fixtures).get("seen") == 1
    page = owner.response(path, "cfb", {"basis": "receiving"})[1]
    assert len(page["rows"]) == 1 and page["rows"][0]["row"]["candidate"] is None


@pytest.mark.parametrize(
    "case",
    [
        "zero_budget",
        "expired",
        "disabled",
        "clock",
        "identity",
        "changed_log",
        "postlock",
        "stale",
        "prior",
        "held",
        "unverified_period",
        "other_sport",
        "duplicate",
        "already_modelled",
        "budget_cap",
    ],
)
def test_no_bypass(tmp_path, monkeypatch, case):
    fixtures, doc, _ = _example(tmp_path, "q1", "rec", "over")
    row = doc["rows"][0]
    path = tmp_path / "cfb"
    if case == "zero_budget":
        assert trial.run(tmp_path, budget=0, clock=lambda: T, known=fixtures) == {}
        return
    if case == "expired":
        row["quote"]["expires_at"] = stamp(0)
    if case == "disabled":
        monkeypatch.setenv("SCOUT_CFB_RECEIVING", "0")
    if case == "clock":
        row["offer"]["observed_at"] = stamp(1)
    if case == "identity":
        fixtures[1][0]["team_id"] = 42
    if case == "changed_log":
        row["research_log"]["games"][0][3] += 3
    if case == "postlock":
        row["offer"]["start"] = stamp(0)
    if case == "stale":
        doc["built_at"] = stamp(-1)
    if case == "prior":
        doc["built_at"] = "2026-12-14T16:00:00+00:00"
    if case == "held":
        row["quote"]["missing_reason"] = "quote_differs"
    if case == "unverified_period":
        row["research_log"]["verified_splits"] = False
    if case == "other_sport":
        row["offer"]["sport"] = "nhl"
    if case == "duplicate":
        doc["rows"].append(deepcopy(row))
    if case == "already_modelled":
        row["forecast"] = {"projection": 2}
    if case == "budget_cap":
        monkeypatch.setattr(trial, "MAX_EVENTS", 1)
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    result = _run(tmp_path, fixtures)
    if case == "budget_cap":
        assert result["event_reads"] == 1 and result["deferred"] == 1
    assert not (path / contract.STORE / op.FILE).exists()


def test_bound_large_board_and_owner_pages_by_version(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "unit-test")
    fixtures, doc, _ = _example(tmp_path)
    path = tmp_path / "cfb"
    row = doc["rows"][0]
    for i in range(1332):
        other = deepcopy(row)
        other["offer"]["offer_id"] = str(i)
        other["row_id"] = member.row_id("cfb", "prizepicks", str(i))
        doc["rows"].append(other)
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    initial = _run(tmp_path, fixtures)
    assert 0 < initial["forecast"] <= trial.MAX_PAIRS
    assert initial["deferred"] >= 1333 - trial.MAX_PAIRS
    assert initial["event_reads"] == 4 and initial["cache_hits"] > 0
    monkeypatch.setattr(owner, "LIMIT", 1)
    q = {"basis": contract.BASIS}
    code, first = owner.response(path, "cfb", q)
    assert code == 200 and len(first["rows"]) == 1 and first["next"]
    assert owner.response(path, "nhl", q)[0] == 400
    assert owner.response(path, "cfb", {"basis": "period", "cursor": first["next"]})[0] == 400
    assert owner.response(path, "cfb", {**q, "cursor": "bogus"})[0] == 400
    with pytest.raises(ValueError, match="incomplete"):
        evaluate([first], now=op.ts(stamp(1)))
    # Two distinct candidate hashes must never be evaluated in one cohort.
    monkeypatch.setattr(trial, "VERSION", "cfb-receiving-1@" + "a" * 20)
    doc["rows"] = [row]
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    assert _run(tmp_path, fixtures)["forecast"] == 1
    monkeypatch.setattr(owner, "LIMIT", 48)
    pages = []
    while True:
        code, page = owner.response(path, "cfb", q)
        assert code == 200
        pages.append(page)
        if not page["next"]:
            break
        q["cursor"] = page["next"]
    report = evaluate(pages, now=op.ts(stamp(1)))
    assert sorted(g["offers"] for g in report["groups"]) == [1, initial["forecast"]]
