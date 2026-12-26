"""No older offer ID may supply a current forecast, role, price, side or stake."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import current_quotes as cq, member as m

NOW = datetime(2026,12,26,21,16,tzinfo=timezone.utc)
BOOK = "underdog"
A = "9aa8abab-ab49-40dd-bd25-8494333a7242"
B = "87ffa9ed-751b-43ae-84d2-000000000002"


def at(t):
    return (NOW+timedelta(seconds=t)).isoformat()


def rid(key):
    return m.row_id("cfb",BOOK,key)


def pair(scope="full_game", *, forecast=False):
    prefix = {"full_game":"", "first_half":"1H ", "q1":"1Q "}[scope]
    o = dict(sport="cfb",platform=BOOK,player_id="cfb:underdog:7feca423-1234-1234-890a-112233445566",
             offer_id=A,player="Player Name",role="WR",event_id="cfb:underdog:2901",team="AAA",opponent="BBB",
             team_name="Team A",opponent_name="Team B",teams=["AAA","BBB"],match="AAA @ BBB",stat="rec_yds",
             variant="standard",scope=scope,label=prefix+"Receiving Yards",start=at(900),revision="a"*64,line=10.5,
             observed_at=at(-95),sides={"over":{"multiplier":1.02},"under":{"multiplier":.9}})
    after = dict(o, offer_id=B, line=13.5, revision="b"*64, observed_at=at(-5), sides={"over":{"multiplier":.78}})
    old = m._bare_row("cfb",rid(A),o,NOW-timedelta(seconds=90))
    proof = dict(event_id="cfb:espn:921",player_id="cfb:espn:5555")
    games = [["cfb:espn:91",at(-86400),"BBB",61],["cfb:espn:90",at(-8*86400),"CCC",9]]
    if forecast:
        old.pop("quote")
        old.pop("no_forecast")
        old.update(identity=dict(proof,checked_at=at(-179),proof_sha256="d"*64,source="espn"),
                   history={"games":[dict(event_id=k,start=t,value=v) for k,t,_,v in games]},
                   forecast={"id":"old","projection":22.0}, policy={"units":1,"grade":"A"},
                   join=dict(quote_fresh=True,quote_observed_at=o["observed_at"],offer_revision=o["revision"],
                             evaluated_at=at(-90),expires_at=at(200),forecast_confirmed_at=at(-180),
                             source_checked_at=at(-240),forecast_receipt_id="old"))
    else:
        old.update(link={"event_id":proof["event_id"]},
                   research_log=dict(proof,scope=scope,stat=o["stat"],games=games,point=41))
        if scope!="full_game":
            old["research_log"]["verified_splits"]=True
    base = dict(sport="cfb", rows=[old], counts={}, built_at=at(-90),source={"last_success":at(-240)},
                expires_at=at(90),feeds={BOOK:dict(state="ok",at=at(-95))})
    return base,after


def collect(base, after, *, extra=(), change=None):
    captured={rid(o["offer_id"]):o for o in (after,*extra)}
    doc=cq._combine("cfb",base,base,{BOOK:(m._instant(at(-5)),captured)},NOW)
    if change:
        change(doc)
    before=deepcopy(doc["rows"])
    cq._restore("cfb",doc,{r["row_id"]:r for r in base["rows"]},NOW)
    for prior,current in zip(before,doc["rows"]):
        assert {k:v for k,v in current.items() if k!="research_log"} == {k:v for k,v in prior.items() if k!="research_log"}
    return next(r for r in doc["rows"] if r["row_id"]==rid(after["offer_id"]))


@pytest.mark.parametrize("scope,forecast", [("full_game",True),("full_game",False),("first_half",False),("q1",False)])
def test_only_completed_game_values_survive(scope,forecast):
    base,after=pair(scope,forecast=forecast)
    row=collect(base,after)
    assert set(row)=={"row_id","offer","quote","research_log","no_forecast"}
    assert row["quote"]["missing_reason"]=="refresh_pending"
    assert row["offer"]["sides"]==after["sides"] and row["offer"]["line"]==13.5
    assert row["offer"]["offer_id"]==B and row["row_id"]==rid(B)
    log=row["research_log"]
    assert log["scope"]==scope and log["history_at"]==at(-90) and not log.get("point")
    assert [g[3] for g in log["games"]]==[61,9]
    assert bool(log.get("verified_splits"))==(scope!="full_game")
    import workspace_newsports as web
    rec=web._bare_record(row,"cfb")
    assert rec["history"]["l10"]==dict(n=2,over=1,under=1,push=0)
    assert not rec["slip_ok"] and rec["research_only"]
    assert all(rec["scout"][k] is None for k in ("grade","side","projection","units","p_over","p_side"))


@pytest.mark.parametrize("field,value", [
    ("player","Other"), ("player_id","cfb:underdog:afca0001-0011-0011-0011-000000000002"),
    ("team","BBB"), ("opponent","CCC"), ("opponent_name","Third"), ("role","QB"), ("start",at(901)),
    ("event_id","cfb:underdog:2903"), ("stat","rush_yds"), ("scope","q1"), ("label","1Q Receiving Yards"),
    ("revision","a"*64), ("line",10.5), ("teams",["BBB","AAA"]), ("match","BBB @ AAA"),("observed_at",at(-6))
])
def test_changed_contract_is_not_a_relist(field,value):
    base,after=pair()
    after[field]=value
    assert "research_log" not in collect(base,after)


@pytest.mark.parametrize("why", ["missing", "duplicate_old", "ambiguous", "alive", "stale", "stale_source",
                                "clock", "late_game", "wrong_source", "bad_pair", "roster","wrong_period",
                                "unrecognized", "held", "truncated", "bad_feed", "foreign","chained","incomplete"])
def test_fail_closed(why):
    base,after=pair("first_half")
    old=base["rows"][0]
    proof=old["research_log"]
    other=dict(after,offer_id="cfaaaa00-1111-1234-aaa9-000000000002")
    extra=[]
    if why=="missing": proof.pop("verified_splits")
    if why=="duplicate_old":
        base["rows"].append(dict(old,row_id=rid(other["offer_id"]),offer=other))
    if why=="ambiguous": extra=[other]
    if why=="alive": extra=[dict(old["offer"],observed_at=at(-5))]
    if why=="stale": old["quote"]["expires_at"]=at(-1)
    if why=="stale_source": base["source"]["last_success"]=at(-21600)
    if why=="clock": base["built_at"]=at(-35)
    if why=="late_game": proof["games"][0][1]=at(-60)
    if why=="wrong_source": proof["games"][0][0]="cfb:ud:515"
    if why=="bad_pair": old["offer"]["pair"]=[{"id":1}]
    if why=="roster": old["link"]["player_id"]="cfb:espn:111"
    if why=="wrong_period": proof["scope"]="full_game"
    if why=="unrecognized": after["label"]=old["offer"]["label"]="1H Mystery"
    if why=="held": old["source_lock"]=at(500)
    if why=="truncated": base["counts"]["over_byte_cap"]=1
    if why=="foreign": proof["player_id"]="cfb:else:111"
    if why=="chained": proof["history_at"]=at(-140)
    if why=="incomplete": old["offer"]["role"]=after["role"]=""
    change=(lambda d:d["feeds"][BOOK].update(state="failed")) if why=="bad_feed" else None
    assert "research_log" not in collect(base,after,extra=extra,change=change)
