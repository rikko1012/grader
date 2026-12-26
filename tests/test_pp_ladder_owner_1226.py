"""Exact standard source IDs may anchor alternate prices without a player log."""
import json

import pytest

from history_point import ladders, offer_stats
import workspace_ladders as menu
import workspace_listings as wl


NOW = 1798256000
APP = "prizepicks"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    monkeypatch.setenv("SCOUT_PP_LADDER_OWNER", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")


def sample(sport="nba"):
    at = NOW - 1
    start, seen = wl._iso(NOW + 6000), wl._iso(NOW - 90)
    club, opp = ("GSW", "POR") if sport == "nba" else ("MIA", "NYJ")
    stat, label = ("points", "Points") if sport == "nba" else ("pass_yds", "Pass Yards")
    raw = ["100", NOW + 6000, "11", "123", "One Árcher", club, opp, "G", stat, label,
           "full_game", 15.5, True, True, 0]
    alt = raw.copy()
    alt[0], alt[11], alt[13] = "202", 20.5, None
    pp = dict(league=sport, book=APP, v=1, at=at, rows=[raw], ladders=ladders.pack([("demon", alt)], [raw]))
    rid, pid, eid = wl._base_id(APP, raw[0]), sport + ":player:espn:202", sport + ":espn:101"
    event = dict(id=eid, id_kind="canonical", teams=[opp,club], start_utc=start, lock_utc=start, status="scheduled")
    player = dict(id=pid, key=wl.core._norm(pid), name="One Archer", team=club, opponent=opp)
    native = dict(sport=sport, event=event, player=player, market=dict(stat=stat,period="full_game",line_type="standard"),
                  offer=dict(offer_id=rid, platform=APP, line=15.5, over=dict(offered=True), under=dict(offered=True), seen_at=seen),
                  scout=dict(grade="A", units=2, p_side=.68), slip_ok=True)
    x = dict(rid=rid, p=APP, r="offer:prizepicks:pp:100:r4:ab12", start=start, started=False, e=eid, pid=pid, l=15.5,
             variant="standard", line_type="standard", o=[True, True], scope="full_game", st=stat)
    return pp, native, x


def collect(pp, native, x, *, proof=None, source="ok"):
    x["rec"] = wl._dump(native)
    snap = dict(index={(APP,wl._base_id(APP,"100")):x},feeds={APP:{"state":source}})
    s = pp["league"]
    result = menu.collect(s, pp, snap, wl._maps(s,snap), proof or {}, NOW, {}, {}, {}, {}, 10**6)
    linked, extra, _, _, stats = result
    assert not extra
    return {"ladders": linked, "at":NOW, "stop":NOW+20}, stats


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_no_history_or_grade_imported_from_a_confirmed_primary(sport):
    pp, native, x = sample(sport)
    view, stats = collect(pp,native,x)
    assert stats["standard_confirmed"] == 1 and not stats["ignored"]
    primary = wl._base_id(APP, "100")
    doc = json.loads(menu.attach(view, primary, (200,wl._dump({"record":native})), NOW)[1])
    assert doc["record"] == native and doc["primary_line"] == 15.5
    option, = doc["price_ladder"]
    assert option["line"] == 20.5 and option["over"] and not option["under"]
    rid = option["offer_id"]
    slot = menu.resolve(view, rid, NOW)
    rec, games, raw_id = slot["cards"][APP,rid]
    r = json.loads(rec)
    assert raw_id=="202" and r["offer"]["offer_id"]==rid and r["player"]["id"]==native["player"]["id"]
    assert r["offer"]["line"] == 20.5 and r["market"]["period"] == "full_game"
    assert r["market"]["line_type"] == "demon" and r["price_ladder_only"]
    assert r["scout"]["grade"] is None and r["scout"]["p_side"] is None and r["scout"]["units"] == 0
    assert not json.loads(games) and not r["slip_ok"] and not r["history"]["l10"]
    assert r["view_only"] and not r.get("manual_track") and not slot["fantasy_details"]
    assert menu.resolve(view,rid,NOW+21) is None


@pytest.mark.parametrize("target,field,value", [
    ("index","r","offer:prizepicks:pp:17"), ("index","rid","bogus"), ("index","started",True),
    ("index","pid","nba:player:espn:11"), ("index","p","underdog"), ("index","e","nba:espn:200"),
    ("index","variant","goblin"), ("index","line_type","alternate"), ("index","st","assists"),
    ("index","l",17), ("index","o",[True,False]), ("index","scope","q1"),
    ("offer","platform","underdog"), ("offer","line",17), ("offer","offer_id","other"),
    ("offer","over",{"offered":False}), ("offer","seen_at",wl._iso(NOW-1-wl.FRESH)),
    ("offer","seen_at",wl._iso(NOW+1)), ("event","lock_utc",wl._iso(NOW+10)),
    ("event","id_kind","provider"), ("event","teams",["GSW","DEN"]), ("event","status","live"),
    ("event","start_utc",wl._iso(NOW+5999)), ("market","line_type","demon"),
    ("market","stat","rebounds"), ("market","period","first_half"),
    ("player","name","One Archer Jr."), ("player","name","O. Archer"), ("player","team","DEN"),
    ("player","opponent","SAC"), ("player","id","nba:player:espn:111"), ("player","key","other"),
])
def test_conflict_never_opens_a_fallback(target,field,value):
    pp, native, x = sample()
    (x if target == "index" else native[target])[field] = value
    view,_ = collect(pp,native,x)
    assert not view["ladders"]


@pytest.mark.parametrize("case", ["duplicate", "ambiguous", "rollback", "held", "different_research_owner", "malformed_proof"])
def test_no_conflicting_binding(case, monkeypatch):
    pp, native, x = sample()
    arg = {}
    if case == "rollback":
        monkeypatch.setenv("SCOUT_PP_LADDER_OWNER", "0")
    elif case == "held":
        arg["source"] = "failed"
    elif case in ("duplicate", "ambiguous"):
        other = pp["rows"][0].copy()
        if case == "ambiguous":
            other[3]="105"
        pp["rows"].append(other)
    else:
        key = offer_stats.binding("nba", pp["rows"][0])
        arg["proof"] = {"series":{key: ["987", [], None] if case=="different_research_owner" else ["bad"]}}
    view,_=collect(pp,native,x,**arg)
    assert not view["ladders"]
