"""Per-offer risk survives shared chances. An opened letter alone never grants a stake."""
import json
from copy import deepcopy

import pytest

import grade_every as ge
import gen_sports
import slip_quality as sq
import workspace_sports as ws
from tests.test_grade_every_1223 import NOW, body, hist, on, row  # noqa: F401


def quote(sport="nba", reason=None, n=2, app="underdog", grade="B", p=.59):
    sc = dict(side="over", p_side=p, p_over=p, p_under=1-p, p_push=0, projection=11.9,
              model_version="tested", forecast_at="2026-12-20T12:00:00Z", read_rev="r-2",
              grade=grade, units=0 if reason else .5, hold=None, featured=True,
              validation={"kind":"research", "detail":"Current pick"})
    if reason:
        sc.update(no_stake=reason, units_model=0, stake_reason="No stake on this grade.")
    r = row(n, sport=sport, app=app, history=hist(13,7,11.8), scout=sc, parity={"sizes_pct":[1,2],"keep":"value"})
    if reason=="grade_only":
        sc = r["scout"]
        sc["ga"] = "ga-1"
        r.update(manual_track=True, research_only=True, slip_ok=False)
    r["offer"]["revision"] = "q-1"
    return r


@pytest.mark.parametrize("sport", ["nba","nfl"])
@pytest.mark.parametrize("units", ["0","1"])
@pytest.mark.parametrize("reason", ["no_edge","push_basis","grade_only"])
@pytest.mark.parametrize("held_first", [False,True])
def test_local_price_veto_survives_same_line_card_receipt_and_slips(sport,units,reason,held_first,monkeypatch):
    prior_errors = ge.STATS["errors"]  # cumulative across tests, including the malformed-input cases
    monkeypatch.setenv("SCOUT_UNITS_ALL",units)
    monkeypatch.setattr(ws,"_SNAP",{})
    apps = ("prizepicks","underdog") if held_first else ("underdog","prizepicks")
    held = quote(sport,reason,app=apps[0])
    good = quote(sport,n=1,app=apps[1],p=.63)
    snapshot = deepcopy([held,good])
    wire = body(held,good,sport=sport)
    data = json.loads(ge.board_body(sport,wire,wait=True))["records"]
    primary,other=data
    assert primary["scout"]["p_side"] == other["scout"]["p_side"] == (.59 if held_first else .63)
    assert primary["scout"]["grade"] == other["scout"]["grade"] == "B"
    assert other["scout"]["units"] == .5 and not other["scout"].get("no_stake")
    card = {"record":held,"forecast":{"units":7},"books":[{"platform":apps[0],"row_id":"o2","units":7}]}
    card = json.loads(ge.card_body(sport,apps[0],"o2",json.dumps(card).encode()))
    assert card["forecast"]["units"] == card["books"][0]["units"] == 0
    receipt = ge.receipt(sport,dict(scout_side="over",on_side=True,units=7,grade="B"),held)
    assert receipt["units"] == receipt["units_model"] == 0
    for out in (primary,card["record"],ge.member_row(sport,held),ge.member_row(sport,primary)):
        s=out["scout"]
        assert s["units"] == s["units_model"] == 0 and s["no_stake"] == reason
        assert "0U" in s["stake_reason"] and not s.get("featured") and not s.get("stake_basis")
        assert "sizes_pct" not in out["parity"] and out["parity"]["keep"] == "value"
        if reason=="grade_only":
            assert out["manual_track"] is True
        assert not gen_sports.letter_ok(out)
    h,g = ge.for_slips(sport,[held,good])
    assert h["scout"]["units"] == 0 and not h.get("slip_ok")
    assert g["scout"]["units"] == .5
    assert snapshot == [held,good] and ge.STATS["errors"] == prior_errors


@pytest.mark.parametrize("sport",["cfb","cbb","nhl","valorant","cod","mlb","wnba","soccer","tennis"])
def test_opened_native_grade_without_an_independent_allocation(sport):
    r = quote(sport,"grade_only",grade="A",p=.71)
    s=r["scout"]
    del s["no_stake"], s["units_model"]
    old=deepcopy(r)
    shown=ge.view(r)
    # College basketball retains the existing probability adjustment.
    control = ge.view(dict(r, scout={k:v for k,v in s.items() if k != "ga"}))
    assert shown["scout"]["grade"] == control["scout"]["grade"] == ("Lean" if sport == "cbb" else "A")
    assert shown["scout"]["p_side"] == control["scout"]["p_side"]
    assert shown["scout"]["units"] == 0
    assert shown["scout"]["no_stake"] == "grade_only"
    assert not gen_sports.letter_ok(shown)
    assert r==old


@pytest.mark.parametrize("reason",["missing_history","unmatched_forecast","pair_research","model_zero"])
def test_stale_stake_is_not_proof(reason):
    r=quote("nba",reason)
    r["scout"].update(units=1.0,stake_reason="Grade B carries 1U.")
    out=ge.view(r)
    assert out["scout"]["units"] == out["scout"]["units_model"] == 0
    assert "1U" not in out["scout"]["stake_reason"]


def test_real_budget_and_ordinary_independent_estimate_still_work():
    f=quote()
    a=ge.view(f)
    assert a["scout"]["units"]==.5
    r=row(sport="nba",history=hist(9,1,16))
    out=ge.view(r)
    assert out["scout"]["ap"] and out["scout"]["units"]>0 and not out["scout"].get("no_stake")


def opened_index(monkeypatch):
    r = quote("nfl","grade_only")
    r["player"]["id"] = "nfl:p1"
    from datetime import datetime, timezone
    r["offer"]["seen_at"] = datetime.fromtimestamp(NOW-15, timezone.utc).isoformat()
    x = dict(ga=ge.MARK, rev="q-1",read_rev="r-2",g="B",fid="f-1",l=10.5,e="e1",
             pid="nfl:p1",st="points",scope="full_game")
    cache = {"at":NOW, "index":{("underdog","o2"):x}, "feeds":{"underdog":{"state":"ok"}}}
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS","1")
    monkeypatch.setenv("SCOUT_EVERY_TRACK","1")
    monkeypatch.setenv("SCOUT_PRICE_GUARD","0")
    monkeypatch.setattr(ws,"_SNAP",{"nfl":cache})
    return r,cache,x


@pytest.mark.parametrize("field", ["ga","rev","read_rev","g","fid","l","e","pid","st","scope"])
def test_only_the_exact_live_source_can_back_a_board_stake(field,monkeypatch):
    row,cache,x = opened_index(monkeypatch)
    assert ge.view(row)["scout"]["stake_basis"] == "board"
    x.pop(field)
    sc = ge.view(row)["scout"]
    assert sc["units"] == sc["units_model"] == 0 and "stake_basis" not in sc


@pytest.mark.parametrize("invalid", ["changed_price","switch","stale_feed","stale_snapshot","near_lock","removed"])
def test_board_and_card_cache_end_at_eligibility_change(invalid,monkeypatch):
    from datetime import datetime,timezone
    row,cache,x = opened_index(monkeypatch)
    row["event"]["lock_utc"] = datetime.fromtimestamp(NOW+sq.LEAD_S+45,timezone.utc).isoformat()
    wire = body(row,sport="nfl")
    detail = json.dumps({"record":row}).encode()
    def board():
        return json.loads(ge.board_body("nfl",wire,wait=False))["records"][0]["scout"]
    def card():
        return json.loads(ge.card_body("nfl","underdog","o2",detail))["record"]["scout"]
    assert board()["stake_basis"] == card()["stake_basis"] == "board"
    stamp = ge.mark("nfl")
    if invalid=="changed_price":
        cache["index"] = {("underdog","o2"):dict(x,rev="withdrawn")}
    if invalid=="switch":
        monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS","0")
    if invalid=="stale_feed":
        cache["feeds"]["underdog"]["state"] = "stale"
    if invalid=="stale_snapshot":
        cache["at"] = NOW-121
    if invalid=="near_lock":
        monkeypatch.setattr(ge.time,"time",lambda:NOW+46)
    if invalid=="removed":
        cache["index"] = {}
    assert ge.mark("nfl") != stamp
    for sc in (card(), board(),card()):
        assert sc["units"] == 0 and not sc.get("stake_basis") and sc["no_stake"] == "grade_only"

@pytest.mark.parametrize("field", ["start_utc", "lock_utc", "private_start", "quote", "inventory", "history", "seen"])
def test_earliest_real_deadline_ends_both_views(field, monkeypatch):
    from datetime import datetime, timezone
    r, cache, x = opened_index(monkeypatch)
    iso = lambda when: datetime.fromtimestamp(when, timezone.utc).isoformat()
    due = NOW + 34
    if field == "private_start":
        x["start"] = iso(due + sq.LEAD_S)
    elif field in ("start_utc", "lock_utc"):
        r["event"][field] = iso(due + sq.LEAD_S)
    elif field == "quote":
        r["offer"]["expires_at"] = iso(due)
    elif field == "seen":
        r["offer"]["seen_at"] = iso(due - ws.STALE_S)
    else:
        r[field+"_until"] = due
    b = body(r, sport="nfl")
    c = json.dumps({"record":r}).encode()
    def read():
        return (json.loads(ge.board_body("nfl",b,wait=False))["records"][0]["scout"],
                json.loads(ge.card_body("nfl","underdog","o2",c))["record"]["scout"])
    assert all(s["stake_until"] == due for s in read())
    monkeypatch.setattr(ge.time, "time", lambda: due)
    assert not ge.mark("nfl")
    assert all(s["units"] == 0 and not s.get("stake_basis") for s in read())


@pytest.mark.parametrize("section,flag,value",[
    ("event","status","cancelled"), ("event","status","started"), ("event","locked",True),
    ("event","start_utc","bad"), ("event","lock_utc","bad"), ("offer","expires_at","bad"),
    ("offer","seen_at",None), ("offer","seen_at",NOW+5), ("offer","closed",True),
    ("offer","suspended",True), ("offer","promotional",True), ("market","promo",True),
    ("private","started",True), ("private","pe",False), ("private","pb",True),
    ("private","no_stake","model_zero"), ("scout","pe",False), ("scout","pb",True),
    ("scout","no_stake","no_edge"), ("scout","no_stake","model_zero"),
    ("scout","no_stake","push_basis"), ("scout","elig",True), ("scout","source_hold",True),
])
def test_no_stale_or_denied_board_authority(section,flag,value,monkeypatch):
    r, cache, x = opened_index(monkeypatch)
    (x if section=="private" else r[section])[flag] = value
    sc = ge.view(r)["scout"]
    assert not sc.get("units") and not sc.get("stake_basis") and not sc.get("stake_until")


@pytest.mark.parametrize("change", ["payouts", "omit", "gen", "at"])
def test_private_publication_identity_ends_cached_grant_without_rev_change(change,monkeypatch):
    import workspace_listings as listing
    r, cache, x = opened_index(monkeypatch)
    cache["gen"] = 45
    monkeypatch.setattr(listing, "LIVE", {})
    b = body(r, sport="nfl")
    def read():
        return json.loads(ge.board_body("nfl",b,wait=False))["records"][0]["scout"]
    assert read()["stake_basis"] == "board"
    old = ge.mark("nfl")
    if change in ("payouts", "omit"):
        listing.LIVE["nfl"] = {"at":NOW, "gen":45, change:{("underdog","o2"):True}}
    else:
        cache[change] -= 1
        x["pe"] = False  # same index object reused by next publication
    assert ge.mark("nfl") != old
    assert read()["units"] == 0 and "stake_basis" not in read()

@pytest.mark.parametrize("cause",["missing","stale"])
def test_denied_then_recovered_same_body_expires_everywhere(monkeypatch,cause):
    from datetime import datetime, timezone
    import workspace_api as api
    r, cache, x=opened_index(monkeypatch)
    r["offer"]["seen_at"]=datetime.fromtimestamp(NOW-ws.STALE_S+8,timezone.utc).isoformat()
    x["rec"]=json.dumps(r).encode()
    b=body(r,sport="nfl")
    cache["body"]=b
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            return cls.fromtimestamp(ge.time.time(),tz)
    monkeypatch.setattr(api,"datetime",Clock)
    monkeypatch.setattr(sq,"datetime",Clock)
    c=json.dumps({"record":r}).encode()
    def read():
        return (json.loads(ge.board_body("nfl",b,wait=False))["records"][0]["scout"],
                json.loads(ge.card_body("nfl","underdog","o2",c))["record"]["scout"])
    index=cache["index"]
    if cause=="missing":
        cache["index"]={}
    else:
        cache["feeds"]["underdog"]["state"]="stale"
    assert all(s["units"]==0 for s in read())
    first=ge.mark("nfl")
    assert first and ge.mark("nfl")==first
    cache["index"]=index
    cache["feeds"]["underdog"]["state"]="ok"
    assert ge.mark("nfl") is None
    assert all(s.get("stake_until")==NOW+8 for s in read())
    assert ge.mark("nfl") and ge.mark("nfl")!=first
    rec,why=gen_sports.board_row("nfl",x,r,cache)
    assert rec and not why
    monkeypatch.setattr(api,"_SLIP_POOL",{})
    monkeypatch.setattr(api,"_SLIP_RESERVE",{})
    legs,_=api._slip_pool_of(cache,"nfl",None,{})
    assert len(legs)==1
    monkeypatch.setattr(ge.time,"time",lambda:NOW+8)
    assert ge.mark("nfl") is None
    assert sq.exclusion(rec,datetime.fromtimestamp(NOW+8,timezone.utc),None,True)=="no_stake"
    assert not api._slip_pool_of(cache,"nfl",None,{})[0]
    assert all(s["units"]==0 for s in read())
