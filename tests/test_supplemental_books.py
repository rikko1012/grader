"""No sportsbook requests. Exercise the real worker, snapshot, and member hooks with offline fixtures."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

import supplemental_books as quotes
import workspace_newsports
from sports import api_newsports, config, net
from sports.books import store, worker
from sports.books import supplemental_leagues as job
from sports.books import supplemental_sources as parsers
from sports.expansion_odds import kambi_event


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for flag in ("SPORTS_INGEST", "SCOUT_RESEARCH_1220", "SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_BETRIVERS",
                 "SCOUT_BOOK_BOVADA", "SCOUT_SUPPLEMENTAL_EXCHANGES", "SCOUT_SUPPLEMENTAL_BOOKS"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SPORTS_SUPPLEMENTAL_BOOKS", raising=False)
    for sport in quotes.PRO:
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), "1")
    monkeypatch.setattr(quotes, "_QUOTES", {})
    monkeypatch.setattr(quotes, "_PANEL", {})
    monkeypatch.setattr(job, "_PANELS", {})
    monkeypatch.setattr(net, "get_json", lambda *a, **k: pytest.fail("unexpected transport"))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    open_book = store.connect
    monkeypatch.setattr(store, "connect", lambda: open_book(tmp_path / "books.db", dsn=""))
    t = int(time.time())
    folder = tmp_path / "new_sports" / "nhl"
    folder.mkdir(parents=True)
    (folder / "member-status.json").write_text(json.dumps(dict(
        schema="ns-member-status-1", sport="nhl", status="written", rows=10, built_at=iso(t - 10))))
    return t


def event(t, sport="nhl"):
    name = {"nhl": "ICE_HOCKEY", "soccer": "FOOTBALL", "tennis": "TENNIS"}[sport]
    return dict(id=10, name="Home vs Away", start=iso(t + 7200), homeName="North Stars", awayName="South Lights",
                groupId=11, group=sport.upper(), sport=name, state="NOT_STARTED",
                path=[{"termKey": name.lower()}, {"termKey": sport, "id": 11}])


def market(t, sport="nhl"):
    label = {"nhl": "Shots on Goal by the Player - Including Overtime", "soccer": "Shots on Target by the Player",
             "tennis": "Aces by the Player"}[sport]
    return dict(id=21, eventId=10, tags=["OFFERED_PREMATCH"], closed=iso(t + 200),
                criterion=dict(label=label, lifetime="FULL_TIME_OVERTIME" if sport == "nhl" else "FULL_TIME"),
                betOfferType={"name": "Player Occurrence Line"},
                outcomes=[dict(id=i, betOfferId=21, participant="Example Player", participantId=4,
                               label=s, type="OT_" + s.upper(), line=2500, odds=1909, oddsAmerican=-110,
                               changedDate=iso(t - 17), status="OPEN") for i, s in enumerate(["Over", "Under"], 1)])


def fd(t):
    e = dict(openDate=iso(t + 7200), competitionId=5, eventId=10, name="South Lights @ North Stars", inPlay=False)
    m = dict(eventId=10, competitionId=5, marketName="Example Player - Points", marketId=100,
             inPlay=False, marketType="PLAYER_D_TOTAL_POINTS", bettingType="MOVING_HANDICAP", marketStatus="OPEN",
             runners=[dict(selectionId=i, runnerName="Example Player " + s, runnerStatus="ACTIVE", handicap=2.5,
                           isPlayerSelection=True, winRunnerOdds=dict(americanDisplayOdds={"americanOdds": -110},
                           trueOdds={"decimalOdds": {"decimalOdds": 1.909}})) for i, s in enumerate(["Over", "Under"], 1)])
    return {"attachments": {"competitions": {"5": {"name": "NHL", "competitionId": 5}},
                            "events": {"10": e}, "markets": {"100": m}}}


def provider(t, book):
    return ({"events": [event(t)], "betOffers": [market(t)]} if book == "betrivers" else fd(t))


@pytest.mark.parametrize("book", ["fanduel", "betrivers"])
def test_previous_real_provider_envelopes_with_only_league_changed(book):
    # The package contains basketball player prices. They must not leak from another league.
    name = "fanduel_nba_points.json" if book == "fanduel" else "betrivers_nba_event.json"
    original = json.loads(next((Path(__file__).parents[1] / "sports/tests/fixtures").rglob(name)).read_bytes())
    doc = copy.deepcopy(original)
    if book == "fanduel":
        e = next(iter(doc["attachments"]["events"].values()))
        seen = quotes.epoch(e["openDate"]) - 30
        doc["attachments"]["competitions"] = {"1": dict(competitionId=e["competitionId"], name="NBA")}
        assert not parsers.events(book, "wnba", doc, seen)
        doc["attachments"]["competitions"]["1"]["name"] = "WNBA"
        ev = parsers.events(book, "wnba", doc, seen)[0]
    else:
        e = doc["events"][0]
        seen = quotes.epoch(e["start"]) - 30
        assert not parsers.events(book, "wnba", doc, seen, detail=True)
        e["group"], e["path"][-1]["termKey"] = "WNBA", "wnba"
        ev = parsers.events(book, "wnba", doc, seen, detail=True)[0]
    rows = parsers.detail(book, "wnba", ev, doc, seen)
    assert rows and any(r["over"] and r["under"] for r in rows)
    assert all(r["book"] == book and r["sport"] == "wnba" and r["period"] == "full_game"
               and r["kind"] == "decimal" and r["expires"] <= ev.start for r in rows)


@pytest.mark.parametrize("book", ["betrivers", "fanduel"])
@pytest.mark.parametrize("kind", ["crossed_event", "wrong_time", "non_player", "duplicate", "paused", "wrong_scope"])
def test_broken_details_do_not_become_player_prices(isolated, book, kind):
    t = isolated
    d = provider(t, book)
    ev = parsers.events(book, "nhl", d, t, detail=True)[0]
    if book == "betrivers":
        e, m = d["events"][0], d["betOffers"][0]
        if kind == "wrong_time":
            e["start"] = iso(t + 3600)
        elif kind == "non_player":
            m["outcomes"][0]["participant"] = None
        elif kind == "duplicate":
            m["outcomes"][1]["id"] = 1
        elif kind == "paused":
            m["closed"] = iso(t - 1)
        elif kind == "wrong_scope":
            m["criterion"]["lifetime"] = "FULL_TIME"
    else:
        e, m = d["attachments"]["events"]["10"], d["attachments"]["markets"]["100"]
        if kind == "wrong_time":
            e["openDate"] = iso(t + 3600)
        elif kind == "non_player":
            m["runners"][1]["isPlayerSelection"] = False
        elif kind == "duplicate":
            m["runners"][1]["runnerName"] = m["runners"][0]["runnerName"]
        elif kind == "paused":
            m["marketStatus"] = "SUSPENDED"
        elif kind == "wrong_scope":
            m["marketType"] = "PLAYER_1ST_PERIOD_POINTS"
    if kind == "wrong_time":
        with pytest.raises(ValueError):
            parsers.detail(book, "nhl", ev, d, t)
    else:
        if kind == "crossed_event":
            m["eventId"] = 11
        assert parsers.detail(book, "nhl", ev, d, t) == []


def test_bovada_on_with_its_off_switch_and_exact_mlb_player_price(isolated, monkeypatch):
    t = isolated
    assert job._enabled("bovada", "mlb")                       # all-props-1222: every working book is on by default
    monkeypatch.setenv("SPORTS_SUPPLEMENTAL_BOOKS", "0")
    assert not job._enabled("bovada", "mlb")
    m = {"id": "9", "description": "Total Pitcher Strikeouts - Example Player (NS)", "key": "2W-OU",
         "status": "O", "period": {"description": "Game"}, "outcomes": [
             {"id": "77", "competitorId": "88", "type": "U", "status": "O",
              "price": {"decimal": "1.95", "handicap": "5.5"}}]}
    e = {"id": "42", "type": "GAMEEVENT", "link": "/baseball/mlb/example-game", "live": False, "status": "U",
         "startTime": (t + 4000) * 1000, "competitors": [{"home": True, "name": "North Stars", "id": "5"},
          {"home": False, "name": "South Lights", "id": "6"}], "displayGroups": [{"markets": [m]}]}
    d = [{"events": [e]}]
    ev = parsers.events("bovada", "mlb", d, t)[0]
    result, = parsers.detail("bovada", "mlb", ev, d, t)
    assert result["stat"] == "pitcher_strikeouts" and result["under"] == 1.95 and result["over"] is None
    m["outcomes"][0]["competitorId"] = "5"
    assert not parsers.detail("bovada", "mlb", ev, d, t)
    assert not parsers.events("bovada", "nhl", d, t)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_passive_kambi_expansion_never_transfers_team_totals_or_other_players(sport, isolated):
    t = isolated
    e, m = event(t, sport), market(t, sport)
    if sport == "tennis":
        e["homeName"] = "Example Player"
    rows = kambi_event(e, [m], sport, iso(t))
    doc = {"sport": sport, "built_at": iso(t + 1), "sources": {"betrivers": {"ok": True}}, "game_odds": rows}
    quotes.observe(sport, doc)
    stored, = quotes.offers(sport, t + 2)
    assert stored["line"] == 2.5 and stored["over"] == stored["under"] == 1.909
    assert stored["stat"] == ("shots_on_target" if sport == "soccer" else "aces")
    assert stored["period"] == ("regulation" if sport == "soccer" else "full_game")
    assert not quotes.offers(sport, t + 301)
    stored["teams"].clear()
    assert len(quotes.offers(sport, t + 3)[0]["teams"]) == 2
    doc["game_odds"][0]["label"] = "Total Games" if sport == "tennis" else "Total Goals by North Stars"
    quotes.observe(sport, doc)
    assert not quotes.offers(sport, t + 3)
    for m in rows[0]["outcomes"]:
        m["participant"] = None
    quotes.observe(sport, doc)
    assert not quotes.offers(sport, t + 3)


def primary(*books):
    return {"nba": {"books": {"providers": {b: {"fetched": 1, "offers": 20} for b in books}}}}


def test_requires_actual_same_job_success_and_surplus_budget(monkeypatch, isolated):
    assert job.successful_primary({}) == set()
    p = primary("fanduel")
    assert job.successful_primary(p) == {"fanduel"}
    p["nfl"] = {"books": {"providers": {"fanduel": {"error": "held"}}}}
    assert job.successful_primary(p) == set()
    assert job.tick(worker.TimeBudget(seconds=30), p)["state"] == "skipped"
    assert job.tick(worker.TimeBudget(seconds=1), primary("fanduel"))["state"] == "skipped"
    budget = worker.TimeBudget(seconds=60)
    budget.skip("fanduel", "nba", "skipped")
    assert job.tick(budget, primary("fanduel"))["state"] == "skipped"
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL", "0")
    assert job.tick(worker.TimeBudget(seconds=60), primary("betrivers"))["state"] == "skipped"


def test_refusal_persists_and_never_changes_primary(monkeypatch, isolated):
    calls = []
    def refuse(url, **kwargs):
        calls.append(True)
        raise net.HttpError(403, url)
    monkeypatch.setattr(net, "get_json", refuse)
    status = job.tick(worker.TimeBudget(seconds=30), primary("fanduel"))
    assert status["fanduel"]["state"] == "blocked"
    db = store.connect()
    try:
        assert not store.provider_state(db, "fanduel")["blocked"]
        assert store.provider_state(db, "supplemental:fanduel")["blocked"]
        assert worker.ops_state(db)["supplemental"]["fanduel:nhl"]["http"] == 403
        store.set_setting(db, "supplemental:fanduel:nhl", "")
    finally:
        db.close()
    assert job.tick(worker.TimeBudget(seconds=30), primary("fanduel"))["fanduel"]["state"] == "cooling_down"
    assert len(calls) == 1


def test_full_worker_and_bounded_shared_transport(isolated, monkeypatch):
    t, calls = isolated, []
    def get(url, **kwargs):
        assert kwargs["tries"] == 1 and kwargs["timeout"] <= 5
        calls.append(True)
        if url.endswith("listView/ice_hockey/nhl.json"):
            return {"events": [{"event": event(t)}]}
        if url.endswith("betoffer/event/10.json"):
            return provider(t, "betrivers")
        if url.endswith("/hockey/nhl"):
            return []
        assert url.endswith(("/content-managed-page", "/event-page"))
        doc = fd(t)
        if url.endswith("/content-managed-page"):
            doc["attachments"].pop("markets")
        return doc
    monkeypatch.setattr(net, "get_json", get)
    status = job.tick(worker.TimeBudget(seconds=60), primary("fanduel", "betrivers", "bovada"))
    # a list and one match page at FanDuel and BetRivers; Bovada lists no game
    assert len(calls) == 5 and set(status) == {"betrivers", "fanduel", "bovada"}
    assert {b: s["quotes"] for b, s in status.items()} == {"betrivers": 1, "fanduel": 1, "bovada": 0}
    assert job.tick(worker.TimeBudget(seconds=60), primary("fanduel", "betrivers")) == {}
    assert len(calls) == 5
    db = store.connect()
    try:
        report = worker.ops_state(db)["supplemental"]
        assert {k: r["quotes"] for k, r in report.items()} == {"betrivers:nhl": 1, "fanduel:nhl": 1, "bovada:nhl": 0}
        assert "Example Player" not in json.dumps(report)
    finally:
        db.close()
    live = json.dumps({"schema": workspace_newsports.SCHEMA, "sport": "nhl", "built_at": iso(t),
                       "rows": [], "feeds": {}}).encode()
    monkeypatch.setattr(api_newsports.member, "board", lambda *a: (200, live))
    assert api_newsports.board(SimpleNamespace(query={"sport": "nhl"})) == (200, live)
    def exchange(sport, now):
        for book in quotes.EXCHANGES:
            ask = dict(sport=sport, book=book, kind="ask", line=2.5, over=.52, under=None, teams=["NS", "SL"],
                       player="Example Player", start=t + 7200, seen=t - 2, expires=t + 880, source_id=book + "-price",
                       period="full_game", stat="shots_on_goal")
            yield dict(ask, other="must not leak", source_id=book+"-unknown")
            yield ask
    monkeypatch.setitem(sys.modules, "sports.supplemental_exchanges", SimpleNamespace(offers=exchange))
    def bridge(srv, path, query):
        assert path == "/api/sports/newsports/board" and query["supplemental"] == "1"
        status, data = api_newsports.board(SimpleNamespace(query=query))
        assert status == 200 and len(data) <= len(live) + 2 * job.CAP + 1024
        assert b"must not leak" not in data
        return json.loads(data), None
    monkeypatch.setattr(workspace_newsports.remote, "call", bridge)
    monkeypatch.setattr(workspace_newsports, "_SNAP", {})
    workspace_newsports._build(None, "nhl")
    rows = quotes.offers("nhl", time.time())
    assert {r["book"] for r in rows} == {"betrivers", "fanduel", "kalshi", "polymarket"}
    assert len(calls) == 5 and not quotes.offers("mlb", time.time())
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "0")
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_EXCHANGES", "0")
    rows = quotes.offers("nhl", time.time())
    assert len(rows) == 1 and rows[0]["book"] == "betrivers"
    assert not quotes.offers("nhl", t + 201)
    quotes.observe("nhl", {"sport": "nhl"})
    assert not quotes.offers("nhl", time.time())


def test_job_reuses_populated_listings_and_runs_last(monkeypatch, isolated):
    from sports import worker as host
    calls = []
    def normal(con, league, **kw):
        first = kw["tiers"] == (worker.PAIR_TIER,)
        calls.append(("primary" if first else "other", league))
        return {"due": True, "books": primary("fanduel", "betrivers")["nba"]["books"] if first else {}}
    def get(url, **kwargs):
        assert kwargs["tries"] == 1 and kwargs["max_bytes"] <= 2 * 1024 * 1024
        if url.endswith("content-managed-page"):
            assert kwargs["params"]["customPageId"] == "nhl"
            calls.append(("fanduel", "nhl"))
            return fd(isolated)
        if url.endswith("event-page"):
            calls.append(("fanduel", "match"))
            return fd(isolated)
        if url.endswith("betoffer/event/10.json"):
            calls.append(("betrivers", "match"))
            return provider(isolated, "betrivers")
        assert url.endswith("listView/ice_hockey/nhl.json")
        calls.append(("betrivers", "nhl"))
        return {"events": [{"event": event(isolated), "betOffers": [market(isolated)]}]}
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(host, "_print", lambda *a: None)
    monkeypatch.setattr(host, "books_league", normal)
    answer = host.cmd_books(SimpleNamespace(leagues=["nba", "nfl"]), None)
    assert calls == [("primary", "nba"), ("primary", "nfl"), ("other", "nfl"), ("other", "nba"),
                     ("fanduel", "nhl"), ("fanduel", "match"), ("betrivers", "nhl"), ("betrivers", "match")]
    # the same market on the listing and on the match page is one line
    assert all(r["quotes"] == r["listed"] == 1 and r["requests"] == 2 for r in answer["supplemental_books"].values())
    assert answer["resolver_builds"] == []
    monkeypatch.setenv("SPORTS_SUPPLEMENTAL_BOOKS", "0")
    assert "supplemental_books" not in host.cmd_books(SimpleNamespace(leagues=["nba"]), None)
    assert len(calls) == 10


def test_retry_after_and_existing_host_cooldown_stop_reads(monkeypatch, isolated):
    calls = []
    def limit(url, **kwargs):
        calls.append(True)
        raise net.HttpError(429, url, not_before=isolated + 7200)
    monkeypatch.setattr(net, "get_json", limit)
    report = primary("betrivers")
    assert job.tick(worker.TimeBudget(seconds=15), report)["betrivers"]["http"] == 429
    db = store.connect()
    try:
        until = store.provider_state(db, "supplemental:betrivers")["cooldown_until"]
        assert quotes.epoch(until) >= isolated + 7200
        store.set_setting(db, "supplemental:betrivers:nhl", "")
        store.note_result(db, "fanduel", worker.FetchResult(error="wait"), cooldown_until=until)
    finally:
        db.close()
    result = job.tick(worker.TimeBudget(seconds=15), primary("fanduel", "betrivers"))
    assert all(info["state"] == "cooling_down" for info in result.values()) and len(calls) == 1


def test_wrong_sport_closed_market_future_observation_and_unsupported_scopes(isolated, monkeypatch):
    d = provider(isolated, "betrivers")
    ev = parsers.events("betrivers", "nhl", d, isolated, detail=True)[0]
    assert not parsers.events("betrivers", "wnba", d, isolated, detail=True)
    for sport in ("cbb", "cfb"):                       # all-props-1222: read like the others, with their own member switch
        assert not parsers.events("betrivers", sport, d, isolated, detail=True)
        assert not job._enabled("betrivers", sport) and not job._enabled("fanduel", sport)
        monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper(), "1")
        assert job._enabled("betrivers", sport) and job._enabled("fanduel", sport)
    with pytest.raises(ValueError):
        parsers.events("betrivers", "tennis", d, isolated)
    changed = copy.deepcopy(d)
    changed["betOffers"][0]["outcomes"][0]["changedDate"] = iso(isolated + 5)
    assert parsers.detail("betrivers", "nhl", ev, changed, isolated) == []
    m = d["betOffers"][0]
    m["outcomes"][1]["status"] = "SUSPENDED"
    row, = parsers.detail("betrivers", "nhl", ev, d, isolated)
    assert row["under"] is None and row["over"] == 1.909
    m["tags"].append("PRICE_BOOST")
    assert parsers.detail("betrivers", "nhl", ev, d, isolated) == []
    assert quotes.offers("cfb", isolated) == []


def test_indexed_full_slate_keeps_only_real_prices_and_no_account_fields(monkeypatch, isolated):
    t = isolated
    raw = {"sport": "nhl", "book": "kalshi", "kind": "ask", "teams": ["NS", "SL"],
           "player": "Example Player", "period": "full_game", "stat": "shots_on_goal", "line": 2.5,
           "start": t + 2400, "seen": t - 10, "expires": t + 890, "over": .51, "under": None}
    def exchange(sport, now):
        yield dict(raw, source_id="untrusted", unused="discard")
        for i in range(50_000):
            yield dict(raw, source_id=f"CAL-{i:06d}")
    monkeypatch.setitem(sys.modules, "sports.supplemental_exchanges", SimpleNamespace(offers=exchange))
    blob = job.panel("nhl", t)
    assert b"discard" not in blob and len(blob) <= job.CAP + 100
    doc = {"sport": "nhl", "supplemental_books": json.loads(blob)}
    quotes.observe("nhl", doc)
    kept = len(quotes.offers("nhl", t))
    assert 4000 < kept <= job.ROWS                      # the byte cap ends it before the row cap
    quotes.observe("nhl", {"sport": "nhl", "supplemental_books": {"at": t - 1, "offers": []}})
    assert len(quotes.offers("nhl", t)) == kept
    wrong = [dict(raw, source_id="bad-a", over=1), dict(raw, source_id="bad-b", under=0),
             dict(raw, source_id="bad-c", start=t), dict(raw, source_id="bad-d", teams=["NS", "NS"]),
             dict(raw, source_id="bad-e", stat="points", period="first_half"),
             dict(raw, source_id="bad-f", player="J. Example"), dict(raw, source_id="bad-g", seen=t + 9),
             dict(raw, source_id="bad-h", kind="decimal"), dict(raw, source_id="bad-i", sport="mlb"),
             dict(raw, source_id="conflict", over=.4), dict(raw, source_id="conflict", over=.6)]
    quotes.observe("nhl", {"sport": "nhl", "supplemental_books": {"at": t + 1, "offers": wrong}})
    assert not quotes.offers("nhl", t + 2)
    quotes.observe("nhl", doc)
    assert not quotes.offers("nhl", t + 2)
    assert job.panel("cfb", t) is None

@pytest.mark.parametrize("field", ["promo", "live", "protected", "closed", "locked", "suspended", "competition"])
def test_contract_conflicts_cannot_disappear_during_publication(isolated,field):
    t = isolated
    good = dict(sport="wnba", book="fanduel", kind="decimal", teams=["NY", "LA"],
                player="Example Player", period="full_game", stat="points", line=14.5,
                start=t+3600, seen=t-1, expires=t+240, over=1.91, under=None, source_id="ok")
    bad = dict(good, source_id="bad", **{field: "nba" if field == "competition" else True})
    quotes.observe("wnba", {"sport":"wnba", "supplemental_books":{"at":t,"offers":[bad,good]}})
    assert [x["source_id"] for x in quotes.offers("wnba",t)] == ["ok"]


@pytest.mark.parametrize("switch", ["true", "yes", "ON", "1"])
def test_sports_job_uses_normal_ingest_switch(switch, isolated, monkeypatch):
    monkeypatch.setenv("SPORTS_INGEST",switch)
    assert "nhl" in job.active({"fanduel"},isolated)


# ------------------------------------------------------------------------------------------------------- books-turn-1223
def well(t, *books, **bad):
    """The ordinary reader's saved state: answered a minute ago, no failure."""
    db = store.connect()
    try:
        for b in books:
            store.note_result(db, b, SimpleNamespace(error=None, credits_remaining=None, blocked=False), now=datetime.fromtimestamp(t - 60, timezone.utc))
        for b, (error, blocked) in bad.items():
            store.note_result(db, b, SimpleNamespace(error=None, credits_remaining=None, blocked=False), now=datetime.fromtimestamp(t - 90, timezone.utc))
            store.note_result(db, b, SimpleNamespace(error=error, credits_remaining=None, blocked=blocked), now=datetime.fromtimestamp(t - 60, timezone.utc),
                              cooldown_until=iso(t + 600))
    finally:
        db.close()


def listing(isolated, calls):
    def get(url, **kwargs):
        calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("betoffer/event/10.json"):
            return provider(isolated, "betrivers")
        assert url.endswith("listView/ice_hockey/nhl.json"), url
        return {"events": [{"event": event(isolated), "betOffers": [market(isolated)]}]}
    return get


def test_a_night_full_of_nba_and_nfl_still_reads_the_other_leagues_first(monkeypatch, isolated):
    from sports import worker as host
    calls = []
    def busy(con, league, budget=None, **kw):
        calls.append(league)
        budget.skip("fanduel", league, "run time budget", 3)          # the job has no time left over: tick() stays away
        return {"due": True, "books": {}}
    monkeypatch.setattr(net, "get_json", listing(isolated, calls))
    monkeypatch.setattr(host, "_print", lambda *a: None)
    monkeypatch.setattr(host, "books_league", busy)
    well(isolated, "betrivers")
    out = host.cmd_books(SimpleNamespace(leagues=["nba", "nfl"]), None)
    assert calls[:2] == ["nhl.json", "10.json"] and calls[2:] == ["nba", "nfl", "nfl", "nba"]
    assert out["supplemental_turn"]["betrivers"]["quotes"] == 1 and "supplemental_books" not in out
    calls.clear()
    out = host.cmd_books(SimpleNamespace(leagues=["nba", "nfl"]), None)           # a minute later: the ordinary passes first again
    assert calls == ["nba", "nfl", "nfl", "nba"] and "supplemental_turn" not in out
    monkeypatch.setattr(job, "TURN_S", 0)
    monkeypatch.setenv("SPORTS_SUPPLEMENTAL_BOOKS", "0")
    assert "supplemental_turn" not in host.cmd_books(SimpleNamespace(leagues=["nba"]), None)


def test_the_turn_leaves_out_a_book_whose_own_reader_failed_or_went_quiet(monkeypatch, isolated):
    calls = []
    monkeypatch.setattr(net, "get_json", listing(isolated, calls))
    assert job.turn(worker.TimeBudget(seconds=60)) is None and not calls              # no book has answered yet
    well(isolated - job.SEEN_OK_S, "fanduel", "betrivers", "bovada")
    assert job.turn(worker.TimeBudget(seconds=60)) is None and not calls              # last heard too long ago
    well(isolated, "betrivers", fanduel=("HTTP 403", True), bovada=("HTTP 429", False))
    out = job.turn(worker.TimeBudget(seconds=60))
    assert set(out) == {"betrivers"} and calls == ["nhl.json", "10.json"]


def test_a_full_store_stops_the_turn_too(monkeypatch, isolated):
    from sports import worker as host
    calls = []
    monkeypatch.setattr(net, "get_json", listing(isolated, calls))
    monkeypatch.setattr(host, "_print", lambda *a: None)
    monkeypatch.setattr(host, "books_league", lambda *a, **k: {"due": False, "books": {}})
    def full():
        raise host.BudgetExceeded("ingestion paused")
    monkeypatch.setattr(host, "_check_budget", full)
    well(isolated, "betrivers")
    assert host.cmd_books(SimpleNamespace(leagues=["nba"]), None)["supplemental_turn"] == {"state": "unavailable", "reason": "BudgetExceeded"}
    assert not calls
