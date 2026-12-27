"""Capture first-period scoring with the existing shot proof. No new platform authorization."""
from datetime import datetime
import json

import pytest

from sports.new_sports import handoff, nhl_first_period as period, split_collect, splits, store
from sports.tests.nhl_period_case import EID, details, fixture
from sports.tests.test_verified_splits_1213 import ASOF, NEXT


def values(box, fact):
    return [period.period_value(box, fact, stat) for stat in ("shots_on_goal", "goals", "assists", "points")]


def test_period_shots_goals_assists_points_and_no_ice():
    boxes, facts = details()
    assert [values(*pair) for pair in zip(boxes, facts)] == [
        [1, 1, 0, 1], [0, 0, 1, 1], ["void"] * 4]
    assert all(period.score_packet(r) for r in facts[:2])
    assert "first_period_score" not in facts[2]["context"]
    assert not set(period.SCORE_FIELDS).intersection(facts[2]["stats"])
    assert period.period_value(boxes[1], facts[0], "goals") is None
    assert period.period_value(boxes[0], facts[0], "hits") is None
    assert period.period_value(boxes[0], None, "goals") is None


def test_final_score_after_first_intermission_does_not_enter_first_period():
    game, boxes, feed, rail, reports = fixture()
    goal = game["goals"][0]
    goal.update(period=3, timeInPeriod="14:20")
    goal["periodDescriptor"]["number"] = 3
    first, third = feed["plays"][1], feed["plays"][-1]
    for key in ("typeCode", "typeDescKey", "details"):
        first[key], third[key] = third[key], first[key]
    third["details"]["assist1PlayerId"] = 3
    proof = period.reconcile(game, feed, rail, reports)
    facts = splits.hockey(game, boxes, ASOF, first_period=proof)
    assert values(boxes[0], facts[0]) == [1, 0, 0, 0]
    assert values(boxes[1], facts[1]) == [0, 0, 0, 0]


@pytest.mark.parametrize("problem", ["period", "time", "assist", "other_team", "foreign_game"])
def test_scoring_mismatch_keeps_shots_only(problem):
    game, boxes, feed, rail, reports = fixture()
    event = feed["plays"][1]
    if problem == "period":
        event.update(typeDescKey="shot-on-goal", typeCode=506, details=dict(shootingPlayerId=4, eventOwnerTeamId=1))
    elif problem == "time":
        event.update(timeInPeriod="04:11")
    elif problem == "assist":
        event["details"]["assist1PlayerId"] = 6
    elif problem == "other_team":
        game["goals"][0]["assists"][0]["playerId"] = 6
    proof = period.reconcile(game, feed, rail, reports)
    if problem == "foreign_game":
        game["id"] += 1
        for box in boxes:
            box["event_id"] = "nhl:nhl:" + str(game["id"])
    facts = splits.hockey(game, boxes, ASOF, first_period=proof)
    assert values(boxes[0], facts[0]) == ([None] * 4 if problem == "foreign_game" else [1, None, None, None])


@pytest.mark.parametrize("key", ["goals", "assists", "points"])
def test_revised_box_or_impossible_scoring_cannot_move_legacy_shots(key):
    boxes, facts = details()
    box, fact = boxes[0], facts[0]
    box["stats"][key] += 1
    assert values(box, fact) == [1, None, None, None]
    fact["stats"]["first_period:shots_on_goal"] = 0
    assert not period.score_packet(fact)
    assert period.packet(fact)


def packed(path, facts):
    store.append(path, facts)
    with store.open_store(path) as db:
        return handoff.pack("nhl", db.execute("SELECT * FROM observations").fetchall())


@pytest.mark.parametrize("broken", ["proof", "partial", "bool", "sum", "no_ice", "over_box", "over_shots", "later_goals"])
def test_handoff_rejects_inconsistent_first_period_scoring(tmp_path, broken):
    _, facts = details()
    row = facts[0]
    if broken == "proof":
        row["context"].pop("first_period_score")
    elif broken == "partial":
        row["stats"].pop("first_period:points")
    elif broken == "bool":
        row["stats"]["first_period:goals"] = True
    elif broken == "sum":
        row["stats"]["first_period:points"] = 0
    elif broken == "no_ice":
        facts[2]["context"]["first_period_score"] = [0, 0]
        facts[2]["stats"].update(dict.fromkeys(period.SCORE_FIELDS, 0))
    elif broken == "over_box":
        row["context"]["first_period_score"][0] = 0
    elif broken == "later_goals":
        row["context"]["first_period_score"][0] = 2
        row["stats"][period.FIELD] = 2
    else:
        row["stats"][period.FIELD] = 0
    with pytest.raises(ValueError):
        handoff.decode(packed(tmp_path / "source.db", facts))


def legacy(row):
    row["context"].pop("first_period_score", None)
    for name in period.SCORE_FIELDS:
        row["stats"].pop(name, None)


@pytest.mark.parametrize("old", [False, True])
def test_compatible_transfers_and_paused_period_collection(tmp_path, old):
    boxes, facts = details()
    if old:
        for r in facts:
            legacy(r)
    path = tmp_path / "source.db"
    body = packed(path, facts)
    assert handoff.decode(body)["version"] == 2
    inbox, target = tmp_path / "inbox", tmp_path / "tid"
    handoff.flush(body, inbox)
    assert not handoff.drain(inbox, target)["errors"]
    dest = target / "nhl" / "splits" / "history.db"
    assert not store.history(dest, "nhl", boxes[0]["player_id"], as_of=NEXT)
    imported = store.history(dest, "nhl", boxes[0]["player_id"])[0]
    assert values(boxes[0], imported) == ([1, None, None, None] if old else [1, 1, 0, 1])
    bare = splits.hockey(fixture()[0], boxes, NEXT)
    assert not split_collect._keep_period(path, EID, bare, NEXT, boxes=boxes)
    hints = {b["player_id"]: (b["team"], "D", b["stats"]["shots_on_goal"], int(i == 0))
             for i, b in enumerate(boxes)}
    assert not split_collect._keep_period(path, EID, bare, NEXT, boxes=boxes, unreported=hints)
    hints[boxes[0]["player_id"]] = (1, "D", 2, 0)
    assert split_collect._keep_period(path, EID, bare, NEXT, boxes=boxes, unreported=hints) == bare[:1]


def test_existing_collect_budget_records_scoring_and_preserves_it_when_shifts_go_missing(tmp_path):
    game, boxes, feed, rail, reports = fixture()
    store.append(tmp_path / "nhl" / "history.db", boxes)

    class Client:
        remaining = 7

        def get(self, url):
            self.remaining -= 1
            if "/score/" in url:
                return json.dumps(dict(currentDate=game["gameDate"], games=[game]))
            if "/skater/faceoffwins?" in url:
                return json.dumps(dict(total=0, data=[]))
            if url.endswith("/play-by-play"):
                return json.dumps(feed)
            if url.endswith("/right-rail"):
                return json.dumps(rail)
            assert url in rail["gameReports"].values()
            rows = reports["home" if "TH020412" in url else "away"]
            return "<table>" + "".join("<tr><td>" + "</td><td>".join(r) + "</td></tr>" for r in rows) + "</table>"

    def tick(at):
        client = Client()
        result = split_collect.batch("nhl", None, tmp_path, client=client, max_details=1,
                                     clock=lambda: datetime.fromisoformat(at))
        assert client.remaining == 1
        db = tmp_path / "nhl" / "splits" / "history.db"
        return result["new_rows"], store.history(db, "nhl", boxes[0]["player_id"], 40, as_of=at)[0]

    n, before = tick(ASOF)
    assert n == 3 and values(boxes[0], before) == [1, 1, 0, 1]
    reports["away"] = []
    n, after = tick(NEXT)
    assert n == 0 and before == after
