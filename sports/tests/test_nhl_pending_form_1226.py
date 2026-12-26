"""Current games only. No extra box query and no pending chance or grade."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
import json
import sqlite3
import time

import pytest

from sports.new_sports import current_quotes, forecast, identity, member, member_research, store
from sports.new_sports.nhl_pending import Pending
from sports.tests.test_nhl_quote_ids_1226 import offer
from sports.tests.test_nhl_exact_1226 import AT, ASOF, NEXT, UD, details

NOW = datetime.fromisoformat(ASOF)


def at(seconds):
    return (NOW + timedelta(seconds=seconds)).isoformat()


def facts():
    candidate = offer("a", start=NEXT, player="Skater 4", observed_at=at(-2), stat="goals", line=.5,
                      label="Goals", revision="f"*64)
    old = dict(candidate, revision="a"*64, observed_at=at(-120), line=1.5)
    event = dict(sport="nhl", id="nhl:nhl:900", source="nhl", observed_at=AT, start=NEXT,
                 status="scheduled", teams=[dict(id=1, aliases=["AAA"]),dict(id=2, aliases=["BBB"])])
    skater = dict(sport="nhl", id="nhl:nhl:4", name="Skater 4", team_id=1, observed_at=AT, role="D")
    proof = identity.resolve(old, [event], [skater], now=at(-115))
    assert proof["resolved"]
    quote = {k:old[k] for k in ("platform","offer_id","event_id","player_id","stat","scope","line",
                                 "start","sides","revision","variant")}
    receipt = dict(version=forecast.VERSION, artifact_sha256=forecast.ARTIFACT_SHA256, status="ok",
                   sport="nhl", availability_mode="observed", evidence="prospective", quote=dict(quote,fresh=True),
                   shadow=dict(clock="wall", offer=old), player_id=skater["id"], event_id=event["id"],
                   identity=proof, forecast_at=at(-115), captured_at=at(-114), projection=9.92,
                   outcome_probs={"over":.8,"under":.2,"push":0}, platform=UD, offer_id="a", market="goals",
                   period="full_game", line=1.5, start_at=NEXT)
    assert member.join_problem(old, receipt, NOW) is None
    return candidate, receipt, [event], [skater], [g for g in details()[0] if g["player_id"] == skater["id"]]


def test_full_build_still_pending_and_repricing_cannot_copy_the_previous_price(tmp_path, monkeypatch):
    candidate, receipt, events, players, source = facts()
    sibling = dict(candidate, offer_id="b", revision="b"*64, label="Shots on Goal", stat="shots_on_goal")
    offers = [candidate, sibling]
    def read(root, sport, now, counts, feeds, *a):
        feeds[UD] = {"state":"ok","at":at(-2)}
        return [(UD,o) for o in offers]
    monkeypatch.setattr(member, "read_offers", read)
    monkeypatch.setattr(member, "source_success", lambda *a:NOW.timestamp()-12)
    monkeypatch.setattr(member_research.discover,"load",lambda *a:(events,players))
    store.append(tmp_path/"nhl/history.db",source)
    with closing(sqlite3.connect(tmp_path/forecast.DB_NAME)) as con, con:
        con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
        con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)",("id",json.dumps(receipt),"nhl",UD,"a",
                                                                   forecast.VERSION,"ok",at(-115)))
    monkeypatch.setenv("SPORTS_NHL_WINDOW_REUSE","0")
    calls = []
    raw = store.history
    def counted(*a,**kw):
        calls.append(a[2])
        return raw(*a,**kw)
    monkeypatch.setattr(store,"history",counted)
    def build(**more):
        env = dict(SCOUT_MEMBER_WORKLOAD="0",SCOUT_RESEARCH_1220="0")
        env.update(more)
        return member.build(tmp_path,"nhl",now=NOW,env=env)
    baseline = build(SCOUT_QUOTE_HISTORY="0")
    assert calls == ["nhl:nhl:4"]
    calls.clear()
    result = build()
    assert calls == ["nhl:nhl:4"]
    assert result["rows"][:1] == baseline["rows"]
    assert result["counts"]["withheld_transient"] == result["counts"]["nhl_pending_logs"] == 1
    assert result["counts"]["prices_underdog_expected"] == 2 and not result["counts"]["rows_joined"]
    row = result["rows"][-1]
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["offer"]["revision"] == candidate["revision"] and row["offer"]["line"] == .5
    assert row["research_log"]["games"][0][3] == 1 and row["research_log"]["history_at"] == ASOF
    assert set(row) == {"row_id","no_forecast","offer","quote","research_log"}
    assert "point" not in row["research_log"]
    import workspace_newsports as web
    assert not web._bare_problem(row,"nhl",NOW.timestamp())
    shown = web._bare_record(row,"nhl")
    assert shown["history"]["l10"] == {"n":1,"over":1,"under":0,"push":0}
    assert shown["research_only"] and not shown["slip_ok"]
    assert all(shown["scout"][k] is None for k in ("grade","units","projection","side","p_side"))
    rid = row["row_id"]
    renewed = current_quotes._reconcile("nhl",rid,dict(candidate,observed_at=at(-1)),row,None,NOW)
    assert renewed["research_log"] == row["research_log"]
    moved = current_quotes._reconcile("nhl",rid,dict(candidate,line=3.5,revision="c"*64),row,None,NOW)
    assert "research_log" not in moved
    assert len(build(SCOUT_NEWSPORT_CURRENT_QUOTES="0")["rows"]) == 1
    offers.pop()
    calls.clear()
    assert not build()["rows"] and not calls


@pytest.mark.parametrize("why", ["identity","role","id","team","period","archived","relisted","same","time","source",
                                  "unplayed","later","missing","ambiguous","dead","stale","start","official","held","limit"])
def test_unsafe_bindings_do_not_upgrade_pending_quotes(why):
    offer,receipt,events,players,boxes = facts()
    if why=="identity": receipt["identity"]["team_id"]=19
    if why=="role": offer["role"]="C"
    if why=="id": offer["player_id"]="nhl:underdog:bad"
    if why=="team": offer["team"]="BBB"
    if why=="period": offer["scope"]="first_period"
    if why=="archived": receipt["status"]="refused"
    if why=="relisted": offer["offer_id"]="b"
    if why=="same": offer["line"]=1.5
    if why=="time": offer["observed_at"]=at(-115)
    if why=="source": boxes[0]["source"]="other"
    if why=="unplayed": boxes[0]["context"]["completed"]=False
    if why=="later": boxes[0]["known_at"]=at(10)
    if why=="missing": boxes[0]["stats"].pop("goals")
    if why=="ambiguous": players.append(dict(players[0],id="nhl:nhl:5"))
    if why=="stale": players[0]["observed_at"]=at(-21590)
    if why=="start": offer["start"]=at(3200)
    if why=="official": events[0]["id"]="nhl:nhl:901"
    pending = Pending(NOW)
    pending.stage(member.row_id("nhl",UD,offer["offer_id"]),offer,receipt)
    pending.observe(players[0]["id"],boxes,events,players,ASOF,{},time.monotonic()+(-1 if why=="dead" else 1))
    doc={"rows":[],"counts":{}}
    if why=="held":
        doc["rows"].append({"offer":offer,"row_id":"sibling","source_lock":at(10)})
    before = deepcopy(doc)
    pending.publish(doc,200,40 if why=="limit" else 50000)
    assert doc == before
