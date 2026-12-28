"""Verify disabled behavior and the exact post-guard evidence read."""
from contextlib import closing
from copy import deepcopy
from types import SimpleNamespace
import json
import sqlite3

import pytest

from sports.model import astra_snapshot as snap
from sports.tests.test_astra_phase4_integration_1228 import active, at, market, player


def _data(player, market):
    row, q, summary, ctx = market
    pid, tid = row["player_id"], row["team_id"]
    ev = SimpleNamespace(start_utc=at(60), home_team_id=tid, away_team_id="B", status="scheduled")
    lines = {row["event_id"]:dict(spread=-10., observed_at=at(-6))}
    games, boxes = [], {}
    for i, g in enumerate(player["observations"]):
        parts = g["players"][0]["stats"]
        eid = g["event_id"]
        games.append(dict(event_id=eid, team={"team_id":tid, "abbr":"H1"}, start_utc=g["start_utc"],
                          source=["espn"], observed_at=g["observed_at"], parts=parts, values=parts,
                          participation="played"))
        own = dict(game_id=i, start_utc=g["start_utc"], played=1, team="H1", opp="B", min=32)
        boxes[pid,eid] = own
        boxes[ctx["injuries"][0]["player_id"],eid] = dict(own, played=i%2, min=30 if i%2 else 0)
    return dict(rows=[row],games=games, views={row["key"]:summary}, events={row["event_id"]:(None,ev,None)},
                glines=lines, forecasts={}, boxes=boxes, injuries=lambda _:ctx["injuries"], held=lambda *_:None)


def _read(root):
    with closing(sqlite3.connect(root / "astra.sqlite")) as c:
        return json.loads(c.execute("SELECT body FROM astra_board").fetchone()[0])["records"]


def _native(row,q):
    q.update(forecast_id="fc")
    return dict(fc=dict(event_id=row["event_id"], player_id=row["player_id"], league="nba",
                        stat=row["stat"], scope=row["scope"], offer_record_id=q["record_id"], for_revision=1,
                        line=q["line"], forecast_id="fc", model_version="sm-1", research_only=False,
                        forecast_at=at(-7), p_over=.6,p_under=.4,p_push=0.))


def test_no_flags_no_sidecar(monkeypatch,tmp_path):
    for flag in ("SPORTS_UNIVERSAL_PROJECTOR","SPORTS_EDGE_SIGNALS","SPORTS_CORRELATION_ENGINE"):
        monkeypatch.delenv(flag,raising=False)
    assert snap.begin(tmp_path,"nba",at(0)) is None
    assert not list(tmp_path.iterdir())


def test_materialize_and_keep_private(player,market,tmp_path):
    args = _data(player, market)
    before = deepcopy(args)
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    totals = b.finish()
    assert args == before
    assert totals["saved"] and totals["records"] == totals["projections"] == 1, totals
    record = _read(tmp_path)["offer:1"]
    assert set(record["edge_tags"]) == {"back_to_back","blowout","injury_cascade"}
    assert record["point"] == args["views"]["r"]["point"]
    assert "projection_mean" not in record and "p_over" not in record and "units" not in record
    assert record["absence_split"]["with_n"] == record["absence_split"]["without_n"] == 6
    older = snap.begin(tmp_path,"nba",at(-1))
    assert not older.finish()["saved"]
    assert _read(tmp_path)["offer:1"] == record
    refreshed = snap.begin(tmp_path,"nba",at(1))
    assert refreshed.finish()["saved"]
    assert _read(tmp_path) == {}


@pytest.mark.parametrize("bad", ["status","expired","hold","withheld","disputed","time","oversize"])
def test_abstains_on_invalid_or_exhausted_inputs(bad, player, market, tmp_path, monkeypatch):
    args = _data(player, market)
    r,q,_,_ = market
    if bad == "status":
        args["events"][r["event_id"]][1].status="postponed"
    if bad == "expired":
        q["expires_at"] = at(0)
    if bad == "hold":
        args["held"] = lambda *_:"av_out"
    if bad == "withheld":
        q["x"] = {"wh":"held_by_source"}
    if bad == "disputed":
        r["quotes"].append(deepcopy(q))
    if bad == "time":
        monkeypatch.setattr(snap,"MAX_SECONDS",0.)
    if bad == "oversize":
        q["offer_id"]="x"*10000
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    assert b.finish()["records"] == 0 and not _read(tmp_path)


def test_no_context_spillover_or_new_probabilities(player,market,tmp_path):
    args = _data(player,market)
    row,q,_,_ = market
    args["forecasts"] = _native(row,q)
    q["cal"] = dict(po=.46,pu=.44,pp=.1)
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    assert b.finish()["near_even"] == 1
    record = _read(tmp_path)["offer:1"]
    assert "point" not in record and record["coin_flip"] is True
    args["forecasts"]["fc"]["for_revision"] += 1
    b = snap.begin(tmp_path,"nba",at(1))
    b.player(**args)
    assert b.finish()["near_even"] == 0
    assert "coin_flip" not in _read(tmp_path)["offer:1"]


def test_same_revision_two_independent_snapshots(player, market, tmp_path):
    args = _data(player,market)
    row,q,_,_ = market
    args["forecasts"] = _native(row,q)
    for platform in ("fanduel","betrivers"):
        row["quotes"].append(dict(q,platform=platform,variant="main",record_id=platform,offer_id=platform+"id",
                               sides=[dict(side=side,offered=True,price_format="decimal",price=1.91) for side in ("over","under")]))
    args["injuries"] = lambda _: []
    b = snap.begin(tmp_path,"nba",at(-6))
    b.player(**args)
    assert b.finish()["steam"]==0
    prior = _read(tmp_path)["offer:1"]
    for key in ("revision","platform","observed_at","offer_id","rule_version"):
        assert snap._match_pair(prior,dict(q,**{key:"changed"}),row,snap._at(at(0))) is None
    assert snap._match_pair(prior,q,row,prior["until"]) is None
    for book in row["quotes"][1:]:
        book.update(observed_at=at(-1),last_seen_at=at(-1))
        book["sides"][0]["price"],book["sides"][1]["price"]=1.60,2.30
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    assert b.finish()["steam"] == 1, b.records
    assert _read(tmp_path)["offer:1"]["steam"]["side"] == "over"


def test_never_uses_postgame_or_cross_team_box(player,market,tmp_path):
    args = _data(player,market)
    r,q,_,_ = market
    r.update(stat="pra")
    args["views"]={}
    games = args["games"]
    games[0]["observed_at"]=at(1)
    games[1]["team"]["team_id"]="other"
    games[2]["parts"].pop("assists")
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    assert b.finish()["paired"]==1, b.records
    result = _read(tmp_path)["offer:1"]
    assert result["paired_games"] == 9
    # Combo absence evidence must use all and only the same nine complete
    # historical games as the covariance estimate, never games 0 through 2.
    split = result["absence_split"]
    assert (split["with_n"], split["without_n"]) == (5, 4)
    valid = [sum(g["values"][k] for k in ("points","assists","rebounds")) for g in games[3:]]
    assert split["baseline"] == round(sum(valid)/9, 4)
    assert split["with_mean"] == round(sum(valid[::2])/5, 4)
    assert split["without_mean"] == round(sum(valid[1::2])/4, 4)
    assert split["adjusted_mean"] == pytest.approx(split["baseline"] + split["shrunk_difference"]*5/9,
                                                   abs=0.0002)


def test_no_stale_context_or_lookahead_in_box(player,market,tmp_path):
    args = _data(player,market)
    r,q,_,ctx = market
    args["glines"][r["event_id"]]["observed_at"]=at(1)
    for (pid,_),box in args["boxes"].items():
        if pid != r["player_id"]:
            box["team"]="other"
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    assert b.finish()["saved"]
    rec = _read(tmp_path)["offer:1"]
    assert "blowout" not in rec["edge_tags"] and "absence_split" not in rec


def test_busy_diagnostics_do_not_change_forecasts(player,market,tmp_path):
    args = _data(player,market)
    before = deepcopy(args)
    (tmp_path/"astra.sqlite").write_bytes(b"bad database"*100)
    b = snap.begin(tmp_path,"nba",at(0))
    b.player(**args)
    totals = b.finish()
    assert not totals["saved"] and totals["error"] == "DatabaseError" and args == before


def test_worker_switches_are_visible_without_becoming_defaults():
    import scout_flags as flags
    env = {}
    flags.apply(flags.SPORTS, env)
    assert set(flags.ASTRA_OPT_IN).isdisjoint(env)
    assert "astra" not in flags.effective(flags.WEB,env)
    shown = flags.effective(flags.SPORTS, env)["astra"]
    assert set(shown) == set(flags.ASTRA_OPT_IN) and not any(shown.values())
    env.update(SPORTS_EDGE_SIGNALS="on", SPORTS_CORRELATION_ENGINE="unexpected-value")
    shown = flags.effective(flags.SPORTS,env)["astra"]
    assert shown["SPORTS_EDGE_SIGNALS"] and not shown["SPORTS_CORRELATION_ENGINE"]
    assert "unexpected-value" not in json.dumps(shown)


def test_actual_snapshot_writes_only_private_diagnostics(tmp_path,monkeypatch):
    from sports import snapshots,store
    from sports.tests import helpers as h
    from sports.contracts import Membership,Player,Team
    pid = "nba:player:espn:3134907"
    now = "2026-10-23T20:03:00Z"
    with closing(store.connect()) as con:
        for t in h.NBA_TEAMS:
            store.put(con,Team(team_id=f"nba:team:espn:{t['id']}",league="nba",abbr=t['abbr'],
                               name=t["name"],observed_at=h.T0, known_at=h.T0))
        store.put(con,Player(player_id=pid, league="nba", name="Karl-Anthony Towns",position="C",status="active",
                             observed_at=h.T0, known_at=h.T0))
        store.put(con,Membership(player_id=pid,team_id=h.NY,valid_from="2026-07-01T00:00:00Z",
                                 source="espn",observed_at=h.T0,known_at=h.T0))
        for i in range(12):
            eid = f"nba:espn:{110+i}"
            store.put(con,h.event(eid=eid,status="final",start=f"2026-10-{22-i:02d}T22:00:00Z"))
            for part,val in (("pts",18+i),("ast",i%4),("reb",10-i%3)):
                store.put(con,h.stat(part=part,value=float(val),eid=eid,observed_at=h.T0))
        store.put(con,h.event())
        rid = store.put(con,h.offer(oid="pp:pra",stat="pra",line=30.5))["record_id"]
        con.commit()
        for flag in ("SPORTS_EDGE_SIGNALS","SPORTS_CORRELATION_ENGINE","SPORTS_UNIVERSAL_PROJECTOR"):
            monkeypatch.delenv(flag,raising=False)
        snapshots.build(con,"nba",now=now,base=tmp_path/"off",results=False)
        assert not (tmp_path/"off/nba/astra.sqlite").exists()
        for flag in ("SPORTS_EDGE_SIGNALS","SPORTS_CORRELATION_ENGINE","SPORTS_UNIVERSAL_PROJECTOR"):
            monkeypatch.setenv(flag,"1")
        snapshots.build(con,"nba",now=now,base=tmp_path/"on",results=False)
        rec = _read(tmp_path/"on/nba")[rid]
        assert rec["paired_games"]==12 and rec["point"]["n"]==12
        assert "back_to_back" in rec["edge_tags"]
        assert rec["variance"] != rec["independent_variance"]
        for name in ("board.json","board_view.json","forecasts.json"):
            a=json.loads((tmp_path/"on/nba"/name).read_bytes())
            b=json.loads((tmp_path/"off/nba"/name).read_bytes())
            for data in (a,b):
                data.pop("built_at",None)
                data.pop("generation",None)
            assert a==b, name
