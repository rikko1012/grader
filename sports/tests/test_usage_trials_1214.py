"""Real fixture stores, without linking the experimental grade to a member row."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest
from forecast_feedback import opportunity as op
from sports.new_sports import member, period_model, store, usage_trials as trial


T = datetime(2026, 12, 18, 13, tzinfo=timezone.utc)


def stamp(i):
    return (T + timedelta(hours=i)).isoformat()


def _fixture(tmp, sport):
    football = sport == "cfb"
    name = "Player Fixture"
    src = "espn" if football else "nhl"
    teams = ("AL", "RIV") if football else (11, 42)
    stat = "rush_yds" if football else "plus_minus"
    event, pid = f"{sport}:{src}:next", f"{sport}:{src}:123"
    ev = dict(id=event, start=stamp(3), status="scheduled", observed_at=stamp(0), sport=sport, source=src,
              teams=[dict(id=11, aliases=["AL"], history_tag="AL"), dict(id=42, aliases=["RIV"], history_tag="RIV")])
    player = dict(id=pid, team_id=11, name=name, sport=sport, observed_at=stamp(0))
    o = dict(start=stamp(3), sport=sport, platform="prizepicks", offer_id="prop", player=name,
             player_id=f"{sport}:prizepicks:p", event_id=f"{sport}:prizepicks:g", team="AL", opponent="RIV",
             observed_at=stamp(0), variant="standard", line=45.5 if football else .5, sides={"over": {}, "under": {}},
             stat=stat, scope="full_game", revision="a"*64)
    row = member._bare_row(sport, member.row_id(sport,"prizepicks","prop"), o, T)
    row["offer"]["teams"] = ["AL","RIV"]

    def box(i, value, seen, scheduled=None):
        return dict(sport=sport, source=src, event_id=event if not i else f"{sport}:{src}:{i}",
                    player_id=pid, name=name, scope="full_game", team=teams[0], opponent=teams[1],
                    start=stamp(scheduled if scheduled is not None else -24*i),
                    stats=({stat:value, "rush_att": 19 - i} if football else {stat:value, "minutes": 17 - i}),
                    context={"completed":True, "opponent_id": "42"}, observed_at=stamp(seen), known_at=stamp(seen))
    rows = [box(i, value, -24*i+5) for i,value in enumerate(([65,59,-1,43] if football else [1,-2,1,0]), 1)]
    store.append(tmp/sport/"history.db", rows)
    log = [[r["event_id"], r["start"], r["opponent"], r["stats"][stat]] for r in rows]
    point = period_model.history_point.estimate([(g[0],g[1],g[3]) for g in log], event, before=stamp(0))
    row.update(research_log=dict(player_id=pid, event_id=event, stat=stat, scope="full_game", point=point, games=log),
               meetings=deepcopy(log))
    doc = dict(schema=member.SCHEMA, sport=sport, rows=[row], feeds={}, built_at=stamp(0))
    (tmp/sport/member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    return ([ev],[player]),doc,box


@pytest.mark.parametrize("sport", ["cfb","nhl"])
def test_separate_exposure_path(tmp_path, sport):
    fixtures, doc, box = _fixture(tmp_path, sport)
    path = tmp_path/sport
    run = lambda hrs: trial.run_one(tmp_path, sport, clock=lambda:T+timedelta(hours=hrs), budget=5, known=fixtures)
    summary = run(0)
    assert summary.get("forecast") == 1, summary
    assert run(0)["seen"] == 1
    with closing(op.reader(path)) as db:
        body = op.verified(*db.execute("SELECT body,receipt FROM pairs").fetchone())["forecasts"][0]
    assert body["version"] == "research:history-p1"
    assert body["sides_offered"] == ["over","under"]
    if sport == "nhl":
        # Positive and negative games cancel. A valid zero is not a missing projection.
        assert body["candidate"] == 0.0 and "missing" not in body
    else:
        assert body["candidate"] != body["baseline"]
    assert not {"units","grade","chance","slip_ok"} & body.keys()
    for hour, val, schedule in ((7,-2,3), (10,4,3), (13,4,4), (16,0,3)):
        store.append(path/"history.db", [box(0,val,hour,schedule)])
        run(hour+1)
    with closing(op.reader(path)) as db:
        assert db.execute("SELECT actual,status FROM results ORDER BY id").fetchall() == [
            (-2, "played"), (4, "played"), (None, "pending"), (0, "played")]
    assert json.loads((path/member.SNAPSHOT_NAME).read_text()) == doc


def test_exposure_safeguards(tmp_path):
    _, doc, _ = _fixture(tmp_path, "cfb")
    log = doc["rows"][0]["research_log"]
    rec = dict(sport="cfb", team_tag="AL", stat="rush_yds", players=[log["player_id"]],
               as_of=stamp(0), event=log["event_id"], scope="full_game", opponent="42")
    raw = store.history(tmp_path/"cfb"/"history.db", "cfb", log["player_id"], 40, as_of=stamp(0))
    assert trial.estimate(rec, log["games"], raw).get("candidate") is not None
    assert trial.estimate(dict(rec, team_tag="NEW"), log["games"], raw)["missing"] == "short_matched_rush_att"
    assert trial.estimate(dict(rec, scope="q1"), log["games"], raw)["missing"] == "unsupported_scope"
    assert trial.estimate(rec, log["games"], raw+[raw[-1]])["missing"] == "conflicting_box_revisions"
    for r in raw:
        del r["stats"]["rush_att"]
    assert trial.estimate(rec, log["games"], raw)["missing"] == "short_matched_rush_att"
    raw[0]["imported_at"] = stamp(1)
    assert trial.estimate(rec, log["games"], raw)["missing"] == "history_revision_changed"


def test_unknown_and_expired_quotes_are_not_used(tmp_path):
    fixtures, doc, _ = _fixture(tmp_path, "cfb")
    sport = "cfb"
    run = lambda: trial.run_one(tmp_path, sport, clock=lambda:T, budget=5, known=fixtures)
    row = doc["rows"][0]
    row["offer"]["sides"].pop("under")
    (tmp_path/sport/member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    assert not run().get("forecast")
    row["offer"]["sides"]["under"] = {}
    row["quote"]["expires_at"] = stamp(.0001)
    (tmp_path/sport/member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    assert not run().get("forecast")
