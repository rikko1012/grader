"""Wire the private NFL targets to the same slate, without enlarging the model's player list."""
import json
import sqlite3
from types import SimpleNamespace as Obj

import pytest

from sports.model import forward, fwdrec, nop1
from sports.tests.test_nop1 import (hist, news, AT, EV, START, WILLIAMS, BURDEN, CLOCK,
                                     SIDES, SEEN, TEST_REG, _ro)


def test_production_capture_can_be_disabled(monkeypatch):
    monkeypatch.delenv("SPORTS_SHADOW_NOP1", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    assert forward._extra_nfl("nfl", {}, {}) is None
    monkeypatch.setenv("RENDER_SERVICE_ID","service")
    assert forward._extra_nfl("nba", {}, {}) is None
    assert "pass_att" not in forward._extra_nfl("nfl", {"pass_att":{}}, {})["markets"]
    assert forward._extra_nfl("nfl", {}, {})["markets"] == set(nop1.MARKETS)
    monkeypatch.setenv("SPORTS_SHADOW_NOP1","0")
    assert forward._extra_nfl("nfl", {}, {}) is None


def _offer(i, player, stat, **kw):
    return str(i), Obj(**dict(dict(platform="prizepicks", event_id=EV, offer_id="x"+str(i), stat=stat,
                         league="nfl", source_stat=stat, source_updated_at=None, observed_at=SEEN, known_at=SEEN,
                         player_id="nfl:player:espn:"+player, scope="full_game", availability="open",
                         variant="standard", promotional=False, sides=SIDES, line=31.5 if stat=="pass_att" else 4.5,
                         offered_sides=lambda:("over","under")),**kw))


@pytest.mark.parametrize("mixed",[True,False])
def test_nfl_only_research_players_share_identity_checks_but_never_grades(
        hist, news, tmp_path, monkeypatch, mixed):
    ev=Obj(event_id=EV, status="scheduled", start_utc=START, home_team_id="sea", away_team_id="chi")
    offers=[_offer(1,WILLIAMS,"pass_att"),_offer(2,BURDEN,"targets"),
            _offer(3,WILLIAMS,"pass_cmp",availability="removed"),
            _offer(4,WILLIAMS,"pass_td",scope="first_half"), _offer(5,"unknown","targets")]
    if mixed:
        offers.append(_offer(6,BURDEN,"rec"))
    monkeypatch.setenv("SPORTS_SHADOW_NOP1","1")
    monkeypatch.setenv("SPORTS_NEWS_DB",str(news))
    monkeypatch.setattr(fwdrec.config,"DATA_DIR",tmp_path)
    monkeypatch.setattr(fwdrec,"_now",lambda:CLOCK)
    monkeypatch.setattr(nop1.Recorder,"PROTOCOLS",{"*":dict(id=nop1.PROTOCOL_ID,hash=nop1.PROTOCOL,registration=TEST_REG)})
    monkeypatch.setattr(forward.store,"events",lambda *a:[("e",ev)])
    monkeypatch.setattr(forward,"_teams",lambda *a:{})
    monkeypatch.setattr(forward,"_current_team",lambda *a:{o.player_id:"chi"for _,o in offers})
    monkeypatch.setattr(forward,"_slate_offers",lambda *a,**k:iter(offers))
    monkeypatch.setattr(forward.started_games,"on",lambda:False)
    hcon=_ro(hist)
    hcon.row_factory=sqlite3.Row
    scon=sqlite3.connect(":memory:")
    scon.execute("CREATE TABLE records (record_id TEXT PRIMARY KEY, revision INTEGER, observed_at TEXT)")
    scon.executemany("INSERT INTO records VALUES (?,1,?)",[(rid,SEEN)for rid,o in offers])
    out={}
    extra=forward._extra_nfl("nfl", {"rec":1},out)
    live=forward.upcoming_rows(scon,hcon,"nfl",AT)
    assert live==forward.upcoming_rows(scon,hcon,"nfl",AT,research=extra)
    assert len(live[0])==int(mixed)
    assert not any(p.endswith(":"+WILLIAMS)for _,p in live[1])
    assert len(extra["maps"][0])==2 and len(extra["offers"])==3
    forward._finish_extra(scon,hcon,AT,extra,out,None)
    report=out["shadow_nop1"]
    assert report["written"]==2 and report["unmapped_player"]==1,report
    assert report["unmapped_pairs"]==1 and report["errors"]==0
    con=sqlite3.connect(tmp_path/"model"/"shadow.db")
    entries=[json.loads(x[0])for x in con.execute("SELECT row_json FROM nop1_rows")]
    assert {x["stat"]for x in entries}=={"pass_att","targets"}
    assert all(x["kind"]=="research_control" and "baseline" not in x for x in entries)
    assert con.execute("SELECT COUNT(*) FROM fwd_pending").fetchone()[0]==0
    con.close()
    hcon.close()
    scon.close()
    monkeypatch.setattr(nop1,"record",lambda *a,**k:1/0)
    forward._finish_extra(None,None,AT,extra,out,None)
    assert out["shadow_nop1"]=={"error":"ZeroDivisionError"}
