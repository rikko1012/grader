"""Regressions for full slates, cross-provider identities and point-only logs."""
import base64
import json
import zlib

from gradecore import history_point
from sports import board_view, expansion_research as research
from sports.new_sports import entities, member, member_research
from sports.tests.test_new_sports_member_1211 import source_ok
from sports.tests.test_new_sports_shadow_1211 import NOW, build, iso, offer


def test_full_slate_roundtrips_under_old_cap_including_component_props(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_COMPACT_RESEARCH", "1")
    players = {f"{i:032x}": {"identity":{"event_id":"e","player_id":str(i)}, "games":[
        {"date":f"2026-10-{j+1:02d}", "event_id":str(j), "value":i+j,
         "known_at":"2026-11-05T03:00:00Z", "opponent":"Club 2"} for j in range(20)],
        "component_model":i%2==1} for i in range(2100)}
    starts = {k:"2026-12-13" for k in players}
    plain = research.document("soccer",players,starts,{},None)
    assert len(plain["players"]) < len(players)
    events = {"e":[{"label":"home","value":43}]}
    doc, active = research._publication("soccer",players,starts,events,None, set(players))
    assert active == players and "players_z1" in doc
    path = tmp_path / "soccer" / "research.json"
    path.parent.mkdir()
    path.write_text(json.dumps(doc,separators=(",",":")))
    assert path.stat().st_size < research.READ_LIMIT
    restored = research.saved("soccer")
    assert restored["players"] == players and restored["events"] == events
    assert "players_z1" not in restored
    monkeypatch.setenv("SCOUT_COMPACT_RESEARCH", "0")
    assert research._publication("soccer",players,starts,events,None)[1] == plain["players"]


def test_invalid_packed_research_never_partially_decodes(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(research,"LOGICAL_BYTES",64)
    path = tmp_path / "soccer" / "research.json"
    path.parent.mkdir()
    for content in [b"x", zlib.compress(b"{}")[:-1], zlib.compress(b"{}")+b"x", zlib.compress(b" "*256+b"{}")]:
        path.write_text(json.dumps({"sport":"soccer","players":{},"players_z1":base64.b64encode(content).decode()}))
        research._read.cache_clear()
        assert not research.saved("soccer")


def test_id_precedence_and_legacy_tag_disambiguation():
    proof = {"source":"espn","event_id":"e","opponent_id":"25","team_id":"11"}
    team = entities.team("cfb","espn",{"id":25,"abbreviation":"SJS","name":"Spartans"})
    tags = member_research._history_tags([{"id":"e","teams":[team]}])
    legacy = {"opponent":"SJS"}
    assert member_research._against(legacy,proof,tags)
    assert not member_research._against({"opponent":"Spartans"},proof,tags)
    assert not member_research._against(dict(legacy,context={"opponent_id":"28"}),proof,tags)
    assert member_research._against({"opponent":"old","context":{"opponent_id":"25"}},proof,tags)
    ambiguous = member_research._history_tags([{"id":"e","teams":[team,dict(team,id="44")]}])
    assert not member_research._against(legacy,proof,ambiguous)
    vlr = dict(proof,source="vlr")
    mixed = {"map_contexts":[{"opponent_id":"25"},{"opponent_id":"26"}]}
    assert not member_research._against(dict(legacy,context=mixed),vlr,tags)
    assert member_research._against({"opponent":25},dict(proof,source="nhl"),{})
    assert not member_research._against({"opponent":"25"},proof,tags)


def test_point_history_exact_scope_and_no_grade(tmp_path):
    build(tmp_path, [offer(),dict(offer("q1"),scope="first_quarter"),dict(offer("wrong"),player="Pat Two")])
    source_ok(tmp_path, "wnba", NOW)
    path = tmp_path / "wnba/calendar/2026-09-01.json"
    info = json.loads(path.read_text())
    info["events"][0]["teams"][1]["history_tag"]="BBB"
    path.write_text(json.dumps(info))
    board = member.build(tmp_path, "wnba", now=iso(NOW))
    row, = [r for r in board["rows"] if r.get("research_log")]
    assert row["research_log"]["point"]["projection"] == 16
    assert row["research_log"]["point"]["n"] == 10
    assert len(row["meetings"]) == 10
    assert not any(r.get("forecast") or r.get("policy") for r in board["rows"])
    assert len(board["rows"]) == 3


def test_exact_signed_values_and_time_boundaries():
    samples = [(str(i),f"2026-10-0{i}T19:00:00Z",i-3) for i in (3,2,1)]
    p = history_point.estimate(samples, "7", before="2026-10-04T00:00:00Z")
    assert p["n"]==3 and -1 < p["projection"] < 0
    for bad in [samples[:2], samples+samples[:1], samples+[("7",samples[0][1],4)],
                samples+[("x","2026-10-04T00:00:00Z",4)],samples+[("x",samples[0][1],float("nan"))]]:
        assert history_point.estimate(bad, "7", before="2026-10-04T00:00:00Z") is None
    assert history_point.weighted([0,0,0])==0
    games = [{"event_id":e,"start_utc":s,"participation":"played","values":{"pra":33},
             "period_values":{"first_half":{"pra":12}}} for e,s,v in samples]
    row = {"event_id":"7","key":"k","stat":"pra","quotes":[{"line":19.5}]}
    assert board_view.player_rows([row],games)["k"]["point"]["projection"]==33
    assert board_view.player_rows([dict(row,scope="first_half")],games)["k"]["point"]["projection"]==12
    assert not board_view.player_rows([dict(row,scope="first_quarter")],games)


def test_no_proxy_for_wrong_format_or_period():
    o = {"sport":"tennis","scope":"full_game","platform":"prizepicks"}
    g = [{"event_id":str(i),"date":f"2026-10-0{i}T19:00:00Z","value":3,"best_of":3} for i in (1,2,3)]
    e = {"identity":{"player_id":"p","event_id":"e"},"scope":"full_game","context":{"best_of":3},
         "checked_at":"2026-10-05T00:00:00Z","games":g}
    assert research.history_point_for(o,e)["projection"] == 3
    assert not research.history_point_for(o,dict(e,context={"best_of":5}))
    assert not research.history_point_for(dict(o,scope="set1"),e)
    assert not research.history_point_for(dict(o,sport="soccer"),dict(e,scope="regulation"))
