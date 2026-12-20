"""Run captured finals through the hidden member snapshot. Upcoming lines are local test wrappers."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import time

import pytest

from sports.new_sports import member, current_quotes, store
from sports.tests import test_new_sports_member_1211 as sample
from sports.tests.test_new_sports_1210 import rows

NOW = datetime(2026, 12, 11, 9, tzinfo=timezone.utc)


def build(root, sport, stat, source):
    game = next(g for g in rows(sport) if g["stats"].get(source))
    pid = game["player_id"]
    store.append(root / sport / "history.db", [game])
    seen = NOW - timedelta(seconds=45)
    o = sample.offer(sport, stat=stat, line=1.5, start=NOW + timedelta(hours=1), seen=seen)
    sample.offers_file(root, sport, [o], source=False, built=seen)
    sample.source_ok(root, sport, at=seen)
    event = dict(sport=sport, source=game["source"], id=f"{sport}:{game['source']}:987654", start=o["start"],
                 observed_at=seen.isoformat(), status="scheduled", context={},
                 teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(id=pid, sport=sport, event_id=event["id"], name=o["player"], team_id=1,
                  aliases=[], observed_at=seen.isoformat())
    calendar, rosters = root / sport / "calendar", root / sport / "rosters"
    calendar.mkdir()
    rosters.mkdir()
    (calendar / "today.json").write_text(json.dumps(dict(events=[event], observed_at=seen.isoformat())))
    (rosters / "1.json").write_text(json.dumps(dict(players=[player], observed_at=seen.isoformat())))
    return game, member.build(root, sport, now=NOW, env=sample.on(sport))


@pytest.mark.parametrize("sport,stat,source", [("wnba","points","pts"), ("cbb","points","pts"),
    ("mlb","hits","hits"), ("nhl","shots_on_goal","shots_on_goal"), ("cfb","pass_att","pass_att")])
def test_boxes_from_captured_finals_only_on_the_supplement(tmp_path, monkeypatch, sport, stat, source):
    import workspace_newsports as adapter
    import player_research as api

    game, doc = build(tmp_path, sport, stat, source)
    row, = doc["rows"]
    assert row["research_log"]["games"][0][3] == game["stats"][source]
    assert row["row_id"] in doc["research_boxes"]
    off = member.build(tmp_path, sport, now=NOW, env=dict(sample.on(sport), SCOUT_RESEARCH_1220="0"))
    assert off == {k: v for k, v in doc.items() if k != "research_boxes"}
    tight = member.build(tmp_path, sport, now=NOW, env=sample.on(sport), max_bytes=len(member._canon(off)) + 175)
    assert tight["rows"] == off["rows"] and "research_boxes" not in tight
    member.write(tmp_path / sport / member.SNAPSHOT_NAME, doc)
    current = current_quotes.current(tmp_path, sport, sample.on(sport), NOW)
    assert current["research_boxes"] == doc["research_boxes"]
    for switch in ("0", "1"):
        for flag in ("1","0","1"):
            env = dict(sample.on(sport), SCOUT_NEWSPORT_CURRENT_QUOTES=switch, SCOUT_RESEARCH_1220=flag)
            status, board = member.board(tmp_path,sport,env=env,now=NOW)
            assert status == 200 and ("research_boxes" in json.loads(board)) == (flag=="1")
    monkeypatch.setattr(adapter, "_SNAP", {})
    monkeypatch.setattr(adapter.remote, "call", lambda *a: (current, None))
    monkeypatch.setattr(time, "time", NOW.timestamp)
    status, body = adapter._build(None, sport)
    assert status == 200 and b"research_boxes" not in body
    status, line = adapter.line_doc(None, sport, "prizepicks", row["row_id"])
    assert status == 200
    untouched = deepcopy(line)
    observed, = api.for_line(None, line)["series"]
    assert observed["value"] == observed["stats"][stat] == game["stats"][source]
    assert untouched == line
    if sport in ("wnba","cbb"):
        assert observed["starter"] == game["context"]["starter"]
        assert observed["stats"]["minutes"] == game["stats"]["min"]
        assert observed["stats"]["shot_attempts"] == game["stats"]["fga"]
    elif sport=="mlb":
        assert observed["stats"]["plate_appearances"] == game["stats"]["plate_appearances"]
        assert observed["stats"]["batting_slot"] == int(game["context"]["batting_order"])//100
    elif sport=="nhl":
        assert observed["stats"]["minutes"] == game["stats"]["minutes"]
        assert observed["stats"]["shifts"] == game["stats"]["shifts"]
        assert observed["home"] is game["context"]["home"]
    elif sport=="cfb":
        assert observed["stats"]["pass_yds"] == game["stats"]["pass_yds"]
        assert "passer_rating" not in observed["stats"]
    assert all(k not in json.dumps(observed) for k in ("headshot", "_target", "known_at", "player_id", "projection"))


def test_reused_and_crossed_quotes_cannot_attach_boxes(tmp_path):
    from offer_contracts import research_boxes as boxes, research_maps as budget
    game, doc = build(tmp_path, "wnba", "points", "pts")
    row, = doc["rows"]
    data = doc.pop("research_boxes")
    eid, rid = game["event_id"], row["row_id"]
    def result(d):
        entry = {"series_id": eid, "value": game["stats"]["pts"]}
        boxes.merge("wnba", d, row, {eid: entry})
        return entry
    for i in range(5):
        altered = deepcopy(data)
        altered[rid][0][i] = "other"
        budget.attach(doc, altered, member.MAX_BYTES, member._canon, field="research_boxes")
        assert "research_boxes" not in doc and "stats" not in result(altered)
    for i in (0, 1):
        altered = deepcopy(data)
        altered[rid][1][eid][i] = "crossed"
        assert "stats" not in result(altered)
    malformed = deepcopy(data)
    malformed[rid][1][eid][-1][1] = game["stats"]["pts"]+1
    assert "stats" not in result(malformed)
    assert "stats" in result(data)
    row["research_log"]["games"] *= 2
    assert "stats" not in result(data)


def test_only_latest_eligible_complete_games_are_carried_and_the_reader_yields():
    from offer_contracts import research_boxes as boxes
    from sports.new_sports import research
    game = next(r for r in rows("wnba") if r["stats"].get("pts"))
    pid = game["player_id"]
    key = ["v",pid,"wnba:espn:456","points","full_game"]
    def logs(source):
        card = research.card(source,"wnba",pid,"points",3.5,before=(NOW+timedelta(hours=1)).isoformat(),
                             known_by=NOW.isoformat(),include_box_stats=True)
        return {"r": (key,card["games"])}
    more = dict(game, known_at=NOW.isoformat())
    end = time.monotonic()+3
    assert not boxes.collect("wnba",logs([game]),NOW,0)
    assert boxes.collect("wnba",logs([game]),NOW,end)
    assert not boxes.collect("wnba",logs([game]),NOW-timedelta(days=1),end)
    for context in (dict(completed=False),dict(did_not_play=True),dict(participation="did_not_play")):
        changed = dict(more,context=dict(game["context"],**context))
        assert not boxes.collect("wnba",logs([game,changed]),NOW,end)
    for stat in ("min","pts"):
        changed = dict(more,stats=dict(game["stats"], **{stat:None}))
        assert not boxes.collect("wnba",logs([game,changed]),NOW,end)
    source = logs([game])
    source["r"][1].append(source["r"][1][0])
    assert not boxes.collect("wnba", source, NOW, end)
    key[-1] = "first_half"
    assert not boxes.collect("wnba", logs([game]), NOW, end)
