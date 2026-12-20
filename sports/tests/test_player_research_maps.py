"""Captured VLR / Breaking Point boxes, synthetic upcoming fixtures. Offline member flow."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import time

import pytest

from offer_contracts import research_maps as labels
from sports.new_sports import member, current_quotes, research, store
from sports.tests import test_new_sports_member_1211 as sample
from sports.tests.test_new_sports_1210 import rows


NOW = datetime(2026, 12, 11, 5, tzinfo=timezone.utc)


def _board(root, sport):
    data = rows(sport)
    p = data[0]
    pid = p["player_id"]
    store.append(root / sport / "history.db", [x for x in data if x["player_id"] == pid])
    seen = NOW - timedelta(seconds=45)
    o = sample.offer(sport, stat="kills", scope="maps1_2", line=27.5,
                     start=NOW + timedelta(hours=1), seen=seen)
    sample.offers_file(root, sport, [o], source=False, built=seen)
    sample.source_ok(root, sport, at=seen)
    event = dict(sport=sport, source=p["source"], id=f"{sport}:{p['source']}:987654", start=o["start"],
                 observed_at=seen.isoformat(), status="scheduled", context={"title_id": p["context"].get("title_id")},
                 teams=[dict(id=1, aliases=["AAA"]), dict(id=2, aliases=["BBB"])])
    player = dict(id=pid, sport=sport, event_id=event["id"], name=o["player"], team_id=1,
                  aliases=[], observed_at=seen.isoformat())
    folder = root / sport / "upcoming"
    folder.mkdir()
    (folder / "index.json").write_text(json.dumps(dict(ids=[987654], observed_at=seen.isoformat())))
    (folder / "987654.json").write_text(json.dumps(dict(event=event, players=[player])))
    return member.build(root, sport, now=NOW, env=sample.on(sport))


@pytest.mark.parametrize("sport,maps", [("valorant", ["Haven", "Summit"]), ("cod", ["Lotus", "Coal"])])
def test_captured_maps_in_member_supplement_only(tmp_path, monkeypatch, sport, maps):
    import workspace_newsports as adapter
    import player_research as api
    doc = _board(tmp_path, sport)
    row, = doc["rows"]
    assert "research_log" in row and row["row_id"] in doc["research_maps"]
    off = member.build(tmp_path, sport, now=NOW, env=dict(sample.on(sport), SCOUT_RESEARCH_1220="0"))
    assert off == {k: v for k, v in doc.items() if k != "research_maps"}
    tight = member.build(tmp_path, sport, now=NOW, env=sample.on(sport), max_bytes=len(member._canon(off)) + 256)
    assert tight["rows"] == doc["rows"] and "research_maps" not in tight
    member.write(tmp_path / sport / member.SNAPSHOT_NAME, doc)
    current = current_quotes.current(tmp_path, sport, sample.on(sport), NOW)
    assert current["research_maps"] == doc["research_maps"]
    # An in-memory or disk board prepared before rollback must immediately lose optional metadata.
    for switch in ("0", "1"):
        settings = dict(sample.on(sport), SCOUT_NEWSPORT_CURRENT_QUOTES=switch)
        for flag in ("1", "0", "1"):
            status, board = member.board(tmp_path, sport, env=dict(settings, SCOUT_RESEARCH_1220=flag), now=NOW)
            assert status == 200 and ("research_maps" in json.loads(board)) == (flag == "1")
            assert len(json.loads(board)["rows"]) == 1
    monkeypatch.setattr(adapter, "_SNAP", {})
    monkeypatch.setattr(adapter.remote, "call", lambda *a: (current, None))
    monkeypatch.setattr(time, "time", NOW.timestamp)
    monkeypatch.setattr(api, "_odds", lambda *a: {})
    status, body = adapter._build(None, sport)
    assert status == 200 and b"research_maps" not in body
    status, line = adapter.line_doc(None, sport, "prizepicks", row["row_id"])
    assert status == 200
    before = deepcopy(line)
    result = api.for_line(None, line)
    game, = result["series"]
    assert game["maps"] == maps and game["maps_played"] == 2 and "values" not in game
    assert game["value"] == row["research_log"]["games"][0][3]
    if sport == "valorant":
        assert game["agent"] == "neon" and game["agents"] == ["neon", "neon"]
    else:
        assert "agents" not in game
    assert line == before and "maps" not in line["history"]["series"][0]
    before["record"]["offer"]["revision"] = "x"
    assert "maps" not in api.for_line(None, before)["series"][0]


def test_strict_positions_complete_source_and_deadline():
    source = rows("valorant")
    pid = source[0]["player_id"]
    key = ["version", pid, "valorant:vlr:987654", "kills", "maps1_2"]
    card = research.card(source, "valorant", pid, "kills", 21.5, key[-1], (1, 2),
                         before=(NOW + timedelta(hours=1)).isoformat(), known_by=NOW.isoformat())
    game, = card["games"]
    sample = {"r": (key, [game])}
    future = time.monotonic() + 5
    assert not labels.collect("valorant", sample, NOW, 0)
    assert not labels.collect("valorant", sample, NOW - timedelta(days=1), future)
    maps = game["context"]["map_contexts"]
    maps[0]["agents"] = ["neon", "other"]
    assert labels.collect("valorant", sample, NOW, future)["r"][1][game["event_id"]][-1] == []
    maps[0]["agents"] = ["<script>"]
    assert labels.collect("valorant", sample, NOW, future)["r"][1][game["event_id"]][-1] == []
    for changes in (dict(map_position=2), dict(completed=False), dict(map_name="<bad>"),
                    dict(map_id=maps[1]["map_id"]), dict(map_id=None)):
        invalid = deepcopy(game)
        invalid["context"]["map_contexts"][0].update(changes)
        assert not labels.collect("valorant", {"r": (key, [invalid])}, NOW, future)


def test_reused_offer_and_mismatched_observation_are_excluded(tmp_path):
    doc = _board(tmp_path, "valorant")
    row, = doc["rows"]
    data = doc.pop("research_maps")
    key, history = data[row["row_id"]]
    sid, = history
    game = {"series_id": sid, "value": history[sid][1]}
    by = {sid: game}
    for i in range(5):
        changed = deepcopy(data)
        changed[row["row_id"]][0][i] = "other"
        labels.attach(doc, changed, member.MAX_BYTES, member._canon)
        assert "research_maps" not in doc
        labels.merge("valorant", changed, row, by)
        assert "maps" not in game
    for i in range(2):
        changed = deepcopy(data)
        changed[row["row_id"]][1][sid][i] = "other"
        labels.merge("valorant", changed, row, by)
        assert "maps" not in game
    row = dict(row, forecast={}, identity=dict(player_id=key[1], event_id=key[2]),
               history=dict(games=[dict(event_id=sid, start=history[sid][0], value=game["value"])]))
    game.update(map_details=[dict(n=1), dict(n=3)])
    labels.merge("valorant", data, row, by)
    assert "maps" not in game
    game["map_details"][1]["n"] = 2
    labels.merge("valorant", data, row, by)
    assert game["map_details"][1] == {"n": 2, "name": "Summit", "agent": "neon"}
