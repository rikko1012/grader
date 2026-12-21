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
    assert game["maps"] == maps and game["maps_played"] == 2 and sum(game["values"]) == game["value"]
    assert game["value"] == row["research_log"]["games"][0][3]
    if sport == "valorant":
        assert game["agent"] == "neon" and game["agents"] == ["neon", "neon"]
        assert game["values"] == [14, 23] and game["rounds"] == 37 and game["high_round"] is False
        assert [d["rounds"] for d in game["map_details"]] == [18, 19]
        assert game["blowout"] is True and game["overtime"] is False
    else:
        assert "agents" not in game
        assert game["modes"] == ["Hardpoint", "Search & Destroy"] and "mode" not in game
        assert [d["mode"] for d in game["map_details"]] == game["modes"]
        assert game["values"] == [23, 6] and "rounds" not in game
        assert game["high_round"] is True and game["blowout"] is False and "overtime" not in game
        assert "rounds" not in game["map_details"][0] and game["map_details"][1]["rounds"] == 11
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


def test_map_segments_require_matching_positions_value_and_scope(tmp_path):
    doc = _board(tmp_path, "valorant")
    row, = doc["rows"]
    data = doc["research_maps"]
    key, history = data[row["row_id"]]
    sid, = history
    values = history[sid]
    def result():
        entry = {"series_id": sid, "value": values[1]}
        labels.merge("valorant", data, row, {sid: entry})
        return entry
    values[4]["r"][0] = 24
    assert result()["high_round"] is True and result()["overtime"] is False
    values[4]["r"][1] = True
    assert not {"high_round", "rounds", "overtime", "blowout"}.intersection(result())
    for numbers in ([37], [True, 36], [15, 23], [-1, 38]):
        values[4]["v"] = numbers
        assert "values" not in result()
    # Previous compact format remains valid, without inventing the per-map values.
    values.pop()
    assert result()["maps"] == ["Haven", "Summit"] and "values" not in result()
    assert not {"high_round", "overtime", "blowout"}.intersection(result())


@pytest.mark.parametrize("counts,high,ot,short", [
    ([18], False, False, True),
    ([19, 23], False, False, False),
    ([24], True, False, False),
    ([25], True, True, False),
    ([26, 18], True, True, True),
])
def test_valorant_flags_are_per_selected_map(counts, high, ot, short):
    pos = list(range(1, len(counts) + 1))
    game = {"value": 12 * len(pos), "maps": ["Haven", "Summit"][:len(pos)]}
    labels._add_segments("valorant", game, pos, {"r": counts, "v": [12] * len(pos)})
    assert game["rounds"] == sum(counts)
    assert game["high_round"] is high and game["overtime"] is ot and game["blowout"] is short


SND = "Search & Destroy"


@pytest.mark.parametrize("modes,counts,expected", [
    ([SND], [7], (False, True)),
    ([SND], [8], (False, False)),
    ([SND], [9], (False, False)),
    ([SND], [10], (True, False)),
    ([SND, "Hardpoint", SND], [6, None, 11], (True, True)),
    (["Control", SND], [7, 8], (False, False)),
    (["Hardpoint", "Control"], [None, 11], None),
    (["Hardpoint", SND], [10, None], None),
    ([SND, SND], [10, None], None),
    (["Unknown", SND], [None, 11], None),
    ([], [10], None),
])
def test_cod_flags_use_only_confirmed_search_and_destroy(modes, counts, expected):
    pos = list(range(1, len(counts) + 1))
    game = {"value": 6 * len(pos), "maps": ["Lotus", "Coal", "Raid"][:len(pos)]}
    labels._add_segments("cod", game, pos, {"r": counts, "v": [6] * len(pos), "m": modes})
    assert "overtime" not in game and "rounds" not in game
    if expected is None:
        assert not {"high_round", "blowout"}.intersection(game)
    else:
        assert (game["high_round"], game["blowout"]) == expected
    assert all("rounds" not in d for d in game["map_details"] if d.get("mode") != SND)


@pytest.mark.parametrize("sport", ["valorant", "cod"])
@pytest.mark.parametrize("missing", [None, False, True, "11", 0, -1, 7.5, 201, float("nan")])
def test_invalid_or_unknown_round_counts_never_mean_no(sport, missing):
    game = {"value": 12, "maps": ["Lotus", "Coal"]}
    more = {"r": [missing, 11 if sport == "cod" else 26], "v": [6, 6], "m": [SND, SND]}
    labels._add_segments(sport, game, [1, 2], more)
    assert not {"high_round", "blowout", "overtime", "rounds"}.intersection(game)
    assert "rounds" not in game["map_details"][0] and game["map_details"][1]["rounds"] == more["r"][1]


def test_conflicting_modes_or_source_counts_cannot_publish_flags():
    for existing in ({"mode": "Hardpoint"}, {"mode": SND, "rounds": 7}):
        game = {"value": 6, "values": [6], "maps": ["Coal"], "map_details": [{"n": 2, **existing}]}
        labels._add_segments("cod", game, [2], {"r": [10], "v": [6], "m": [SND]})
        assert not {"high_round", "blowout", "overtime"}.intersection(game)
        assert game["map_details"] == [{"n": 2, **existing}]
