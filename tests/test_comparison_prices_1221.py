"""No network. Comparison publication never changes membership or grades."""
from copy import deepcopy
from email.utils import formatdate
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

import novig_quotes as n
import supplemental_quotes as sq
from quote_identity import SPORTS
from tests.test_novig_coverage import case, NOW, START

T = n.nv.timestamp(NOW).timestamp()
K = n.nv.timestamp(START).timestamp()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(n, "STARTED", True)
    monkeypatch.setattr(n, "SLOTS", {s: {} for s in n.LEAGUES})
    monkeypatch.setattr(n, "GATE", {"after": 0, "running": False})
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_other", lambda *a: [])


def seed(sport="nba"):
    f = case("nfl" if sport == "nfl" else "nba")
    row, m, e = f["board"]["records"][0], f["markets"]["items"][0], f["events"]["items"][0]
    m["outcomes"][0]["bid"]["price"] = "0.415"
    m["outcomes"][1]["bid"]["price"] = "0.570"
    row["scout"] = {"units": 1, "grade": "A", "p_side": .72}
    if sport not in ("nba", "nfl"):
        row["sport"] = sport
        authority = {"nhl":"nhl", "mlb":"mlb", "valorant":"vlr","cod":"breakingpoint"}.get(sport,"espn")
        prefix = sport+":"+authority+":"
        row["event"].update(id=prefix+"1", competition=sport.upper())
        pid = "soccer:player:espn:11" if sport=="soccer" else prefix+"11"
        row["player"].update(id=pid, key=pid)
        if sport == "nhl":
            row["event"].update(teams=["WSH", "TOR"], label="WSH @ TOR")
            row["player"].update(team="WSH", opponent="TOR")
            e.update(league="NHL", sport="ICE_HOCKEY", description="Washington Capitals @ Toronto Maple Leafs")
        if sport == "soccer":
            row["event"].update(teams=["Chelsea", "Villa"], competition="eng.1", label="Chelsea · Villa")
            row["player"].update(team="Chelsea", opponent="Villa")
            row["market"].update(stat="shots_on_target", stat_label="Shots On Target", period_label="Full match")
            e.update(league="EPL", sport="SOCCER", description="Aston Villa FC @ Chelsea FC")
            m.update(marketType="SHOTS_ON_TARGET", description="Synthetic Fixture 5.5 SHOTS_ON_TARGET")
    row["key"] = "|".join([row["event"]["id"], row["player"]["key"], row["market"]["stat"], "full_game", "5.5"])
    return e, m, row


def board(row):
    body = json.dumps({"records": [row]}, separators=(",", ":")).encode()
    return body, {"body": body, "at": T, "index": {"a": {"rec": row}}}


def quote(sport="wnba", **override):
    return dict({"sport": sport, "book": "fanduel", "source_id": "mock:1", "kind": "decimal",
                 "teams": ["BOS", "NYK"], "start": K, "player": "Synthetic Fixture", "stat": "points",
                 "period": "full_game", "line": 6.5, "seen": T-10, "expires": T+100,
                 "over": 1.91, "under": 1.93}, **override)


@pytest.mark.parametrize("sport", ["nba", "nfl", "soccer", "nhl"])
def test_catalog_join_does_not_change_forecasts(monkeypatch, sport):
    e, m, r = seed(sport)
    raw, snap = board(r)
    n.SLOTS[sport]["data"] = n.parse(sport, [e], [m], T-1, T)
    read = lambda: sq.attach(sport, snap, raw, lambda: T)
    with ThreadPoolExecutor(max_workers=8) as pool:
        seen = list(pool.map(lambda _: read(), range(50)))
    assert all(b is seen[0] for b in seen)
    result = json.loads(seen[0])
    assert result["records"] == [r] and snap["body"] == raw
    assert len(result["novig_rows"]) == 1
    x = result["novig_rows"][0]
    assert not x["slip_ok"] and x["comparison_only"] and x["exchange_only"]
    assert x["offer"]["platform"] == "novig"
    assert x["offer"]["over"]["ask"] == .585 and x["offer"]["under"]["ask"] == .43
    assert x["offer"]["over"]["price"] is None
    assert x["scout"]["grade"] is x["scout"]["p_side"] is x["scout"]["units"] is None
    assert x["offer"]["source_period"] == ("regulation" if sport == "soccer" else "full_game")
    assert sq.attach(sport, snap, raw, lambda: T-1+n.TTL) is raw
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "0")
    assert read() is raw
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    n.SLOTS[sport].pop("data")
    assert read() is raw


@pytest.mark.parametrize("invalid", ["one_side","closed","protected","stale","off_grid","duplicate",
                                     "low_depth","duplicate_offer","crossed","half","no_quote","starts"])
def test_catalog_rejects_wrong_terms(invalid):
    e, m, r = seed("nhl")
    events, markets = [e], [m]
    o = m["outcomes"][0]
    if invalid == "one_side":
        m["outcomes"].pop()
    if invalid == "closed":
        m["status"] = "CLOSED"
    if invalid == "protected":
        m["protected"] = True
    if invalid == "stale":
        e["status"] = "LIVE"
    if invalid == "off_grid":
        o["bid"]["price"] = "0.4187"
    if invalid == "duplicate":
        events.append(deepcopy(e))
    if invalid == "low_depth":
        o["bid"]["qty"] = 99
    if invalid == "duplicate_offer":
        markets.append(deepcopy(m))
    if invalid == "crossed":
        o["bid"]["price"] = "0.500"
    if invalid == "half":
        m["marketType"] += "_1H"
    if invalid == "no_quote":
        for x in m["outcomes"]:                      # one resting bid is a real ask in hockey (novig_quotes.ONE_SIDED)
            x["last"] = x.pop("bid")
    if invalid == "starts":
        m["startsTs"] -= 1000
    assert not n.parse("nhl", events, markets, T, T)["quotes"]


@pytest.mark.parametrize("bad", [{"teams":["NYK","MIA"]},{"teams":["BOS","BOS"]},{"team":"LAL"},
                                  {"start":K+301},{"start":True},{"seen":T-1820},{"seen":T+1},{"expires":T},
                                  {"over":None,"under":None},{"over":float("nan")},{"under":1},{"over":True},
                                  {"period":"first_half"},{"stat":"assists"},{"competition":"nba"},
                                  {"book":"fantasy"},{"player":"S. Fixture"},{"player":"Synthetic Fixture Jr."},
                                  {"line":False},{"promo":True},{"suspended":True},{"source_id":" "}])
def test_identity_and_price_fail_closed(bad):
    *_, r = seed("wnba")
    assert not sq.build("wnba", [(r, {})], [quote(**bad)], T)[0]


def test_same_name_same_teams_same_stat_has_to_be_unambiguous():
    *_, r = seed("wnba")
    for field, changes in (("event", {"id":"wnba:espn:2"}),
                           ("player", {"id":"wnba:espn:3","key":"wnba:espn:3"}),
                           ("player", {"team":"NYK","opponent":"BOS"})):
        b = deepcopy(r)
        b[field].update(changes)
        assert not sq.build("wnba", [(r, {}), (b, {})], [quote()], T)[0]
    assert not sq.build("wnba", [(r,{})], [quote(),quote()], T)[0]
    assert not sq.build("wnba", [(r,{})], [quote(),quote(source_id="b",over=2.2)], T)[0]


@pytest.mark.parametrize("sport", SPORTS)
def test_all_board_adapters_accept_matching_price_only_rows(sport):
    *_, r = seed(sport)
    p, m = r["player"], r["market"]
    raw = {}
    if sport == "lol":
        from workspace_lol import _hash
        raw = {"sid": 111, "raw_pid":222}
        r["event"].update(id="lol-"+_hash(111))
        p.update(id="p"+_hash(222), key="p"+_hash(222))
    if sport in ("cs2", "lol", "valorant", "dota", "cod"):
        m.update(stat="kills", period="maps12", stat_label="Kills", period_label="Maps 1–2")
        p.update(name="TestPlayer")
    if sport == "tennis":
        p.update(id="atp:player:espn:11",key="atp:player:espn:11",team=p["name"],opponent="Other Player")
        r["event"].update(id="atp:espn:atp:1:2",competition="atp",teams=[p["name"],p["opponent"]])
        m.update(stat="aces",stat_label="Aces")
    q = quote(sport, player=p["name"], teams=r["event"]["teams"], stat=m["stat"], period=m["period"])
    rows, _ = sq.build(sport, [(r, raw)], [q], T)
    if sport == "lol":
        assert not sq.build(sport, [(r, dict(raw,raw_pid=None))], [q], T)[0]
        assert not sq.build(sport, [(r, dict(raw,sid=333))], [q], T)[0]
    assert len(rows) == 1 and rows[0]["market"]["period"] == m["period"]
    assert rows[0]["offer"]["over"]["price"] == 1.91 and not rows[0]["slip_ok"]
    assert not sq.build(sport, [(r, raw)], [dict(q, period="map3")], T)[0]



def test_discover_sports_paginate_and_price_the_opposite_bid_once():
    e, m, _ = seed()
    seen = []

    def receive(path, params, deadline):
        seen.append((path, params))
        if path == "events":
            return {"items": [{}, e], "next": None}, T-1
        if "after" not in params:
            return {"items": [], "next": "page=ID&opaque"}, T-4
        return {"items": [m, None]}, T-2

    n.tick(fetch=receive, clock=lambda:T)
    assert [k for k, v in seen] == ["events", "markets", "markets"]
    assert seen[-1][1]["after"] == "page=ID&opaque"
    assert seen[-1][1]["eventStatus"] == "OPEN_PREGAME"
    assert seen[-1][1]["league"] == "NBA"
    assert "POINTS" in seen[-1][1]["marketType"].split(",")
    assert n.snapshot("nba", T)["at"] == T-4
    q, = n.offers("nba", T)
    assert (q["over"], q["under"]) == (.585,.43)
    assert not n.snapshot("nba", T-5) and not n.snapshot("nba", T+n.TTL-4)
    n.tick(fetch=receive, clock=lambda:T+50)
    assert len(seen) == 3  # catalog poll, not per-member polling


@pytest.mark.parametrize("status,after,minimum",[(403,0,21600),(401,0,21600),(429,0,240),(429,25000,25000),(503,999,999)])
def test_catalog_respects_provider_wide_refusals(status,after,minimum):
    e, m, _ = seed()
    n.SLOTS["nba"]["data"] = n.parse("nba",[e],[m],T-1,T)
    n.SLOTS["nba"]["next"] = T+30
    calls = []

    def refused(path, params, deadline):
        calls.append(path)
        raise n.Failure("http_"+str(status),after)

    n.tick(refused, lambda:T)
    n.tick(refused, lambda:T+minimum-1)
    assert calls == ["events"] and not n.GATE["running"]
    assert n.GATE["after"] >= T+max(after,minimum)
    if status in (401,403):
        assert not n.snapshot("nba",T)


def test_incomplete_response_never_publishes_first_page():
    e, m, _ = seed()
    count = 0

    def partial(path, params, deadline):
        nonlocal count
        if path == "events":
            return {"items":[e]},T
        count += 1
        return {"items":[m] if count == 1 else [],"next":str(count)},T

    n.tick(partial, lambda:T)
    assert count == n.MAX_PAGES and not n.snapshot("nba",T)
    assert n.SLOTS["nba"]["reason"] == "incomplete"


@pytest.mark.parametrize("header", [{"Age":"999"}, {"Age":"x"}, {"Age":-1}, {"Date":""},
                                    {"Date":formatdate(T+30,usegmt=True)}, {"Date":formatdate(T-1-n.TTL,usegmt=True)}])
def test_reject_old_or_unsupported_provider_clock(header):
    h = dict({"Date":formatdate(T-2,usegmt=True)}, **header)
    with pytest.raises(n.Failure):
        n._date(h,T)
    assert n._date({"Date":formatdate(T-3,usegmt=True),"Age":9},T) == T-9


def test_provider_switch_stops_reader_and_market_never_escapes_into_grades(monkeypatch):
    e, m, r = seed()
    raw, snap = board(r)
    n.SLOTS["nba"]["data"] = n.parse("nba",[e],[m],T-1,T)
    for disabled in ("SCOUT_RESEARCH_1220","SCOUT_BOOK_NOVIG","SCOUT_PRICE_COMPARISON"):
        with monkeypatch.context() as ctx:
            ctx.setenv(disabled,"0")
            n.tick(lambda *a:pytest.fail("unexpected provider call"), lambda:T)
            assert sq.attach("nba",snap,raw,lambda:T) is raw
    with ThreadPoolExecutor(max_workers=16) as pool:
        result = list(pool.map(lambda i:sq.attach("nba",snap,raw,lambda:T), range(700)))
    assert all(doc is result[0] for doc in result) and result[0] is not raw
    assert json.loads(result[0])["records"] == [r]


@pytest.mark.parametrize("sport,stat,left,right", [
    ("cbb", "pra", "Pts + Rebs + Asts", "Pts+Rebs+Asts"),
    ("nba", "pr", "Points + Rebounds", "Pts+Rebs"),
    ("cfb", "pass_cmp", "Completions", "Pass Completions"),
    ("soccer", "shots", "Shots", "Shots Attempted"),
    ("nhl", "shots_on_goal", "Shots on goal", "Shots On Goal"),
])
def test_spelling_changes_do_not_split_a_verified_market(sport,stat,left,right):
    *_, a = seed(sport)
    a["market"].update(stat=stat,stat_label=left)
    b = deepcopy(a)
    b["market"]["stat_label"] = right
    q = quote(sport,player=a["player"]["name"],teams=a["event"]["teams"],stat=stat,period=a["market"]["period"])
    def matches():
        return sq.build(sport, [(a, {}),(b, {})],[q],T)[0]
    assert len(matches()) == 1 and matches()[0]["market"]["stat_label"] in (left,right)
    b["market"]["stat_label"] = "Field goals attempted"
    assert not matches()
    b["market"].update(stat_label=right,period_label="First quarter")
    assert not matches()



@pytest.mark.parametrize("sport", ["nhl", "cbb", "cfb", "wnba", "mlb", "valorant", "cod", "soccer"])
@pytest.mark.parametrize("provider", ["underdog", "prizepicks"])
def test_event_only_binding_cannot_assign_a_quote_to_a_player(sport, provider):
    *_, r = seed(sport)
    m=r["market"]
    q=quote(sport, player=r["player"]["name"], teams=r["event"]["teams"], stat=m["stat"], period=m["period"])
    assert sq.build(sport, [(r,{})], [q], T)[0]
    bad = deepcopy(r)
    pid=sport+":"+provider+":104"
    bad["player"].update(id=pid,key=pid)
    assert not sq.build(sport, [(bad,{})], [q], T)[0]
    linked=sq.build(sport, [(r,{}),(bad,{})], [q], T)[0]
    assert len(linked)==1 and linked[0]["player"]["id"]==r["player"]["id"]


def test_valorant_short_names_need_both_rosters_in_the_same_match():
    *_, r=seed("valorant")
    games=[]
    for i in range(4):
        for teams in (["Arc Gaming", "Neon Academy"],["ARC","NA"]):
            one=deepcopy(r)
            one["market"].update(stat="kills",stat_label="Kills",period="maps12")
            one["event"].update(teams=teams)
            pid="valorant:vlr:"+str(10+i)
            one["player"].update(id=pid,key=pid,team=teams[i//2],opponent=teams[1-i//2],name="Player"+str(i))
            games.append((one,{}))
    q=quote("valorant",stat="kills",period="maps12",player="Player0",teams=["ARC","NA"])
    assert sq.build("valorant",games,[q],T)[0]
    assert not sq.build("valorant",games[:-1],[q],T)[0]
    games[-1][0]["player"].update(team="ARC",opponent="NA")
    assert not sq.build("valorant",games,[q],T)[0]


def test_signed_hockey_margin_is_not_a_signed_count():
    *_, r=seed("nhl")
    r["market"].update(stat="plus_minus",stat_label="Plus/minus")
    q=quote("nhl",stat="plus_minus",book="hotstreak",kind="multiplier",teams=["WSH","TOR"],line=-.5)
    assert sq.build("nhl",[(r,{})],[q],T)[0][0]["offer"]["line"] == -.5
    assert not sq._valid(dict(q,stat="saves"),"nhl",T)
    assert not sq._valid(dict(q,sport="nba"),"nba",T)
