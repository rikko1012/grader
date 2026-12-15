"""Full-team and exact-split requirements for the NHL power-play comparison."""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from forecast_feedback import event_clock
from forecast_feedback import nhl_receipts as contract
from forecast_feedback import opportunity as op
from forecast_feedback import workload_evidence as owner
from scripts.opportunity_report import evaluate
from sports.new_sports import member, splits, store
from sports.new_sports import nhl_power_play as model
from sports.new_sports import nhl_power_play_trial as trial
from sports.new_sports import period_model as proof
from sports.tests.test_usage_trials_1214 import T, stamp

EVENT = "nhl:nhl:2026020700"
PID = "nhl:nhl:123"
RIVAL = "nhl:nhl:223"
BASIS = {"sport": "nhl", "basis": contract.BASIS}


def test_registration():
    data = (
        (Path(__file__).resolve().parents[2] / "gradecore/nhl_power_play_1215.json")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    assert hashlib.sha256(data).hexdigest() == contract.PROTOCOL
    assert json.loads(data)["registered"] == contract.REGISTERED and json.loads(data)["parent"] == op.PROTOCOL
    assert op.ts(contract.COMMITTED) >= op.ts(contract.REGISTERED)


def _game(event, start, observed, away, home, goals, points=0):
    raw, details = [], []
    for side, (team, rival) in enumerate(((away, home), (home, away))):
        pp = 0 if side else goals
        for i in range(19):
            goalie = i == 18
            context = {
                "completed": True,
                "position": "G" if goalie else "C",
                "role": "goalie" if goalie else "skater",
                "home": bool(side),
                "season": 20262027,
            }
            scored = int(1 <= i <= pp)
            assists = 0 if side or i else points
            stats = {
                "minutes": 15,
                "goals": scored,
                "assists": assists,
                "points": scored + assists,
                "shots_on_goal": 1,
                "pp_goals": scored,
            }
            if goalie:
                allowed = goals if side else 0
                stats = {"minutes": 60, "saves": 18 - allowed, "shots_against": 18, "goals_allowed": allowed}
            idx = {11: 123, 42: 223, 55: 323, 66: 423}[team] + i
            row = {
                "sport": "nhl",
                "source": "nhl",
                "player_id": f"nhl:nhl:{idx}",
                "event_id": event,
                "start": stamp(start),
                "observed_at": stamp(observed),
                "known_at": stamp(observed),
                "team": team,
                "opponent": rival,
                "scope": "full_game",
                "context": context,
                "stats": stats,
            }
            raw.append(row)
            if not goalie:
                details.append(splits._detail(row, {model.SPLIT: scored + assists}, stamp(observed)))
    return raw, details


def _save(root, rows):
    raw, split = rows
    store.append(root / "nhl/history.db", raw)
    store.append(root / "nhl/splits/history.db", split)


def _example(root, group="two_sided", concessions=(2, 1, 0, 2), points=(1, 1, 0, 0)):
    scope, stat = "full_game", model.MARKET
    platform = "prizepicks" if group == "two_sided" else "underdog"
    sides = {"over": {}, "under": {}} if group == "two_sided" else {group: {"multiplier": 0.9}}
    offer = {
        "sport": "nhl",
        "player": "Player Fixture",
        "team": "AL",
        "opponent": "RIV",
        "teams": ["AL", "RIV"],
        "platform": platform,
        "player_id": f"nhl:{platform}:p",
        "event_id": f"nhl:{platform}:g",
        "start": stamp(3),
        "observed_at": stamp(0),
        "offer_id": "offer",
        "variant": "standard",
        "sides": sides,
        "stat": stat,
        "scope": scope,
        "line": 0.5,
        "revision": "a" * 64,
    }
    fixture = {
        "id": EVENT,
        "sport": "nhl",
        "source": "nhl",
        "start": stamp(3),
        "observed_at": stamp(0),
        "status": "scheduled",
        "teams": [{"id": 11, "aliases": ["AL"]}, {"id": 42, "aliases": ["RIV"]}],
        "context": {"season": 20262027, "game_type": 2, "venue": {"default": "Ice Arena"}},
    }
    person = {
        "id": PID,
        "sport": "nhl",
        "team_id": 11,
        "name": "Player Fixture",
        "role": "C",
        "observed_at": stamp(0),
    }
    roster = [person, dict(person, id=RIVAL, team_id=42, name="Opponent Fixture")]
    row = member._bare_row("nhl", member.row_id("nhl", platform, "offer"), offer, T)
    games = []
    for i, (n, value) in enumerate(zip((2, 1, 0, 1), points), 1):
        start = -24 * i
        game = _game(f"nhl:nhl:20260205{i:02d}", start, start + 4, 11, 55, n, value)
        _save(root, game)
        first = game[0][0]
        games.append([first["event_id"], first["start"], first["opponent"], value])
    for i, n in enumerate(concessions, 1):
        _save(root, _game(f"nhl:nhl:20260204{i:02d}", -24 * i, -24 * i + 4, 66, 42, n))
    point = proof.history_point.estimate([(g[0], g[1], g[3]) for g in games], EVENT, before=stamp(0))
    row.update(
        research_log={
            "player_id": PID,
            "event_id": EVENT,
            "stat": stat,
            "scope": scope,
            "verified_splits": True,
            "point": point,
            "games": games,
        },
        meetings=[],
    )
    doc = {"schema": member.SCHEMA, "sport": "nhl", "rows": [row], "feeds": {}, "built_at": stamp(0)}
    (root / "nhl" / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    return ([fixture], roster), doc


def _run(root, fixtures, hour=0):
    return trial.run(root, known=fixtures, clock=lambda: T + timedelta(hours=hour))


@pytest.mark.parametrize("group", ["two_sided", "over", "under"])
def test_private_receipts_and_results(tmp_path, monkeypatch, group):
    monkeypatch.setenv("RENDER_SERVICE_ID", "unit-test")
    root = tmp_path / "new_sports"
    fixtures, doc = _example(root, group)
    path = root / "nhl"
    frozen = (path / member.SNAPSHOT_NAME).read_bytes()
    report = _run(root, fixtures)
    assert report.get("forecast") == 1, report
    assert _run(root, fixtures).get("seen") == 1
    assert not (path / op.FILE).exists()
    assert owner.sports(SimpleNamespace(query=BASIS, role="member"), tmp_path)[0] == 403
    assert owner.response(path, "nhl", {"basis": "period"})[1]["status"] == "no_capture"
    status, page = owner.sports(SimpleNamespace(query=BASIS, role="admin"), tmp_path)
    assert status == 200
    row = page["rows"][0]["row"]
    assert contract.valid(row)
    assert row["baseline"] == doc["rows"][0]["research_log"]["point"]["projection"]
    assert row["candidate_version"] == trial.VERSION + ":" + group
    assert row["evidence"]["appearances"] == row["evidence"]["opponent_games"] == 4
    assert row["fixture"]["home"] == "42" and row["fixture"]["away"] == "11"
    assert row["fixture"]["venue"] == {"default": "Ice Arena"}
    assert not {"slip_ok", "grade", "units", "candidate_over", "chance"} & row.keys()
    w = [2 ** (-i / 4) for i in range(4)]
    own = 2 * w[0] + w[1] + w[3]
    conceded = 2 * w[0] + w[1] + 2 * w[3]
    assert row["candidate"] == round(0.5 * (own + conceded) / sum(w) * (w[0] + w[1]) / own, 6)
    assert row["candidate"] != row["baseline"]
    event = dict(fixtures[0][0], observed_at=stamp(1))
    assert event_clock.log_schedule(path / contract.STORE, "nhl", [event], clock=lambda: op.ts(stamp(1))) == 1
    for hour, value, status in ((8, 1, "played"), (12, 0, "played"), (16, 0, "pending")):
        game = _game(EVENT, 3, hour, 11, 42, 1, value)
        if status == "pending":
            game[0][-1]["stats"]["saves"] = 0
        _save(root, game)
        _run(root, fixtures, hour + 1)
        page = owner.response(path, "nhl", BASIS)[1]
        current = page["rows"][0]
        assert current["row"] == row and current["result"]["status"] == status
        report = evaluate([page], now=op.ts(stamp(hour + 2)))
        summary = report["groups"][0]
        assert (
            not report["automatic_release"]
            and not summary["projection_review"]
            and not summary["probability_review"]
        )
        assert summary["offered_side"] == group
        if status == "played":
            assert summary["played"] == 1 and summary["mae"]["candidate"] == abs(row["candidate"] - value)
        else:
            assert summary["played"] == 0
    assert frozen == (path / member.SNAPSHOT_NAME).read_bytes()
    with pytest.raises(ValueError, match="unexpected power-play"):
        evaluate([dict(page, basis="history")], now=op.ts(stamp(22)))


def _verified():
    eid = "nhl:nhl:2026020420"
    full, detail = _game(eid, -24, -20, 11, 42, 1, 1)
    for row in full + detail:
        row["_revision"] = op.digest(row)
    return full, detail, eid, T


@pytest.mark.parametrize(
    "case",
    (
        "no_goalie",
        "missing_box",
        "missing_split",
        "duplicate_split",
        "duplicate_skater",
        "late_import",
        "late_split",
        "late_known",
        "wrong_team",
        "wrong_venue",
        "wrong_season",
        "wrong_event",
        "wrong_start",
        "wrong_player",
        "no_ppg",
        "no_ppp",
        "bad_ppp",
        "extra_points",
        "extra_shot",
        "extra_goal",
        "bad_saves",
        "missing_minutes",
        "absent",
        "unbound",
        "wrong_binding",
        "half",
        "wrong_source",
        "exhibition",
        "goals_exceed_shots",
        "late_opponent_box",
        "reversed_split",
        "wrong_split_event",
        "unknown_goalie",
        "no_opponent_goalie",
    ),
)
def test_unreconciled_game(case):
    box, detail, event, at = _verified()
    assert model.game(box, detail, event, at)
    if case == "no_goalie":
        box.pop(18)
    elif case == "missing_box":
        box.pop(2)
    elif case == "missing_split":
        detail.pop()
    elif case == "duplicate_split":
        detail[-1] = detail[-2]
    elif case == "duplicate_skater":
        box[0] = box[1]
    elif case == "late_import":
        box[0]["imported_at"] = stamp(1)
    elif case == "late_split":
        detail[-1]["observed_at"] = stamp(1)
    elif case == "late_known":
        box[1]["known_at"] = stamp(1)
    elif case == "wrong_team":
        box[1]["team"] = 43
    elif case == "wrong_venue":
        box[-1]["context"]["home"] = False
    elif case == "wrong_season":
        box[0]["context"]["season"] = 20252026
    elif case == "wrong_event":
        box[0]["event_id"] = EVENT
    elif case == "wrong_start":
        box[0]["start"] = stamp(-23)
    elif case == "wrong_player":
        detail[1]["player_id"] = "nhl:nhl:999"
    elif case == "no_ppg":
        del box[0]["stats"]["pp_goals"]
    elif case == "no_ppp":
        detail[0]["stats"].pop(model.SPLIT)
    elif case == "bad_ppp":
        detail[0]["stats"][model.SPLIT] = 2
    elif case == "extra_points":
        for i in (2, 3):
            box[i]["stats"].update(assists=1, points=1)
            detail[i]["context"]["base"] = splits.binding(box[i])
            detail[i]["stats"][model.SPLIT] = 1
    elif case == "extra_shot":
        box[1]["stats"]["shots_on_goal"] += 1
    elif case == "extra_goal":
        box[-1]["stats"].update(goals_allowed=0, saves=18)
    elif case == "bad_saves":
        box[-1]["stats"]["saves"] = 110
    elif case == "missing_minutes":
        del box[0]["stats"]["minutes"]
    elif case == "absent":
        box[0]["context"]["did_not_play"] = True
    elif case == "unbound":
        detail[0]["context"].pop("base")
    elif case == "wrong_binding":
        box[0]["stats"]["minutes"] += 1
    elif case == "half":
        box[1]["scope"] = "first_period"
    elif case == "wrong_source":
        detail[0]["source"] = "espn"
    elif case == "exhibition":
        event = "nhl:nhl:2026010420"
        for row in box + detail:
            row["event_id"] = event
    elif case == "goals_exceed_shots":
        box[1]["stats"]["shots_on_goal"] = 0
    elif case == "late_opponent_box":
        box[-2]["observed_at"] = stamp(1)
    elif case == "reversed_split":
        detail[0].update(team=42, opponent=11)
    elif case == "wrong_split_event":
        detail[-2]["event_id"] = EVENT
    elif case == "unknown_goalie":
        box[-1]["context"]["position"] = "C"
    elif case == "no_opponent_goalie":
        box[-1]["context"]["role"] = "unknown"
    else:
        raise AssertionError(case)
    assert model.game(box, detail, event, at) is None


def test_empty_net_and_multiple_goalies():
    box, detail, eid, at = _verified()
    box[-1]["stats"].update(goals_allowed=0, saves=17, shots_against=17)
    valid = model.game(box, detail, eid, at)
    assert valid and valid["goals"] == {11: 1, 42: 0}
    box[-1]["stats"].update(minutes=30, saves=10, shots_against=10)
    other = deepcopy(box[-1])
    other["player_id"] = "nhl:nhl:990"
    other["stats"].update(minutes=30, saves=7, shots_against=8, goals_allowed=1)
    assert model.game(box + [other], detail, eid, at)["goals"] == {11: 1, 42: 0}


def test_control_with_zero_points_and_real_opponent_effect(tmp_path):
    fixed = []
    for case, allowed, points in (
        ("zero", [0] * 4, [0] * 4),
        ("tough", [0] * 4, [1, 1, 0, 0]),
        ("open", [3] * 4, [1, 1, 0, 0]),
    ):
        root = tmp_path / case
        known, _ = _example(root, concessions=allowed, points=points)
        assert _run(root, known)["forecast"] == 1
        row = owner.response(root / "nhl", "nhl", BASIS)[1]["rows"][0]["row"]
        fixed.append(row)
    zero, tough, easy = fixed
    assert zero["candidate"] == 0 and "missing" not in zero
    assert tough["baseline"] == easy["baseline"]
    assert tough["candidate"] < easy["candidate"]
    assert tough["evidence"]["team_revisions"] == easy["evidence"]["team_revisions"]
    assert tough["evidence"]["opponent_revisions"] != easy["evidence"]["opponent_revisions"]


def test_no_opponent_is_recorded_once_not_zero(tmp_path):
    known, doc = _example(tmp_path)
    player = known[1].pop()
    assert _run(tmp_path, known)["missing:short_verified_opponent_history"] == 1
    row = owner.response(tmp_path / "nhl", "nhl", BASIS)[1]["rows"][0]["row"]
    assert row["candidate"] is None and row["missing"] == "short_verified_opponent_history"
    known[1].append(player)
    doc["rows"][0]["offer"]["revision"] = "d" * 64
    (tmp_path / "nhl" / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    assert _run(tmp_path, known)["seen"] == 1
    assert owner.response(tmp_path / "nhl", "nhl", BASIS)[1]["rows"][0]["row"] == row


def test_current_exact_fixture_and_log_required(tmp_path, monkeypatch):
    known, doc = _example(tmp_path)
    monkeypatch.setenv("SCOUT_NHL_POWER_PLAY", "0")
    assert _run(tmp_path, known) == {}
    monkeypatch.setenv("SCOUT_NHL_POWER_PLAY", "1")
    assert not trial.run(tmp_path, known=known, budget=0, clock=lambda: T)
    assert not trial.run(tmp_path, known=known, clock=lambda: proof.instant(contract.REGISTERED))
    for case in (
        "stale",
        "goalie",
        "wrong_team",
        "ambiguous",
        "wrong_role",
        "wrong_season",
        "postponed",
        "live",
        "wrong_league",
        "ungraded_control",
        "already_graded",
        "different_line",
        "before_commit",
        "other_market",
        "invalid_split",
        "revised_point",
        "moved",
        "short",
        "duplicate",
    ):
        people, sample = deepcopy(known), deepcopy(doc)
        ev = people[0][0]
        person = people[1][0]
        row = sample["rows"][0]
        if case == "stale":
            person["observed_at"] = stamp(-7)
        elif case == "goalie":
            person["role"] = "G"
        elif case == "wrong_team":
            person["team_id"] = 42
        elif case == "ambiguous":
            people[1].append(dict(person, team_id=42))
        elif case == "wrong_role":
            person.pop("role")
        elif case == "wrong_season":
            ev["context"]["season"] = 20252026
        elif case == "postponed":
            ev["start"] = stamp(4)
        elif case == "live":
            ev["status"] = "in_progress"
        elif case == "wrong_league":
            ev["context"]["game_type"] = 1
        elif case == "ungraded_control":
            row["research_log"].pop("point")
        elif case == "already_graded":
            row["forecast"] = {"projection": 1.0}
        elif case == "different_line":
            row["quote"]["missing_reason"] = "quote_differs"
        elif case == "before_commit":
            row["offer"]["observed_at"] = contract.REGISTERED
        elif case == "other_market":
            row["offer"]["stat"] = "first_goal_scorer"
        elif case == "invalid_split":
            row["research_log"]["verified_splits"] = False
        elif case == "revised_point":
            row["research_log"]["point"]["projection"] = 100
        elif case == "moved":
            row["research_log"]["schedule_difference"] = True
        elif case == "short":
            row["research_log"]["games"] = row["research_log"]["games"][:2]
        elif case == "duplicate":
            sample["rows"].append(deepcopy(row))
        (tmp_path / "nhl" / member.SNAPSHOT_NAME).write_text(json.dumps(sample))
        report = _run(tmp_path, people)
        assert not report.get("forecast"), (case, report)
    assert not (tmp_path / "nhl" / contract.STORE / op.FILE).exists()


def test_paginated_versions_and_event_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "unit-test")
    fixtures, doc = _example(tmp_path)
    path = tmp_path / "nhl"
    row = doc["rows"][0]
    for i in range(150):
        alt = deepcopy(row)
        alt["offer"]["offer_id"] = f"alt_{i}"
        alt["row_id"] = member.row_id("nhl", "prizepicks", alt["offer"]["offer_id"])
        doc["rows"].append(alt)
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    with monkeypatch.context() as m:
        m.setattr(trial, "MAX_EVENTS", 6)
        partial = _run(tmp_path, fixtures)
        assert partial["event_reads"] == 6 and not partial.get("forecast") and partial["deferred"] == 151
    first = _run(tmp_path, fixtures)
    assert first["event_reads"] == 8 and first["cache_hits"] > 0
    assert 0 < first["forecast"] <= trial.MAX_PAIRS and first["deferred"] >= 151 - trial.MAX_PAIRS
    with monkeypatch.context() as m:
        m.setattr(owner, "LIMIT", 1)
        code, page = owner.response(path, "nhl", BASIS)
        assert code == 200 and len(page["rows"]) == 1 and page["next"]
        assert owner.response(path, "cfb", BASIS)[0] == 400
        assert owner.response(path, "nhl", {"basis": "period", "cursor": page["next"]})[0] == 400
        with pytest.raises(ValueError, match="incomplete"):
            evaluate([page], now=op.ts(stamp(1)))
    doc["rows"] = [row]
    (path / member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    monkeypatch.setattr(trial, "VERSION", "nhl-power-play-1@" + "b" * 20)
    assert _run(tmp_path, fixtures)["forecast"] == 1
    pages = []
    cursor = None
    while True:
        status, page = owner.response(path, "nhl", {**BASIS, "cursor": cursor})
        assert status == 200
        pages.append(page)
        cursor = page["next"]
        if not cursor:
            break
    groups = evaluate(pages, now=op.ts(stamp(2)))["groups"]
    assert len(groups) == 2 and groups[0]["candidate_version"] != groups[1]["candidate_version"]
    with pytest.raises(ValueError, match="wrong power-play protocol"):
        evaluate([dict(pages[0], power_play_protocol="0" * 64)] + pages[1:], now=op.ts(stamp(2)))


def test_no_transfers_overlapping_or_revised_opponent_data(tmp_path):
    known, doc = _example(tmp_path)
    path = tmp_path / "nhl"
    row = doc["rows"][0]
    rec = proof.history_pair(path, "nhl", doc, known=known)(row)
    current = model.fixture(rec, known)
    log = row["research_log"]["games"]

    def read(eid):
        return trial._read(path, eid, stamp(0))[2]

    def recent(pid):
        return store.history(path / "history.db", "nhl", pid, 20, as_of=stamp(0))

    def opponents(anchors, opponent):
        return model.opponent_games(anchors, opponent, recent, T)

    first = deepcopy(log)
    first[0][3] += 1
    assert model.estimate(rec, first, current, read, opponents)["missing"] == "skater_log_changed"
    log[0][0], log[1][0] = log[1][0], log[0][0]
    assert model.estimate(rec, log, current, read, opponents)["missing"] == "skater_game_changed"
    log[0][0], log[1][0] = log[1][0], log[0][0]

    def stale(anchors, opponent):
        games = opponents(anchors, opponent)
        games[0][2][RIVAL] = "0" * 64
        return games

    assert model.estimate(rec, log, current, read, stale)["missing"] == "opponent_log_changed"
    changed = dict(rec, team="99")
    assert model.estimate(changed, log, current, read, opponents)["missing"] == "short_verified_team_history"
    rows = recent(RIVAL)
    rows[0]["start"] = rows[1]["start"]
    with pytest.raises(proof.Skip, match="overlap_opponent_games"):
        model.opponent_games(current["anchors"], "42", lambda pid: rows, T)
