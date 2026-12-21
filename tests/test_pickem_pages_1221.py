"""Existing repository provider captures, with inert league/identity substitutions.
Price arrays, multipliers and order-book selections are the captured values.
No requests and no claims that a captured price exists for a different league.
"""
import base64
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import book_providers as bp
import pickem_extra as extra
import pickem_pages as pages
from tests.test_dfs_more_1209 import load
from tests.test_hotstreak_1209 import load as hs


NOW = bp._iso_ts("2026-12-09T18:26:48Z")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bp.reset()
    monkeypatch.setattr(bp, "start", lambda *a: False)
    for f in ("SCOUT_RESEARCH_1220", "SCOUT_PICKEM_EXTRA"):
        monkeypatch.setenv(f, "1")
    for b in ("EPICK", "SPLASH", "HOTSTREAK"):
        for f in ("SCOUT_BOOK_", "SCOUT_DFS_"):
            monkeypatch.setenv(f + b, "1")
    yield
    bp.reset()


def league_epick():
    doc = load("epick_board.json")
    for e in doc["sportEvents"]:
        if e["tournamentName"] == "NBA":
            e.update(tournamentName="College Basketball", tournamentId=648)
        if e["tournamentName"] == "NFL":
            e.update(tournamentName="College Football", tournamentId=27653)
    return doc


def test_epick_uses_verified_after_fee_values_not_a_second_call(tmp_path, monkeypatch):
    d = league_epick()
    p = bp.providers()["epick"]
    calls = []
    def fetch(url, **kw):
        calls.append(url)
        if kw["etag"]:
            return 304, None, kw["etag"]
        return 200, json.dumps(d).encode(), "v1"

    st = bp.poll_epick(tmp_path, NOW, fetch)
    assert len(calls) == 1 and not st["offers"]
    for sport in ("cbb", "cfb"):
        rows = extra.offers(sport, NOW)
        assert rows and all(r["kind"] == "decimal" and r["period"] == "full_game" for r in rows)
        assert all(r["seen"] < NOW < r["expires"] == r["seen"] + p["feed"]["stale_after_s"] for r in rows)
        assert all(v > 1 for r in rows for v in (r["over"], r["under"]) if v is not None)
        assert not extra.offers(sport, max(r["expires"] for r in rows))
        monkeypatch.setenv("SCOUT_DFS_EPICK", "0")
        assert not extra.offers(sport, NOW)
        monkeypatch.setenv("SCOUT_DFS_EPICK", "1")
    old = extra.offers("cbb", NOW)
    bp.poll_epick(tmp_path, NOW + 300, fetch)
    assert len(calls) == 2 and st["not_modified"] == 1
    assert extra.offers("cbb", NOW + 300) == [r for r in old if r["expires"] > NOW + 300]
    assert not extra.offers("cbb", NOW + 1200)


@pytest.mark.parametrize("damage", ["league", "sport", "event", "price", "stale", "match", "contract", "clock"])
def test_epick_excludes_wrong_or_unverified_markets(damage):
    doc = league_epick()
    p = bp.providers()["epick"]
    assert pages.epick(doc, p, NOW)
    for e in doc["sportEvents"]:
        if damage == "league":
            e["tournamentId"] += 1
        if damage == "sport":
            e["sportName"] = "Tennis"
        if damage == "match":
            e["competitors"] = e["competitors"][:1]
        if damage == "event":
            e["status"] = "started"
    for group in doc["markets"]:
        for m in group["markets"]:
            for c in m.get("marketContracts", []):
                if damage == "stale":
                    c["quoteVerifiedAt"] = "2026-12-09T17:00:00Z"
                if damage == "contract":
                    c["id"] = -1
                for opts in c["selections"]:
                    for s in opts:
                        if damage == "price":
                            s.pop("adjustedPriceFormats", None)
                            s.pop("priceFormatsAfterFee", None)
    if damage == "clock":
        doc["generatedAt"] = "2026-12-09T19:00:00Z"
    assert not pages.epick(doc, p, NOW)


def league_splash(league):
    original = "nfl" if league == "ncaaf" else "nba"
    d = load("splash_" + original + ".json")
    doc = json.loads(json.dumps(d).replace('"' + original + '"', '"' + league + '"'))
    if league == "nhl":
        for g in doc["included"]["games"]:
            g["state"]["type"] = g["state"]["sport"] = "ice_hockey"
    return doc


def test_splash_polls_core_first_only_uses_spare_pages_and_exposes_probabilities(tmp_path, monkeypatch):
    calls = []
    def fetch(url, **kw):
        league = parse_qs(urlsplit(url).query)["league"][0]
        calls.append(league)
        if league in ("nba", "nfl"):
            d = load("splash_" + league + ".json")
        else:
            assert kw["tries"] == 1 and kw["timeout"] <= 5
            d = league_splash(league)
        d["total"] = len(d["data"])
        return 200, json.dumps(d).encode(), None
    st = bp.poll_splash(tmp_path, NOW, fetch, sleep=lambda s: None)
    assert calls == ["nba", "nfl", "nhl", "ncaab"]
    assert {o["sport"] for o in st["offers"]} == {"nba", "nfl"}
    initial = len(st["offers"])
    for sport in ("nhl", "cbb"):
        rows = extra.offers(sport, NOW)
        assert rows and all(r["kind"] == "chance" and r["team"] in r["teams"] for r in rows)
        assert all(0 < v < 1 for r in rows for v in (r["over"], r["under"]) if v is not None)
        assert not extra.offers(sport, NOW + 900)
    bp.poll_splash(tmp_path, NOW + 180, fetch, sleep=lambda s: None)
    assert calls[4:7] == ["nba", "nfl", "ncaaf"] and len(st["offers"]) == initial
    monkeypatch.setenv("SCOUT_PICKEM_EXTRA", "0")
    assert not extra.offers("cbb", NOW + 181)
    bp.poll_splash(tmp_path, NOW + 360, fetch, sleep=lambda s: None)
    assert len(calls) == 10 and calls[-2:] == ["nba", "nfl"] and "extra_rows" not in st


@pytest.mark.parametrize("field", ["team", "game", "league", "player", "clock"])
def test_splash_identity_rechecked(field):
    d, p = league_splash("ncaab"), bp.providers()["splash"]
    assert pages.splash(d, p, NOW, "ncaab")
    if field == "team":
        d["included"]["teams"] = []
    if field == "player":
        d["included"]["entities"] = []
    for g in d["included"]["games"]:
        if field == "league":
            g["league"] = "nba"
        if field == "game":
            g["state"]["phase"] = "live"
        if field == "clock":
            g["start_date"] += 1000
    assert not pages.splash(d, p, NOW, "ncaab")


def games():
    g = hs("hotstreak_games.json")
    game = next(x for x in g["data"]["games"] if x["league"]["name"] == "NBA")
    game["league"] = dict(name="NCAA", id=base64.b64encode(b"gid://hs3/League/9").decode().strip("="))
    return g


def test_hotstreak_exact_league_and_game_then_only_approved_category(tmp_path, monkeypatch):
    g = games()
    table = pages.leagues(g, NOW)
    assert set(table) == {"NCAA"}
    calls = []
    def fetch(url, **kw):
        calls.append(url)
        query = parse_qs(urlsplit(url).query)
        if query["operationName"] == ["games"]:
            return 200, json.dumps(g).encode(), None
        return 200, json.dumps(hs("hotstreak_search.json")).encode(), None
    st = bp.poll_hotstreak(tmp_path, NOW, fetch, sleep=lambda s: None)
    assert st["offers"] and all(r["sport"] == "nfl" for r in st["offers"])
    rows = extra.offers("cbb", NOW)
    assert rows and all(r["kind"] == "multiplier" and r["team"] in r["teams"] for r in rows)
    assert all(v >= 1 for r in rows for v in (r["over"], r["under"]) if v is not None)
    assert not extra.offers("nhl", NOW)
    last = json.loads(parse_qs(urlsplit(calls[-1]).query)["variables"][0])
    assert last["filters"] == {"league": table["NCAA"][0], "activeMarketsOnly": True}
    monkeypatch.setenv("SCOUT_DFS_HOTSTREAK", "0")
    assert not extra.offers("cbb", NOW)
    game = next(x for x in g["data"]["games"] if x["league"]["name"] == "NCAA")
    game["league"]["id"] = base64.b64encode(b"gid://hs3/League/4").decode().strip("=")
    assert not pages.leagues(g, NOW)
    game["league"]["name"] = "NHL"
    assert not pages.hotstreak(hs("hotstreak_search.json"), bp.providers()["hotstreak"], NOW,
                               "NHL", pages.leagues(g, NOW))


@pytest.mark.parametrize("book,code,minimum", [("hotstreak", 426, 21600), ("hotstreak", 403, 21600), ("splash", 429, 3600)])
def test_spare_slot_honors_hold_and_existing_caps(book, code, minimum):
    st, p = bp.state(book), bp.providers()[book]
    table = pages.SPLASH if book == "splash" else pages.leagues(games(), NOW)
    cap = p["feed"]["max_pages_per_league"] * len(p["feed"]["leagues"])
    calls = []
    def fetch(url, **kw):
        calls.append(url)
        raise bp.FetchError("held", code, retry_after=3600)
    for deadline, used in ((NOW + 100, cap), (NOW + 1, 0), (NOW + 100, 0)):
        pages.pages(st, p, table, fetch, lambda s: None, lambda: NOW, deadline, used, NOW)
    assert len(calls) == 1 and st["last_status"] == code and st["next_at"] >= NOW + minimum
    assert not bp.due(st, p["feed"], NOW + minimum - 1)


def test_full_game_power_play_points_need_exact_epick_type_and_label():
    d = league_epick()
    p = bp.providers()["epick"]
    for e in d["sportEvents"]:
        if e["tournamentId"] == 648:
            e.update(tournamentName="NHL", tournamentId=234, sportName="Ice Hockey")
    for group in d["markets"]:
        for m in group["markets"]:
            if m.get("subType") == "player_total_points":
                m.update(subType="player_powerplay_points")
    assert not any(r["stat"] == "power_play_points" for r in pages.epick(d, p, NOW))
    for group in d["markets"]:
        for m in group["markets"]:
            if m.get("subType") == "player_powerplay_points":
                m["name"] = m["name"].removesuffix(" Total Points") + " Power Play Points"
    results = [r for r in pages.epick(d, p, NOW) if r["stat"] == "power_play_points"]
    assert results and all(r["sport"] == "nhl" and r["period"] == "full_game" for r in results)


@pytest.mark.parametrize("league,key,expected", [
    ("nhl", "powerplay_points", "power_play_points"), ("nhl", "goals", "goals"),
    ("nhl", "blocked_shots", "blocked_shots"), ("nhl", "saves", "saves"),
    ("ncaab", "assists_plus_rebounds", "ra"), ("ncaab", "steals_plus_blocks", "stocks"),
    ("ncaab", "turnovers", "turnovers"), ("ncaab", "steals", "steals"), ("ncaab", "blocks", "blocks"),
    ("ncaaf", "passing_plus_rushing_yards", "pass_rush_yds"), ("ncaaf", "longest_rush", "longest_rush"),
    ("ncaaf", "rushing_touchdowns", "rush_td"), ("ncaaf", "receiving_touchdowns", "rec_td"),
    ("ncaaf", "field_goals_made", "field_goals"), ("ncaaf", "extra_points_made", "extra_points"),
    ("ncaaf", "total_kicking_points", "kicking_points"),
    ("ncaaf", "interceptions", None), ("ncaaf", "anytime_touchdown", None), ("ncaab", "double_double", None),
])
def test_only_explicit_active_splash_types(league, key, expected):
    p = bp.providers()["splash"]
    d = league_splash(league)
    card = d["data"][0]
    card.update(type=key, related_props=[])
    d["data"] = [card]
    rows = pages.splash(d, p, NOW, league)
    if expected is None:
        assert not rows
        return
    assert len(rows) == 1 and rows[0]["stat"] == expected and rows[0]["kind"] == "chance"
    card["status"] = "inactive"
    assert not pages.splash(d, p, NOW, league)


def test_college_football_keeps_receiving_and_longest_reception_distinct():
    d = league_splash("ncaaf")
    stats = {r["stat"] for r in pages.splash(d, bp.providers()["splash"], NOW, "ncaaf")}
    assert {"longest_reception", "rec_yds", "rec", "pass_cmp", "pass_yds", "pass_td"} <= stats
    assert not (stats & {"interceptions", "pass_int", "rush_rec_td"})


@pytest.mark.parametrize("number,stat", [(233, "power_play_points"), (234, "plus_minus"), (225, None), (236, None)])
def test_exact_hotstreak_hockey_categories_only(number, stat):
    from tests.test_hotstreak_1209 import m64, market, rung
    games_doc = games()
    g = next(x for x in games_doc["data"]["games"] if x["league"]["name"] == "NCAA")
    g["league"] = {"name": "NHL", "id": base64.b64encode(b"gid://hs3/League/4").decode().strip("=")}
    table = pages.leagues(games_doc, NOW)
    doc = hs("hotstreak_search.json")
    section = doc["data"]["search"]
    item = next(x for x in section["results"] if x["participant"]["opponentId"] in table["NHL"][1])
    # Keep the repo's source probabilities exactly, changing only the
    # category wrapper and the sign of a signed +/- line.
    line, over, under, _ = next(r for _, _, ladder in bp.hotstreak_markets(item["markets64"], 2000000)
                                for r in ladder if r[0] > 0 and r[1] and r[2] and not r[3])
    item["markets64"] = m64(market(number, [rung(-line if number == 234 else line, over, under)]))
    section["results"] = [item]
    rows = pages.hotstreak(doc, bp.providers()["hotstreak"], NOW, "NHL", table)
    if stat is None:
        assert not rows
    else:
        assert len(rows) == 1 and rows[0]["stat"] == stat and rows[0]["kind"] == "multiplier"
        assert (rows[0]["line"] < 0) == (number == 234)
