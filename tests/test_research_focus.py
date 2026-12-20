"""Cross-source alignment, no invented results, and no writer on the card read path."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
import json
import sqlite3
import sys

import pytest

import research_focus as f

NOW = datetime(2026, 12, 19, tzinfo=timezone.utc)
PICK = {"id": 8, "scope": "12", "prop": "kills", "match_slug": "hltv-123", "player_id": 55,
        "player": "R", "opponent": "T", "team": "U", "book": "prizepicks", "line_type": "standard",
        "lambda": 25.5, "line": 26.5, "actual": 24, "status": "settled",
        "logged_at": "2026-12-17T17:00:00Z", "match_start": "2026-12-17T18:00:00Z"}
SERIES = dict(id=123, team="U", player_id=55, date="2026-12-17", player="R", maps=[11,13])
R = SimpleNamespace(_norm=str.lower, _same_team=lambda a,b: a == b, scope_value=lambda maps,*args:sum(maps))


@pytest.mark.parametrize("mod", [
    {"match_slug": "123"}, {"match_slug":"bo3-123"}, {"prop":"hs"}, {"player_id":56}, {"team":"T"},
    {"opponent":"U"}, {"book":None}, {"line_type":"demon"}, {"status":"cancelled"}, {"actual":23},
    {"logged_at":PICK["match_start"]}, {"logged_at":"2026-12-17T18:01:00Z"}, {"logged_at":None},
    {"scope":None}, {"scope":"1"}, {"lambda":float("nan")}, {"line":False}, {"match_start":"2026-12-16T18:00:00Z"}
])
def test_strict_cs2_pregame_only(mod):
    doc=dict(series=[SERIES])
    assert f._verified(R,PICK,doc,[{**PICK,**mod}],NOW)=={}


def test_freshest_exact_offer_one_per_player_series():
    early=dict(PICK,id=7,book="underdog",logged_at="2026-12-17T16:00:00Z")
    assert list(f._verified(R,PICK,dict(series=[SERIES]),[PICK,early],NOW).values()) == [PICK]
    assert not f._verified(R,PICK,dict(series=[SERIES,dict(SERIES,player_id=500)]),[PICK],NOW)


def test_cold_database_read_never_creates_database(tmp_path,monkeypatch):
    path = tmp_path / "two & one #1.db"
    monkeypatch.setitem(sys.modules,"picklog",SimpleNamespace(DB=path))
    assert f._picks({"123"})==[]
    assert not path.exists()
    db=sqlite3.connect(path)
    try:
        cols=list(PICK)
        db.execute("CREATE TABLE picks ("+",".join(cols)+",test)")
        db.execute("CREATE INDEX picks_match ON picks(match_slug)")
        for test in (0,1):
            db.execute("INSERT INTO picks VALUES ("+",".join(["?"]*(len(cols)+1))+")",(*PICK.values(),test))
        db.commit()
    finally:
        db.close()
    stamp=path.stat().st_mtime_ns
    assert f._picks({"123"})==[PICK]
    assert path.stat().st_mtime_ns==stamp


def test_community_data_omits_internal_ids():
    x=f._public(dict(sport="lol",rows=[dict(player="A",value=3,id="internal",pid=42,date="2026-01-01")]),"lol","similar",{})
    assert x["data"]["rows"]==[dict(player="A",value=3,date="2026-01-01")]


def test_match_price_proof_before_derived_results():
    now=datetime.now(timezone.utc)
    m=dict(teams=["A","B"], source="Test", p_team=.47,
           seen_at=(now-timedelta(seconds=10)).isoformat(),expires_at=(now+timedelta(seconds=10)).isoformat())
    def public(m):
        return f._public(dict(sport="cs2", moneyline=m),"cs2","matchup",dict(team="A",opponent="B"))
    assert public(m)
    for patch in (dict(teams=["A","C"]),dict(source=""),dict(seen_at=m["expires_at"]),dict(expires_at=m["seen_at"])):
        assert public(dict(m,**patch)) is None


def test_ungrouped_sports_and_dota_share_their_exact_window(monkeypatch):
    import workspace_newsports as ns
    import workspace_dota as dota
    games = [{"value":v} for v in (4,4,3,1,0)*4]
    rec = {"player":{"source_id":"X"}, "market":{"stat":"kills"},"offer":{"line":3, "offer_id":"r", "platform":"prizepicks"},
           "history":{"l10":{"n":10, "under":4, "over":4}}}
    monkeypatch.setenv("SCOUT_RESEARCH_1220","1")
    h=ns._past_tally(games,dict(line=3,scope="full_game"))
    dota._recent_trends([rec], {"r": games})
    assert h["trend"]==rec["history"].pop("trend")==[2.4,6,6,15,2]
    rec["market"]["stat"]="fantasy_score"
    dota._recent_trends([rec], {"r": games})
    assert "trend" not in rec["history"]
    rec["market"]["stat"]="kills"
    monkeypatch.setenv("SCOUT_RESEARCH_1220","0")
    dota._recent_trends([rec], {"r": games})
    assert "trend" not in rec["history"]
    assert "trend" not in ns._past_tally(games,dict(line=3,scope="full_game"))
