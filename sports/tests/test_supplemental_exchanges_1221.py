"""Publicly listed player contracts, existing NHL roster and deliberately synthetic prices/clocks. No API traffic."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from sports import supplemental_exchanges as se
from sports import kalshi_pace as pace, net
from sports.new_sports import entities, member
from sports.new_sports.archive import save
from sports.tests.conftest import fixture
from sports.tests.test_kalshi_pace_1213 import clock as pace_clock  # noqa: F401

GOOD = {"partial": True, "requests": 1, "matched": 7}
PLAYER = {"repriced": 4, "invalid": 0}
GAME = "2026-12-17T03:00:00Z"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


@pytest.fixture
def clk(request, monkeypatch):
    c = request.getfixturevalue("pace_clock")
    c.t = se._time(GAME) - 7200
    monkeypatch.setattr(se, "time", pace.time)
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_EXCHANGES", "1")
    for sport in se.SERIES:
        monkeypatch.setenv(member.switch_name(sport), "1")
    c.call()  # successful mixed player/game slot establishes a shared host budget
    return c


def data(clk, sport="nhl", series=None, n=2):
    """The LA/SJ roster and site listing are public. Calendar dates, prices and MLB test athletes are fixtures."""
    now = iso(clk.t)
    source = se.SOURCE[sport]
    if sport == "nhl":
        original = entities.roster(fixture("new_sports_shadow_1211/nhl_roster_sjs_real_1211.json"), sport, 28, now)
        person = next(p for p in original if p["name"] == "Macklin Celebrini")
        a, b = dict(id=28, aliases=["SJS", "SJ"]), dict(id=54, aliases=["VGK"])
        slug, suffix = "26DEC16SJVGK", "SJMCELEBRINI71"
        series = series or "KXNHLPTS"
        tag = "SJ vs VGK (Dec 16)"
    elif sport == "wnba":
        a, b = dict(id=1, aliases=["GS"]), dict(id=2, aliases=["ATL"])
        person = dict(id="wnba:espn:123", sport=sport, team_id=2, name="Allisha Gray", observed_at=now)
        slug, suffix = "26DEC16GSATL", "ATLAGRAY15"
        series = series or "KXWNBA3PT"
        tag = "GS vs ATL (Dec 16)"
    else:
        a, b = dict(id=1, aliases=["PIT"]), dict(id=2, aliases=["NYY"])
        person = dict(id="mlb:mlb:123", sport=sport, team_id=2, name="John Test", observed_at=now, role="P")
        slug, suffix = "26DEC162200PITNYY", "NYYJTEST12"
        series = series or "KXMLBKS"
        tag = "PIT vs NYY (Dec 16)"
    e = dict(id=f"{sport}:{source}:502", sport=sport, source=source, status="scheduled", start=GAME,
             observed_at=now, teams=[b, a] if sport == "wnba" else [a, b])
    root = member._default_root() / sport
    save(root / "calendar" / "2026-12-16.json", dict(observed_at=now, events=[e]))
    save(root / "rosters" / (str(person["team_id"]) + ".json"), dict(observed_at=now, players=[person]))
    parent = series + "-" + slug
    # Ask fields/strike/status follow the captured sports/tests/fixtures/kalshi_nbapts.json response schema.
    market = dict(ticker=f"{parent}-{suffix}-{n}", event_ticker=parent, yes_sub_title=f"{person['name']}: {n}+",
                  strike_type="greater", floor_strike=n - .5, status="active", market_type="binary",
                  open_time=iso(clk.t - 500), close_time=iso(clk.t + 10800), yes_ask_dollars="0.4200",
                  no_ask_dollars="0.6100", yes_ask_size_fp="30.00")
    return {"events": [dict(event_ticker=parent, series_ticker=series, sub_title=tag, markets=[market])], "cursor": ""}


def test_ingest_real_schedule_shape_and_read_only_delivery(clk, monkeypatch):
    doc = data(clk)
    calls = []

    def get(url, params, **kw):
        assert url == se.kalshi.API + "/events" and params == {
            "series_ticker": "KXNHLPTS", "status": "open", "with_nested_markets": "true", "limit": 200}
        assert kw == dict(max_bytes=6_000_000, tries=1, timeout=12)
        calls.append(params)
        clk.call()
        return doc

    monkeypatch.setattr(net, "get_json", get)
    unobserved = member._default_root() / "wnba"
    assert not se.offers("wnba", clk.t) and not unobserved.exists()
    assert se.collect("nba", GOOD, PLAYER, clk.t + 60)["stored"] == 1
    seen = clk.t
    path = member._default_root() / "nhl" / se.STATE
    previous = path.stat().st_mtime_ns
    assert se.offers("nhl", seen) == [
        dict(sport="nhl", book="kalshi", source_id="KXNHLPTS-26DEC16SJVGK-SJMCELEBRINI71-2",
             player="Macklin Celebrini", teams=["SJS", "VGK"], team="SJS", start=se._time(GAME),
             stat="points", period="full_game", line=1.5, kind="ask", over=.42, under=.61,
             seen=seen, expires=seen + 900)]
    assert not se.offers("nhl", seen - 1) and not se.offers("nhl", seen + 900)
    assert se.offers("nhl", seen + 899) and not se.offers("mlb", seen)
    monkeypatch.setenv("SCOUT_SUPPLEMENTAL_EXCHANGES", "0")
    assert not se.offers("nhl", seen)
    assert se.collect("nba", GOOD, PLAYER, seen + 60)["state"] == "no_slot"
    assert path.stat().st_mtime_ns == previous and len(calls) == 1


def test_the_props_job_never_saves_a_streamed_price(clk, monkeypatch):
    """The next read writes the saved rows back. A price of Kalshi's live stream, shown without a letter, must not get in among them: at the
    file's limit it would take the place of a row a letter stands on."""
    monkeypatch.setattr(se, "SERIES", {"nhl": se.SERIES["nhl"]})
    doc = data(clk)
    monkeypatch.setattr(net, "get_json", lambda url, **kw: doc)
    assert se.collect("nba", GOOD, PLAYER, clk.t + 60)["stored"] == 1
    path = member._default_root() / "nhl" / se.STATE
    saved = se._file(path)["rows"]
    extra = dict(saved[0], source_id="KXNHLAST-26DEC16SJVGK-SJMCELEBRINI71-1", stat="assists", line=.5, price_only=True)
    monkeypatch.setattr(se, "_streamed", lambda sport, now, rows: rows + [dict(extra, seen=now, expires=now + 60)])
    assert [r.get("price_only") for r in se.offers("nhl", clk.t)] == [None, True]
    clk.t += 120                                                              # the saved row is still current, and another series is read
    monkeypatch.setattr(net, "get_json", lambda url, **kw: {"events": [], "cursor": ""})
    assert se.collect("nfl", GOOD, PLAYER, clk.t + 60)["stored"] == 1 and se._file(path)["rows"] == saved


def test_an_unreadable_saved_row_is_no_answer_as_before(clk, monkeypatch):
    monkeypatch.setattr(se, "_file", lambda path: {"rows": ["not a row"]})
    assert se.offers("nhl", clk.t) == []


@pytest.mark.parametrize("sport,series", [(k, v) for k, values in se.SERIES.items() for v in values])
def test_whitelist_individual_game_threshold_only(clk, sport, series):
    doc = data(clk, sport, series)
    catalog = se._catalog(sport, clk.t)
    if series == "KXNHLSAVE":
        person = catalog[1]["28"][0]
        assert not se._parse(doc, sport, series, catalog, clk.t)
        person.update(name="Yaroslav Askarov", role="G", context={"jersey": 30})
        m = doc["events"][0]["markets"][0]
        m.update(ticker=m["ticker"].replace("SJMCELEBRINI71", "SJYASKAROV30"), yes_sub_title="Yaroslav Askarov: 2+")
    [row] = se._parse(doc, sport, series, catalog, clk.t)
    assert row["stat"] == se.SERIES[sport][series] and row["period"] == "full_game"
    assert row["team"] in row["teams"] and row["line"] == 1.5 and row["kind"] == "ask"
    if series == "KXMLBKS":
        catalog[1]["2"][0]["role"] = "1B"
        assert not se._parse(doc, sport, series, catalog, clk.t)


@pytest.mark.parametrize("case", ["foreign", "strike", "suspended", "expired", "future", "name", "team", "collision",
                                  "unresolved", "jersey", "weak", "malformed", "crossed", "provider_age", "not_open",
                                  "wrong_pair", "wrong_sport", "wrong_day", "partial", "duplicate", "shape"])
def test_reject_uncertain_or_untradeable(clk, case):
    doc = data(clk)
    ev = doc["events"][0]
    m = ev["markets"][0]
    catalog = se._catalog("nhl", clk.t)
    if case == "foreign":
        m["event_ticker"] = "KXNHLPTS-26DEC16BOSNYR"
    elif case == "strike":
        m["floor_strike"] = 2.5
    elif case == "suspended":
        m["status"] = "inactive"
    elif case == "expired":
        m["close_time"] = iso(clk.t)
    elif case == "future":
        m["open_time"] = iso(clk.t + 3)
    elif case == "name":
        m["yes_sub_title"] = "M. Celebrini: 2+"
    elif case == "team":
        m["ticker"] = m["ticker"].replace("-SJM", "-VGKM")
    elif case == "collision":
        catalog[1]["28"].append(dict(catalog[1]["28"][0], id="nhl:nhl:999"))
    elif case == "unresolved":
        catalog[1].clear()
    elif case == "jersey":
        catalog[1]["28"][0]["context"]["jersey"] = 21
    elif case == "weak":
        m["yes_ask_size_fp"], m["no_ask_dollars"] = "0", "1"
    elif case == "malformed":
        m["yes_ask_dollars"], m["no_ask_dollars"] = "NaN", None
    elif case == "crossed":
        m["no_ask_dollars"] = ".31"
    elif case == "provider_age":
        catalog[1]["28"][0]["observed_at"] = iso(clk.t - 21600)
    elif case == "not_open":
        m["market_type"] = "scalar"
    elif case == "wrong_pair":
        ev["sub_title"] = "VGK vs SJ"
    elif case == "wrong_sport":
        ev["series_ticker"] = "KXWNBAPTS"
    elif case == "wrong_day":
        ev["event_ticker"] = ev["event_ticker"].replace("DEC16", "DEC15")
    elif case == "partial":
        doc["cursor"] = "page2"
    elif case == "duplicate":
        ev["markets"].append(deepcopy(m))
    elif case == "shape":
        m["yes_sub_title"] = "Macklin Celebrini: 1+"
    if case in ("foreign", "partial", "duplicate", "wrong_sport"):
        with pytest.raises(ValueError):
            se._parse(doc, "nhl", "KXNHLPTS", catalog, clk.t)
    else:
        assert not se._parse(doc, "nhl", "KXNHLPTS", catalog, clk.t)


@pytest.mark.parametrize("status", [429, 503])
def test_real_transport_hold_blocks_every_reader_and_supplemental_first(clk, monkeypatch, status):
    data(clk)
    calls = []
    def deny(*a, **kw):
        calls.append(a)
        return clk.call(status, "833")

    monkeypatch.setattr(net, "get_json", deny)
    rejected = se.collect("nba", GOOD, PLAYER, clk.t + 60)
    assert rejected["state"] == "failed" and not se.offers("nhl", clk.t)
    # A second worker has no in-process hold. The persisted host budget still applies at transport.
    net._HOLD.clear()
    clk.t += 600
    assert se.collect("nfl", GOOD, PLAYER, clk.t + 60)["state"] == "deferred"
    for host in (pace.HOST, net.KALSHI_PREVIOUS):
        with pytest.raises(net.HttpError) as exc:
            clk.call(url="https://" + host + "/trade-api/v2/events")
        assert exc.value.held
    assert len(clk.sent) == 2 and len(calls) == 1


def test_no_poll_during_primary_cooldown_or_without_completed_prerequisites(clk, monkeypatch):
    data(clk)
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: pytest.fail("unsolicited exchange GET"))
    assert se.collect("nba", GOOD, PLAYER, clk.t + 15)["state"] == "deferred"
    for game in ({}, dict(GOOD, partial=False), dict(GOOD, matched=0), dict(GOOD, error="closed")):
        assert se.collect("nba", game, PLAYER, clk.t + 60)["state"] == "no_slot"
    for player in ({}, dict(PLAYER, repriced=0), dict(PLAYER, invalid=1)):
        assert se.collect("nba", GOOD, player, clk.t + 60)["state"] == "no_slot"
    assert se.collect("wnba", GOOD, PLAYER, clk.t + 60)["state"] == "no_slot"
    with pytest.raises(net.HttpError):
        clk.call(429)
    net._HOLD.clear()
    clk.t += 100
    assert se.collect("nba", GOOD, PLAYER, clk.t + 60)["state"] == "deferred"
    assert not (member._default_root() / se.STATE).exists()


def test_fair_selection_across_active_sports_and_empty_or_inactive_sports(clk, monkeypatch):
    for sport in se.SERIES:
        data(clk, sport)
    calls = []
    def get(url, params, **kw):
        calls.append(params["series_ticker"])
        return dict(events=[])  # an empty read consumes a turn and proves no prices
    monkeypatch.setattr(net, "get_json", get)
    monkeypatch.setattr(se, "_poly_get", lambda sport, now: calls.append("poly-" + sport) or [])
    for i in range(5):
        league = ("nba", "nfl")[i % 2]
        assert se.collect(league, GOOD, PLAYER, clk.t + 60)["state"] == "empty"
        assert se.collect(league, GOOD, PLAYER, clk.t + 60)["state"] == "pacing"
        clk.t += 901
    assert calls == ["KXMLBKS", "KXNHLPTS", "KXWNBAPTS", "poly-mlb", "KXNHLAST"]
    assert not any(se.offers(s, clk.t) for s in se.SERIES)
    monkeypatch.setenv(member.switch_name("wnba"), "0")
    assert se.collect("nfl", GOOD, PLAYER, clk.t + 60)["series"] == "KXMLBHIT"
    clk.t += 6 * 3600
    assert se.collect("nba", GOOD, PLAYER, clk.t + 60)["state"] == "no_scheduled_games"
    assert len(calls) == 6


def test_one_sided_ask_and_exact_close_time(clk):
    doc = data(clk)
    m = doc["events"][0]["markets"][0]
    m["close_time"] = iso(clk.t + 33)
    m["no_ask_dollars"] = "1.0000"
    rows = se._parse(doc, "nhl", "KXNHLPTS", se._catalog("nhl", clk.t), clk.t)
    assert rows[0]["over"] == .42 and rows[0]["under"] is None
    path = member._default_root() / "nhl" / se.STATE
    se._save(path, rows)
    assert se.offers("nhl", clk.t + 32) and not se.offers("nhl", clk.t + 33)
    se._save(path, rows * 2)
    assert not se.offers("nhl", clk.t)
    path.write_bytes(b"{" * (se.MAX_BYTES + 1))
    assert not se.offers("nhl", clk.t)


def poly_data(clk, sport="wnba"):
    data(clk, sport)
    directory = member._default_root() / sport
    other = dict(sport=sport, id=f"{sport}:{se.SOURCE[sport]}:643", team_id=1,
                 name="Other Player", observed_at=iso(clk.t))
    save(directory / "rosters" / "1.json", dict(observed_at=iso(clk.t), players=[other]))
    # Captured Gamma schema. Alter only offline fixtures, never call a provider.
    m = deepcopy(fixture("poly_nba.json")[0]["markets"][0])
    base = "wnba-gs-atl-2026-12-16" if sport == "wnba" else "mlb-pit-nyy-2026-12-16"
    m.update(gameStartTime="2026-12-17 03:00:00+00", active=True, archived=False, closed=False,
             acceptingOrders=True, bestBid=.44, bestAsk=.48)
    if sport == "wnba":
        m.update(slug=base + "-points-allisha-gray-17pt5", question="Allisha Gray: Points O/U 17.5",
                 line=17.5, sportsMarketType="points", outcomes='["Yes", "No"]')
    else:
        m.update(slug=base + "-strikeouts-john-test-6pt5", question="John Test: Strikeouts O/U 6.5",
                 line=6.5, sportsMarketType="strikeouts", outcomes='["Over", "Under"]',
                 description='This market will resolve to "Over" if John Test records more than 6.5 strikeouts during '
                 'the game. This market will resolve to "Under" if John Test records less than 6.5 strikeouts during '
                 'the game. The entire game including all extra innings will be considered. If the starting pitcher changes.')
    return [dict(slug=base + "-player-props", active=True, closed=False, markets=[m])]


@pytest.mark.parametrize("sport,stat", [("wnba", "points"), ("mlb", "pitcher_strikeouts")])
def test_poly_game_scope_token_direction_and_ledger(clk, monkeypatch, sport, stat):
    from types import SimpleNamespace
    doc = poly_data(clk, sport)
    ledger, sends = [], []
    monkeypatch.setattr(se.ledger, "reserve", lambda *a, **kw: ledger.append((a, kw)) or (True, None))
    monkeypatch.setattr(se.ledger, "report", lambda *a: ledger.append(a))
    def get(url, params, **kwargs):
        assert url == "https://gamma-api.polymarket.com/events"
        assert params["series_id"] == se.POLY[sport] and params["limit"] == 10
        assert kwargs == {"tries": 1, "timeout": 12, "max_bytes": 6_000_000}
        sends.append(url)
        return SimpleNamespace(status_code=200, json=lambda: doc)
    monkeypatch.setattr(net, "get", get)
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: {"events": []})
    assert se.collect("nba", GOOD, PLAYER, clk.t + 70)["state"] == "empty"
    assert not sends
    clk.t += 901
    result = se.collect("nfl", GOOD, PLAYER, clk.t + 70)
    assert result["series"] == "poly-" + sport and result["valid"] == 1
    [row] = se.offers(sport, clk.t)
    assert row["book"] == "polymarket" and row["kind"] == "ask" and row["stat"] == stat
    assert row["over"] == .48 and row["under"] == .56 and row["period"] == "full_game"
    assert len(sends) == 1 and ledger == [(("polymarket", 1., "/events"), {"wait_s": 0.}), ("polymarket", 200)]
    assert not se.offers(sport, clk.t + 900)


def test_poly_permission_failure_no_secondary_calls(clk, monkeypatch):
    poly_data(clk)
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: {"events": []})
    assert se.collect("nba", GOOD, PLAYER, clk.t + 70)["state"] == "empty"
    clk.t += 901
    monkeypatch.setattr(se.ledger, "reserve", lambda *a, **kw: (False, "cooldown"))
    monkeypatch.setattr(net, "get", lambda *a, **kw: pytest.fail("ledger denial retried"))
    assert se.collect("nfl", GOOD, PLAYER, clk.t + 70)["state"] == "failed"
    assert not se.offers("wnba", clk.t)


def test_poly_hold_persists_across_leagues(clk, monkeypatch):
    poly_data(clk)
    monkeypatch.setattr(net, "get_json", lambda *a, **kw: {"events": []})
    assert se.collect("nba", GOOD, PLAYER, clk.t + 70)["state"] == "empty"
    clk.t += 901
    monkeypatch.setattr(se.ledger, "reserve", lambda *a, **kw: (True, None))
    statuses = []
    monkeypatch.setattr(se.ledger, "report", lambda name, status: statuses.append((name, status)))
    monkeypatch.setattr(net, "get", lambda url, **kw: clk.call(429, "1900", url=url, tries=1))
    assert se.collect("nfl", GOOD, PLAYER, clk.t + 70)["state"] == "failed"
    assert statuses == [("polymarket", 429)]
    assert se._file(member._default_root() / se.STATE)["poly_hold"] == clk.t + 1900
    net._HOLD.clear()
    clk.t += 901
    assert se.collect("nba", GOOD, PLAYER, clk.t + 70)["series"] == "KXWNBAREB"
    assert len(clk.sent) == 2 and not se.offers("wnba", clk.t)


@pytest.mark.parametrize("case", ["late", "game", "reverse", "weak", "not_on_roster", "cross", "closed", "tag",
                                  "line", "dirty", "winner", "duplicate", "bad_title", "ambiguous", "early_end"])
def test_poly_no_team_totals_crossed_prices_or_inexact_joins(clk, case):
    doc = poly_data(clk)
    catalog = se._catalog("wnba", clk.t)
    m = doc[0]["markets"][0]
    if case == "late":
        m["gameStartTime"] = "2026-12-17 03:01:00+00"
    elif case == "game":
        m["sportsMarketType"] = "soccer_team_totals"
    elif case == "reverse":
        m["outcomes"] = '["No","Yes"]'
    elif case == "weak":
        m["bestBid"] = .05
    elif case == "not_on_roster":
        catalog[1]["2"] = []
    elif case == "cross":
        m["bestAsk"] = .41
    elif case == "closed":
        m["closed"] = True
    elif case == "tag":
        doc[0]["slug"] = "wnba-gs-ny-2026-12-16"
    elif case == "line":
        m["line"] = 17
    elif case == "dirty":
        m["acceptingOrders"] = False
    elif case == "winner":
        m["sportsMarketType"] = "moneyline"
    elif case == "duplicate":
        doc[0]["markets"].append(dict(m, bestAsk=.47))
    elif case == "bad_title":
        m["question"] = "Allisha Gray: First Half Points O/U 17.5"
    elif case == "ambiguous":
        catalog[1]["1"][0]["name"] = "Allisha Gray"
    elif case == "early_end":
        m["endDate"] = iso(clk.t)
    assert not se._poly_parse(doc, "wnba", catalog, clk.t)


def test_poly_mlb_only_explicit_entire_game_and_threshold(clk):
    doc = poly_data(clk, "mlb")
    catalog = se._catalog("mlb", clk.t)
    m = doc[0]["markets"][0]
    terms = m["description"]
    question = m["question"]
    for wrong in ("John Test: Strikeouts O/U 7.5", "John Test: Hits O/U 6.5", "John Testerton: Strikeouts O/U 6.5"):
        m["question"] = wrong
        assert not se._poly_parse(doc, "mlb", catalog, clk.t)
    m["question"] = question
    m["description"] = terms.replace("entire game including all extra innings", "first five innings")
    assert not se._poly_parse(doc, "mlb", catalog, clk.t)
    m["description"] = terms.replace("less than 6.5", "less than 7.5")
    assert not se._poly_parse(doc, "mlb", catalog, clk.t)
    m["description"] = terms.replace("strikeouts", "combined hits, runs, and RBIs")
    m["sportsMarketType"] = "hits_runs_rbis"
    m["question"] = "John Test: Hits+Runs+RBIs O/U 6.5"
    m["slug"] = m["slug"].replace("strikeouts", "hits-runs-rbis")
    assert se._poly_parse(doc, "mlb", catalog, clk.t)[0]["stat"] == "hits_runs_rbi"
