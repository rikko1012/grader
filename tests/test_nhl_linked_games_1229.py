"""The same NHL games can be tallied at an independently verified line. No grade crosses."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

import grade_every as ge
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire, nhl_period
from sports.tests.test_nhl_position_1227 import NOW, UD, fixture, build, at, seal

PP = wire.PP
MARKETS = [
    ("power_play_points", "Power Play Points", "Power Play Points", "full_game"),
    ("plus_minus", "Plus Minus", "Plus/Minus", "full_game"),
    ("shots_on_goal", "1st Period Shots on Goal", "Shots On Goal", "first_period"),
]


def pack(other, at, log):
    choices = [["demon",other["line"],1]]
    compact = wire.pack(other)
    return [compact, [wire.seal(other, choices), choices],
            [wire.digest(["nhl", other["observed_at"], compact, at, None, log]), at, None, log]]


@pytest.fixture
def slate(tmp_path, monkeypatch):
    fixture(tmp_path, monkeypatch, book="C", official="C")
    doc = build(tmp_path, on="0")
    main, target = doc["rows"][:2]
    target.pop("research_log", None)
    target.pop("meetings", None)
    doc["rows"] = [target, main]
    d = doc["analysis_at"] = doc["built_at"]
    doc["feeds"][PP] = dict(doc["feeds"][UD])
    clock = [NOW.timestamp() + 1]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda:clock[0]))
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: (deepcopy(doc), "etag"))
    for key in ("SCOUT_NHL_LINKED_GAMES_1229", "SCOUT_RESEARCH_1220", "SCOUT_PP_LADDERS",
                "SCOUT_PP_PERIOD_PRICES", "SCOUT_GRADE_EVERY", "SCOUT_GEN_ALL_SPORTS",
                "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_ZERO_UNSUPPORTED"):
        monkeypatch.setenv(key, "1")

    def market(m=0):
        stat, label, peer_label, scope = MARKETS[m]
        o = seal(dict(target["offer"], stat=stat,label=label,scope=scope,line=.5))
        target.update(offer=o, no_forecast="line_not_graded" if m==2 else "stat_not_graded")
        donor = dict(o, platform=PP, event_id="nhl:prizepicks:10",player_id="nhl:prizepicks:11",
                     offer_id="1234", role="F", label=peer_label, line=1.5, variant="demon",
                     revision="f"*64, sides={"over":{"multiplier":None}})
        values = [0,1,2,0,-1 if m==1 else 0]
        log = dict(target["link"], stat=stat,scope=scope,
                   games=[[f"nhl:nhl:{i+101}", at(-(i+1)*86400), 8, n] for i,n in enumerate(values)])
        if m!=1:
            log["verified_splits"]=True
        if m==2:
            proof = ["C", 2, 9, donor["start"],at(-10),at(-11)]
            log["nhl_1p"]=[nhl_period.seal(donor, log, d, proof),proof]
        doc["research_prices"]={PP:dict(sport="nhl",platform=PP,seen=o["observed_at"],
                                        other=[pack(donor, d, log)])}
        return donor, log

    def snapshot():
        assert web._build(None, "nhl")[0] == 200
        return web._SNAP["nhl"]

    market()
    return doc, clock, market, snapshot, (UD,target["row_id"])


@pytest.mark.parametrize("i", range(3))
def test_same_games_recounted_only_at_target_price(slate, monkeypatch, i):
    d, clock, market, snap, k = slate
    peer, log = market(i)
    orig = deepcopy(d)
    with monkeypatch.context() as mp:
        mp.setenv("SCOUT_NHL_LINKED_GAMES_1229", "0")
        before = snap()
    after = snap()
    assert d == orig
    assert before["index"].keys() == after["index"].keys()
    assert before["coverage"]["with_history"] + 1 == after["coverage"]["with_history"]
    off, item = before["index"][k]["rec"], after["index"][k]
    r = item["rec"]
    assert r["history"]["nhl_linked_games"] and "nhl_position_reference" not in r["history"]
    assert not off["history"]["l10"] and r["history"]["l10"] == dict(n=5,over=2,under=3,push=0)
    donor = after["index"][PP,wire.rid(peer)]["rec"]
    assert donor["history"]["l10"]["over"] == 1
    assert "research_log" not in item["row"] and "point_estimate" not in r
    assert {a:v for a,v in r.items() if a not in ("history","history_until")} == {a:v for a,v in off.items() if a!="history"}
    status, card = web.line_doc(None,"nhl",*k,after)
    assert status==200 and card["record"]==r and card["forecast"] is None
    assert [x["value"] for x in card["history"]["series"]] == [g[3] for g in log["games"]]
    assert card["history"]["tally"]==r["history"]["l10"]
    assert not any(a["label"]=="Forward position" for a in card["context"]["rows"])
    baseline, candidate = [ge.view(x,now=clock[0]) for x in (off,r)]
    assert not candidate["slip_ok"] and candidate["research_only"]
    assert ge._donor_until(r,clock[0]) == ge._donor_until(off,clock[0])
    for field in ("projection","grade","units","units_model","side","p_over","p_under","p_side","no_stake","ap","donor_until"):
        assert baseline["scout"].get(field)==candidate["scout"].get(field)
    assert not ge._form(r)
    assert "unavailable" not in candidate["scout"]["validation"]["detail"].lower()


def test_discarded_witness_cannot_authorize_history(slate):
    d,clock,market,snap,k=slate
    anchor=d["rows"][1]
    del anchor["forecast"]["forecast_at"]
    index=snap()["index"]
    assert (UD,anchor["row_id"]) not in index
    assert not index[k]["rec"]["history"]["l10"]


@pytest.mark.parametrize("position", [4, 5])
def test_period_observations_expire_independently_of_price(slate, position):
    d,clock,market,snap,k=slate
    o,log=market(2)
    proof=log["nhl_1p"][1]
    proof[position]=at(-21575)
    log["nhl_1p"][0]=nhl_period.seal(o,log,d["analysis_at"],proof)
    d["research_prices"][PP]["other"]=[pack(o,d["analysis_at"],log)]
    on=snap()
    current=on["index"][k]["rec"]
    assert current["history"]["nhl_linked_games"]
    assert current["history_until"]==NOW.timestamp()+25
    clock[0]=current["history_until"]-.01
    assert web.line_doc(None,"nhl",*k,on)[1]["history"]["series"]
    clock[0]=current["history_until"]
    status,doc=web.line_doc(None,"nhl",*k,on)
    assert status==200 and not doc["history"]["series"]
    assert doc["record"]["offer"]==current["offer"]
    assert not snap()["index"][k]["rec"]["history"]["l10"]


@pytest.mark.parametrize("early",["analysis","target","witness","peer"])
def test_first_expiry_retires_only_evidence(slate,early):
    d,clock,market,snap,k=slate
    target,main=d["rows"]
    if early=="witness":
        main["join"]["expires_at"]=at(25)
    if early=="target":
        target["quote"]["expires_at"]=at(25)
    if early=="peer":
        peer,log=market()
        peer["observed_at"]=at(-275)
        d["feeds"][PP]["at"]=d["research_prices"][PP]["seen"]=peer["observed_at"]
        d["research_prices"][PP]["other"]=[pack(peer,d["analysis_at"],log)]
    on=snap()
    original=on["index"][k]["rec"]
    assert original["history"]["l10"] and web.price_state(on,*k)
    clock[0] = NOW.timestamp()+(180 if early=="analysis" else 25)
    assert original["history_until"]==clock[0] and not web.price_state(on,*k)
    status,card=web.line_doc(None,"nhl",*k,on)
    if early=="target":
        assert status==404
    else:
        assert status==200 and not card["history"]["series"]
        retired=web._retire_periods(None)
        assert retired["index"][k]["rec"]==card["record"]
        assert not card["record"]["history"]["l10"]
        assert card["record"]["offer"]==original["offer"] and original["history"]["l10"]
        assert "history_until" not in card["record"]


@pytest.mark.parametrize("fault", [
    "source_off", "other_feed", "stale", "future", "mismatch", "missing", "unknown", "roster", "forged",
    "start","line","player","team","role","duplicate","no_link","ambiguous","conflict","quote","quote_id",
    "event","future_game","own_game","twice","unsorted","negative","missing_split","wrong_scope","wrong_stat",
    "old_proof","extra_field","volume","not_finite","period_evidence","other_club","unverified","corrupt","unapproved",
])
def test_fail_closed_for_mismatches(slate, monkeypatch, fault):
    d,clock,market,snap,k=slate
    offer,log=market(2 if fault=="period_evidence" else 0)
    q,anchor=d["rows"]
    p=d["research_prices"][PP]
    if fault=="source_off":monkeypatch.setenv("SCOUT_RESEARCH_1220","0")
    if fault=="other_feed":d["feeds"][UD]["state"]="failed"
    if fault=="stale":d["analysis_at"]=at(-181)
    if fault=="future":d["analysis_at"]=at(5)
    if fault=="mismatch":anchor["identity"]["player_id"]="nhl:nhl:44"
    if fault=="missing":d["rows"].pop()
    if fault=="unknown":anchor["identity"]["source"]="different"
    if fault=="roster":anchor["inferred_roster"]=True
    if fault=="forged":q["_linked_games"]=True;q["_nhl_reference"]=log;d["rows"].pop()
    if fault=="start":offer["start"]=at(3000)
    if fault=="line":q["offer"]["variant"]="alternate"
    if fault=="player":offer["player"]="Someone else"
    if fault=="team":offer["team"]="other"
    if fault=="role":offer["role"]="D"
    if fault=="duplicate":d["rows"].append(dict(anchor,identity=dict(anchor["identity"],player_id="nhl:nhl:8")))
    if fault=="no_link":q.pop("link")
    if fault=="ambiguous":d["rows"].append(dict(q,quote=dict(q["quote"],fresh=False)))
    if fault=="quote":q["quote"]["observed_at"]=at(-20)
    if fault=="quote_id":anchor["join"]["offer_revision"]="2"*64
    if fault=="event":log["event_id"]="nhl:nhl:44"
    if fault=="future_game":log["games"][0][1]=at(1)
    if fault=="own_game":log["games"][0][0]=log["event_id"]
    if fault=="twice":log["games"][1][0]=log["games"][0][0]
    if fault=="unsorted":log["games"].reverse()
    if fault=="negative":log["games"][0][3]=-1
    if fault=="missing_split":log.pop("verified_splits")
    if fault=="wrong_scope":log["scope"]="first_period"
    if fault=="wrong_stat":log["stat"]="goals"
    if fault=="old_proof":anchor["identity"]["checked_at"]=at(-21600)
    if fault=="extra_field":log["prior_only"]=True
    if fault=="volume":log["games"]*=5
    if fault=="not_finite":log["games"][0][3]=True
    if fault=="period_evidence":log["nhl_1p"][1][0]="L"
    if fault=="other_club":anchor["offer"]["team"]="CCC"
    if fault=="unverified":anchor["identity"]["proof_sha256"]=""
    if fault=="unapproved":q["quote"]["missing_reason"]="refresh_pending"
    p["other"]=[pack(offer,d["analysis_at"],log)]
    if fault=="conflict":p["other"].append(pack(dict(offer,offer_id="444"),d["analysis_at"],log))
    if fault=="corrupt":p["other"][0][2][0]="0"*32
    saved=snap()["index"]
    if fault=="line":
        # Underdog alternate rows are rejected before matching.
        assert k not in saved
        return
    row=saved[k]
    assert not row["rec"]["history"]["l10"] and "_nhl_reference" not in row["row"]
