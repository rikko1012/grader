"""hs-1 (owner 2026-12-09, "Turn on all these we are partnered with all DFS & sports books"): HotStreak as its own graded pick'em
board tab, exactly like Splash / EPICK (dfs-2): same line = the PrizePicks / Underdog row's side, chance and letter only (0U on a separate entry); CS2 at
another line = the CS2 re-read; other sports at another line ungraded; a side HotStreak does not list = no letter; Grader's side
priced by HotStreak itself above 65% (its published probability p; its multiplier is 1 / p) gets cap-3's hold. Never on a slip,
the +EV / arbitrage sheets, the market-edge column or the Ask tab's other lines. Both flags (SCOUT_BOOK_HOTSTREAK +
SCOUT_DFS_HOTSTREAK) or nothing: flag-off bytes are the base branch's.

HotStreak's API answers 426 without its web client's version field: the poller sends that ONE header (X-HS3-Version, value from
book_providers.json feed.client_version), the repo's own User-Agent and nothing else; a 426 is "client version outdated" with a
long wait, never a retry loop. No network here: fixtures are trimmed from the 2026-12-09 probe's saved answers
(tests/fixtures/hotstreak_1209) plus protobuf ladders built in this file."""
import base64
import json
import struct
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import book_providers as bp
import dfs_platforms as dp
import workspace_books as wb
from tests.test_workspace_api import env, get, records  # noqa: F401

FX = Path(__file__).parent / "fixtures" / "hotstreak_1209"
NOW = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc).timestamp()          # before both sample games
NEW = ("SCOUT_BOOK_HOTSTREAK", "SCOUT_DFS_HOTSTREAK")
FLAGS = NEW + ("SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH", "SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK", "SCOUT_BOOK_SLEEPER",
               "SCOUT_BOOK_DABBLE", "SCOUT_DFS_SLEEPER", "SCOUT_DFS_DABBLE", "SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_BETRIVERS",
               "SCOUT_BOOK_ODDSAPI", "SCOUT_UNITS_ALL", "SCOUT_SIDE_FACTS", "SCOUT_MARKET_EDGE")
NBA_LEAGUE, NFL_LEAGUE = "Z2lkOi8vaHMzL0xlYWd1ZS8x", "Z2lkOi8vaHMzL0xlYWd1ZS8y"


def load(name):
    return json.loads((FX / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for f in FLAGS:
        monkeypatch.delenv(f, raising=False)
    bp.reset()
    wb.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()
    wb.reset()


def on(monkeypatch):
    for n in NEW:
        monkeypatch.setenv(n, "1")


def cfg():
    return bp.providers()["hotstreak"]


# ------------------------------------------------------------------------------------------------- protobuf ladders (tests)

def _vi(n):
    out = bytearray()
    while True:
        b, n = n & 0x7F, n >> 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _fld(num, wt, v):
    if wt == 0:
        body = _vi(v)
    elif wt == 1:
        body = struct.pack("<d", v)
    else:
        body = _vi(len(v)) + v
    return _vi(num << 3 | wt) + body


def rung(line_, over=None, under=None, suspended=False):
    b = _fld(1, 1, line_)
    b += _fld(2, 1, over) if over is not None else b""
    b += _fld(3, 1, under) if under is not None else b""
    return b + (_fld(4, 0, 1) if suspended else b"")


def market(cat, rungs, mid="1:1:0"):
    gid = base64.b64encode(f"gid://hs3/Category/{cat}".encode()).decode().rstrip("=")
    return _fld(1, 2, mid.encode()) + _fld(2, 2, gid.encode()) + b"".join(_fld(3, 2, r) for r in rungs)


def m64(*markets):
    return base64.b64encode(zlib.compress(b"".join(_fld(1, 2, m) for m in markets))).decode()


def result(name, opp, b64, pid="P1", plid="L1"):
    return {"markets64": b64, "participant": {"id": pid, "opponentId": opp, "player": {"id": plid, "fullName": name}}}


def page(*results, total=None):
    return {"data": {"search": {"totalCount": len(results) if total is None else total, "results": list(results)}}}


OPP = {"O1": {"game": "G1", "start": NOW + 7200, "status": "pregame", "league": "NBA", "team": "NY", "teams": ["NY", "Pho"]}}


def parse(doc, opp=None, sport="nba", now=NOW, **kw):
    p = cfg()
    return bp.parse_hotstreak(doc, now, p["stats"], sport, OPP if opp is None else opp, p["feed"]["team_codes"],
                              p["feed"]["ladder_keep"], kw.pop("max_bytes", p["feed"]["max_markets_bytes"]), **kw)


# ------------------------------------------------------------------------------------------------------------- config

def test_hotstreak_is_a_direct_board_only_pickem_provider_and_no_longer_blocked():
    p = cfg()
    assert p["kind"] == "pickem" and p["source"] == "direct" and "hotstreak" in bp.POLLERS and p["board_only"] is True
    assert p["flag"] == "SCOUT_BOOK_HOTSTREAK" and p["board_flag"] == "SCOUT_DFS_HOTSTREAK" and dp.FLAG["hotstreak"] == "SCOUT_DFS_HOTSTREAK"
    assert set(p["sports"]) == {"nba", "nfl"} and p["match"]["team"] == "required" and p["short"] == "HS"
    assert dp.PRICE_FIELD["hotstreak"] == "payout" and "implied_chance" not in p           # 1 / its multiplier = its probability
    f = p["feed"]
    assert f["version_header"] == "X-HS3-Version" and f["client_version"] == "8" and f["client_version_note"]
    assert f["outdated_backoff_s"] >= 6 * 3600 and f["refused_backoff_s"] >= 6 * 3600
    assert f["poll_s"] >= 120 and f["stale_after_s"] >= 900 and f["stale_after_s"] > f["poll_s"] and f["checked_at"] and f["checked_note"]
    assert set(f["leagues"]) == {"NBA", "NFL"} and p["rules"]["sources"] and p["unblocked"]
    assert "hotstreak" not in bp.config()["blocked"]
    shorts = [x.get("short") for x in bp.providers().values()] + [b.get("short") for b in bp.config()["blocked"].values()]
    assert len(shorts) == len(set(shorts))
    for pid in ("sleeper", "dabble"):                                   # the shared poller thread: their budget is unchanged
        assert bp.poll_budget_s(bp.providers()[pid]["feed"]) == min(bp.providers()[pid]["feed"]["poll_s"], 300)
    # every mapped stat is a board market (NBA / NFL keys the live boards carry), never a quarter / half market
    assert set(v[0] for v in p["stats"]["nba"].values()) <= {"points", "assists", "rebounds", "steals", "turnovers", "blocks", "threes",
                                                              "pa", "pr", "ra", "pra", "stocks"}
    assert all(v[1] == "game" for s in p["stats"].values() for v in s.values())


def test_both_flags_or_nothing_and_the_server_turns_them_on():
    import os
    import server
    assert not bp.enabled("hotstreak") and not dp.on("hotstreak") and bp.features() is None
    assert set(NEW) <= set(server.DEFAULT_ON)
    env_ = {"SCOUT_DFS_HOTSTREAK": "0"}
    server.apply_default_flags(env_)
    assert env_["SCOUT_DFS_HOTSTREAK"] == "0" and env_["SCOUT_BOOK_HOTSTREAK"] == "1"           # Render "0" is the rollback
    os.environ["SCOUT_BOOK_HOTSTREAK"] = "1"
    try:
        assert not bp.enabled("hotstreak") and not dp.on("hotstreak")
        os.environ["SCOUT_DFS_HOTSTREAK"] = "1"
        assert bp.enabled("hotstreak") and dp.on("hotstreak")
        os.environ["SCOUT_BOOK_HOTSTREAK"] = "0"
        assert not bp.enabled("hotstreak") and bp.offers("hotstreak") == []
    finally:
        os.environ.pop("SCOUT_BOOK_HOTSTREAK", None)
        os.environ.pop("SCOUT_DFS_HOTSTREAK", None)


# ------------------------------------------------------------------------------------------------------------- HTTP

class _Resp:
    status = 200

    def __init__(self, body=b"{}"):
        self.body, self.headers = body, {}

    def read(self, n=None):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_get_sends_only_the_repo_ua_and_the_named_client_version_header():
    seen = []

    def opener(req, timeout=None):
        seen.append({k.lower(): v for k, v in req.header_items()})
        return _Resp()
    bp.http_get("https://example.invalid/g", opener=opener)
    base = seen[-1]
    assert base == {"user-agent": bp.UA, "accept": "application/json", "accept-encoding": "gzip"}     # no extra header: unchanged
    bp.http_get("https://example.invalid/g", opener=opener,
                headers={"X-HS3-Version": "8", "User-Agent": "Mozilla/5.0", "Cookie": "a=b", "accept": "*/*"})
    assert seen[-1] == dict(base, **{"x-hs3-version": "8"})                    # the UA, Accept and no cookie are never replaced


# ------------------------------------------------------------------------------------------------------------- parse

def _games():
    p = cfg()
    return bp.hotstreak_games(load("hotstreak_games.json"), p["feed"]["leagues"])


def test_games_read_maps_opponents_to_their_game_and_league():
    ids, opp = _games()
    assert ids == {"NBA": NBA_LEAGUE, "NFL": NFL_LEAGUE}
    assert {v["league"] for v in opp.values()} == {"NBA", "NFL"} and all(v["status"] == "pregame" for v in opp.values())
    for bad in ({}, {"data": {"games": 5}}, {"errors": [{"message": "x"}], "data": {"games": []}}, [], None):
        with pytest.raises(ValueError):
            bp.hotstreak_games(bad, cfg()["feed"]["leagues"])


def test_parse_real_page_reads_hotstreaks_default_line_multipliers_and_board_team_codes():
    ids, opp = _games()
    nba = {k: v for k, v in opp.items() if v["league"] == "NBA"}
    offers, skipped = parse(load("hotstreak_search.json"), nba)
    by = {o["stat"]: o for o in offers}
    s = by["points"]
    # the app's own default line: the rung whose over / under probabilities are closest; the multiplier is 1 / p
    assert s["player"] == "Shai Gilgeous-Alexander" and s["line"] == 31.5 and s["period"] == "game" and s["raw_stat"] == "1"
    assert s["over"] == {"offered": True, "payout": 1.793, "price": None} and s["under"] == {"offered": True, "payout": 1.6685, "price": None}
    assert s["team"] == "OKC" and s["event_teams"] == ["okc", "phx"]               # HotStreak's 'Pho' is the board's PHX
    assert s["event_start"] == datetime(2026, 12, 11, 2, tzinfo=timezone.utc).timestamp() and s["game_id"]
    assert by["ra"]["line"] == 10.5 and by["ra"]["over"]["payout"] == 1.7551
    assert {"points", "assists", "threes", "pa", "pr", "ra", "pra"} <= set(by)
    assert skipped["game not listed"] == 1                                       # Josh Allen's game is NFL, not this league
    assert any(k.startswith("unmapped stat: nba ") for k in skipped)              # quarter / double-double: counted, never guessed
    # the ladder: compact (line, over, under) floats, no suspended rung, around the default line
    lad = s["ladder"]
    assert lad.typecode == "d" and len(lad) % 3 == 0 and 31.5 in lad[0::3] and len(lad) // 3 <= 2 * cfg()["feed"]["ladder_keep"] + 1
    nfl = {k: v for k, v in opp.items() if v["league"] == "NFL"}
    (a, *_), _ = parse(load("hotstreak_search.json"), nfl, sport="nfl")
    allen = {o["stat"]: o for o in parse(load("hotstreak_search.json"), nfl, sport="nfl")[0]}["rush_yds"]
    assert allen["line"] == 30.5 and allen["over"]["payout"] == 1.6458 and allen["under"]["payout"] == 1.6113
    assert allen["team"] == "BUF" and allen["event_teams"] == ["buf", "gb"]
    # a started game is never read
    late, sk = parse(load("hotstreak_search.json"), nba, now=datetime(2026, 12, 12, tzinfo=timezone.utc).timestamp())
    assert late == [] and sk["not open before the game"] == 1


def test_parse_sides_follow_the_apps_own_rules():
    doc = page(result("Jalen Brunson", "O1", m64(market(1, [
        rung(20.5, 0.9, 0.3), rung(21.5, 0.62, 0.58), rung(22.5, 0.55, 0.66, suspended=True), rung(23.5, 0.5, 1.02), rung(24.5, 0.3, 1.0)]))))
    (o,), sk = parse(doc)
    assert o["line"] == 21.5 and o["team"] == "NYK" and o["event_teams"] == ["nyk", "phx"] and not sk
    assert o["over"] == {"offered": True, "payout": round(1 / 0.62, 4), "price": None}
    lines = list(o["ladder"][0::3])
    assert 22.5 not in lines and lines == [20.5, 21.5, 23.5, 24.5]                # a suspended rung is never kept
    pick = bp.ladder_pick(o, [23.5])
    assert pick["rung"] == "board" and pick["line"] == 23.5 and pick["under"] == {"offered": False, "payout": None, "price": None}  # 1/p < 1
    assert bp.ladder_pick(o, [24.5])["under"] == {"offered": True, "payout": 1.0, "price": None}                               # exactly 1x
    assert bp.ladder_pick(o, [22.5])["rung"] == "main" and bp.ladder_pick(o, [22.5])["line"] == 21.5   # suspended: the default line
    assert bp.ladder_pick(o, [None, "x", 99.5])["rung"] == "main" and o["line"] == 21.5 and "rung" not in o   # the state offer is never changed
    # a suspended default line: both sides not offered there, the other rungs still pickable
    (s,), _ = parse(page(result("Jalen Brunson", "O1", m64(market(1, [rung(21.5, 0.6, 0.6, suspended=True), rung(22.5, 0.5, 0.7)])))))
    assert not s["over"]["offered"] and not s["under"]["offered"] and list(s["ladder"][0::3]) == [22.5]
    _, sk = parse(page(result("Jalen Brunson", "O1", m64(market(1, [rung(21.5, 0.6, 0.6, suspended=True)])))))
    assert sk == {"every rung suspended": 1}


def test_parse_counts_every_unreadable_part_and_never_raises():
    bomb = base64.b64encode(zlib.compress(b"\x00" * 3_000_000)).decode()
    doc = page(result("A", "O1", "%%%not base64"), result("B", "O1", base64.b64encode(b"not zlib").decode()),
               result("C", "O1", bomb), result("D", "O1", m64(b"\x0a\xff")), result("E", "O9", m64(market(1, [rung(1.5, 0.5, 0.5)]))),
               result("", "O1", m64(market(1, [rung(1.5, 0.5, 0.5)]))), result("F", "O1", None), 5,
               result("G", "O1", m64(market(999, [rung(1.5, 0.5, 0.5)]))), result("H", "O1", m64(market(1, [rung(1.5)]))))
    offers, sk = parse(doc)
    assert offers == [] and sk["unreadable markets"] == 4 and sk["game not listed"] == 1 and sk["no player name"] == 1
    assert sk["no markets"] == 1 and sk["unreadable result"] == 1 and sk["unmapped stat: nba 999"] == 1 and sk["no ladder"] == 1
    for bad in ({}, [], None, {"data": None}, {"data": {"search": {"results": 5}}}, {"errors": [{"m": 1}], "data": {"search": {"results": []}}}):
        assert parse(bad) == ([], {"unreadable page": 1})
    # the same participant and stat twice in one poll: read once
    seen = set()
    one = page(result("Jalen Brunson", "O1", m64(market(1, [rung(21.5, 0.6, 0.6)]))))
    assert len(parse(one, seen=seen)[0]) == 1 and parse(one, seen=seen) == ([], {"market listed twice": 1})


# ------------------------------------------------------------------------------------------------------------- poll

class Fake:
    """GraphQL GETs: the games read, then the league-filtered search pages (NBA: 2 pages, page 2 repeats a market; NFL: 1)."""

    def __init__(self):
        self.calls, self.err, self.body = [], None, None

    def __call__(self, url, etag=None, timeout=None, tries=None, headers=None):
        self.calls.append((url, headers))
        if self.err:
            raise self.err
        q = parse_qs(urlsplit(url).query)
        if self.body is not None:
            return 200, self.body, None
        if q.get("operationName") == ["games"]:
            return 200, json.dumps(load("hotstreak_games.json")).encode(), None
        v = json.loads(q["variables"][0])
        res = load("hotstreak_search.json")["data"]["search"]["results"]
        mine = [r for r in res if (r["participant"]["player"]["fullName"] == "Josh Allen") == (v["filters"]["league"] == NFL_LEAGUE)]
        assert v["filters"]["activeMarketsOnly"] is True
        return 200, json.dumps(page(*mine, total=2 if v["filters"]["league"] == NBA_LEAGUE else 1)).encode(), None


def test_poll_reads_games_then_each_leagues_pages_with_only_the_version_header(tmp_path, monkeypatch):
    on(monkeypatch)
    f, slept = Fake(), []
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=f, sleep=slept.append, clock=lambda: NOW)
    assert st["at"] == NOW and st["failures"] == 0 and len(f.calls) == 4 and len(slept) == 3
    assert all(h == {"X-HS3-Version": "8"} for _, h in f.calls)                 # the config's client version, nothing else
    assert all(u.startswith("https://api3.hotstreak.gg/graphql?query=") for u, _ in f.calls)
    ops = [parse_qs(urlsplit(u).query)["operationName"][0] for u, _ in f.calls]
    assert ops == ["games", "search", "search", "search"]
    pages = [json.loads(parse_qs(urlsplit(u).query)["variables"][0]) for u, _ in f.calls[1:]]
    assert [(x["page"], x["filters"]["league"]) for x in pages] == [(1, NBA_LEAGUE), (2, NBA_LEAGUE), (1, NFL_LEAGUE)]
    assert {o["sport"] for o in st["offers"]} == {"nba", "nfl"} and st["skipped"]["market listed twice"] > 0
    assert bp.offers("hotstreak", "nba", NOW + 1) and bp.freshness(st, cfg()["feed"], NOW + 1) == "ok"
    assert bp.poll_hotstreak(tmp_path, now=NOW + 5, fetch=f, sleep=slept.append) is st and len(f.calls) == 4   # rate limit
    # the poller thread's own path (poll_one) and the admin health rows: JSON-safe with the compact ladders in state
    bp.poll_one("hotstreak", lambda d: bp.poll_hotstreak(d, now=NOW + 5, fetch=f, sleep=slept.append), tmp_path, now=NOW + 5)
    h = {x["id"]: x for x in json.loads(json.dumps(bp.health(NOW + 6)))}["hotstreak"]
    assert h["state"] == "ok" and h["offers"] == len(st["offers"]) and h["by_sport"]["nba"] and h["by_sport"]["nfl"] and st["failures"] == 0
    # the version header is config: a bumped value is sent as it is, no code change
    bp.reset()
    monkeypatch.setitem(cfg()["feed"], "client_version", "9")
    f2 = Fake()
    bp.poll_hotstreak(tmp_path, now=NOW, fetch=f2, sleep=lambda s: None, clock=lambda: NOW)
    assert {h["X-HS3-Version"] for _, h in f2.calls} == {"9"}


def test_a_426_is_client_version_outdated_with_a_long_wait_never_a_retry_loop(tmp_path, monkeypatch):
    on(monkeypatch)
    f = Fake()
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=f, sleep=lambda s: None, clock=lambda: NOW)
    kept = len(st["offers"])
    f.err = bp.FetchError("HTTP 426", 426)
    n = len(f.calls)
    st = bp.poll_hotstreak(tmp_path, now=NOW + 400, fetch=f, sleep=lambda s: None, clock=lambda: NOW + 400)
    feed = cfg()["feed"]
    assert len(f.calls) == n + 1                                                 # one request, then it stops: never a loop
    assert st["last_error"] == "client version outdated (HTTP 426)" and st["last_status"] == 426 and st["failures"] == 1
    assert st["backoff_until"] >= NOW + 400 + feed["outdated_backoff_s"] and st["next_at"] >= NOW + 400 + feed["outdated_backoff_s"]
    for t in (NOW + 405, NOW + 3600, NOW + 400 + feed["outdated_backoff_s"] - 1):
        assert not bp.due(st, feed, t)
    assert len(st["offers"]) == kept and bp.offers("hotstreak", None, NOW + 400)   # last good lines until stale ...
    assert bp.offers("hotstreak", None, NOW + feed["stale_after_s"] + 1) == []      # ... then hidden, never shown as current
    h = {x["id"]: x for x in bp.health(NOW + 401)}["hotstreak"]
    assert h["state"] == "backoff" and h["last_error"] == "client version outdated (HTTP 426)"
    # a 403 is a refusal (recorded, long wait), never worked around
    bp.reset()
    f = Fake()
    f.err = bp.FetchError("HTTP 403", 403)
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=f, sleep=lambda s: None, clock=lambda: NOW)
    assert len(f.calls) == 1 and st["backoff_until"] >= NOW + feed["refused_backoff_s"]
    assert {x["id"]: x for x in bp.health(NOW + 1)}["hotstreak"]["state"] == "refused"


@pytest.mark.parametrize("body", [b"[]", b"null", b'"x"', b"{}", b'{"data": {"games": 5}}', b'{"errors": [{"message": "x"}]}', b"<html>"])
def test_a_bad_200_answer_backs_off_and_keeps_the_last_good_lines(tmp_path, monkeypatch, body):
    on(monkeypatch)
    f = Fake()
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=f, sleep=lambda s: None, clock=lambda: NOW)
    kept = len(st["offers"])
    f.body = body
    st = bp.poll_hotstreak(tmp_path, now=NOW + 400, fetch=f, sleep=lambda s: None, clock=lambda: NOW + 400)
    feed = cfg()["feed"]
    assert st["failures"] == 1 and st["last_error"].startswith("unreadable answer") and st["at"] == NOW and len(st["offers"]) == kept
    assert not bp.due(st, feed, NOW + 405)
    # a good games read but a bad search page: a failure too (never a success with no lines)
    bp.reset()
    g = Fake()
    real = g.__call__

    def bad_pages(url, **kw):
        if "operationName=search" in url:
            g.calls.append((url, kw.get("headers")))
            return 200, body, None
        return real(url, **kw)
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=bad_pages, sleep=lambda s: None, clock=lambda: NOW)
    assert st["failures"] == 1 and not st["at"] and len(g.calls) == 2


def test_poll_stops_at_its_time_budget_and_the_caps(tmp_path, monkeypatch):
    on(monkeypatch)
    t = [NOW]

    def clock():
        t[0] += 200
        return t[0]
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=Fake(), sleep=lambda s: None, clock=clock)
    assert st["failures"] == 1 and st["last_error"] == "time budget" and not st["at"]
    bp.reset()
    monkeypatch.setitem(cfg()["feed"], "max_pages_per_league", 1)
    monkeypatch.setitem(cfg()["feed"], "max_offers", 3)
    st = bp.poll_hotstreak(tmp_path, now=NOW, fetch=Fake(), sleep=lambda s: None, clock=lambda: NOW)
    assert len(st["offers"]) == 3 and st["skipped"]["over the page cap: nba"] == 1 and st["skipped"]["over the row cap"] > 0


# ------------------------------------------------------------------------------------------------------------- grading

def board_rec(name="Jalen Brunson", team="NYK", line_=24.5, stat="points", platform="underdog", side="over", p=0.6, grade="B",
              units=1.0, start="2026-12-09T20:00:00+00:00", teams=("NYK", "PHX"), line_type="standard"):
    return {"sport": "nba", "key": f"nba.e.{name}.{stat}.{line_}.{platform}",
            "event": {"id": "e-" + start, "label": "x", "start_utc": start, "teams": list(teams)},
            "player": {"key": bp.norm(name), "name": name, "team": team},
            "market": {"stat": stat, "stat_label": stat, "period": "full_game", "period_label": "Game", "line_type": line_type},
            "offer": {"platform": platform, "platform_label": platform.title(), "offer_id": f"o-{name}-{platform}-{line_}", "line": line_,
                      "over": {"offered": True, "payout": 1.0}, "under": {"offered": True, "payout": 1.0}},
            "scout": {"side": side, "p_side": p, "p_over": p if side == "over" else 1 - p, "p_under": p if side == "under" else 1 - p,
                      "p_push": 0.0, "projection": 25.0, "grade": grade, "units": units, "units_model": units, "stake_reason": None,
                      "hold": None, "model_version": "M", "read_rev": "r", "validation": {"kind": "live"}},
            "history": {"l10": {"over": 6, "under": 4, "n": 10}}, "state": {"kind": "ok"}}


def hs_side(p):
    return bp.hotstreak_side(p, False)


def _row(base, line_, over, under, sport="nba"):
    return wb.derive("hotstreak", "HotStreak", "pickem", sport, [base], line_, over, under, None, NOW, "k", dfs=lambda b: None)


def test_same_line_copies_the_pickem_row_and_the_65_percent_hold_reads_its_probability():
    base = board_rec(line_=24.5, grade="B+", units=1.0, p=0.66)
    s = _row(base, 24.5, hs_side(0.65), hs_side(0.35))["scout"]                   # exactly 65% (1 / 1.5385x): graded
    assert (s["side"], s["p_side"], s["grade"], s["units"]) == ("over", 0.66, "B+", 0.0) and not s.get("hold")
    r = _row(base, 24.5, hs_side(0.651), hs_side(0.349))                          # just above: cap-3's hold
    s = r["scout"]
    assert s["side"] is None and s["grade"] is None and s["units"] is None and s["hold"] == {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT}
    assert r["offer"]["slip"] is False and r["extra"]["graded"] == dp.VERSION and r["extra"]["price_chance"] is False
    assert abs(dp.own_implied("hotstreak", {"offer": {"over": hs_side(0.58)}}, "over") - 0.58) < 1e-4
    # a 1.0x side (p = 1) on Grader's side: held; the side Grader does NOT pick past the cap: nothing held
    assert _row(base, 24.5, hs_side(1.0), hs_side(0.2))["scout"]["grade"] is None
    assert _row(base, 24.5, hs_side(0.30), hs_side(0.80))["scout"]["grade"] == "B+"
    # a side HotStreak disables (1 / p < 1) or a suspended rung: not offered, so no letter and no stake
    s = _row(base, 24.5, hs_side(1.05), hs_side(0.2))["scout"]
    assert s["grade"] is None and s["units"] is None and s["offer_fact"]["kind"] == "side_not_offered"
    s = _row(base, 24.5, bp.hotstreak_side(0.55, True), bp.hotstreak_side(0.55, True))["scout"]
    assert s["grade"] is None and s["units"] is None


def test_other_line_nba_stays_ungraded_and_cs2_rereads_then_holds():
    base = board_rec(line_=24.5, grade="B+", units=1.0, p=0.66)
    s = _row(base, 25.5, hs_side(0.5), hs_side(0.5))["scout"]
    assert s["grade"] is None and s["side"] is None and s["units"] is None
    from tests.test_dfs_platforms_1209 import rec
    chance = {"side": "over", "p_side": 0.664, "p_over": 0.664, "p_under": 0.336, "p_push": 0.0}

    def row(o, u):
        return wb.derive("hotstreak", "HotStreak", "pickem", "cs2", [rec()], 36.5, hs_side(o), hs_side(u), None, NOW, "k",
                         read=lambda b, ln: (chance, None), dfs=lambda b: {"ua_cap": None})
    assert row(0.58, 0.62)["scout"]["grade"] == "B+"
    held = row(0.70, 0.40)["scout"]
    assert held["grade"] is None and held["hold"] == {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT}


def _offer(name="Jalen Brunson", team="NYK", main=24.5, ladder=((23.5, 0.66, 0.55), (24.5, 0.61, 0.6), (25.5, 0.55, 0.66)), now=None):
    from array import array
    lad = array("d")
    for r in ladder:
        lad.extend(r)
    mr = next(r for r in ladder if r[0] == main)
    return {"provider": "hotstreak", "book": "hotstreak", "sport": "nba", "raw_stat": "1", "stat": "points", "period": "game",
            "subject_id": "L1", "player": name, "player_norm": bp.norm(name), "team": team, "team_norm": bp.norm(team), "game_id": "G1",
            "line": main, "over": hs_side(mr[1]), "under": hs_side(mr[2]), "source_at": None, "observed_at": now or NOW,
            "event_teams": ["nyk", "phx"], "event_start": datetime(2026, 12, 9, 20, tzinfo=timezone.utc).timestamp(), "ladder": lad,
            "market_id": "1:1:0"}


def test_the_board_tab_shows_the_rung_at_the_board_line_else_the_default_line(monkeypatch):
    """build(): the Underdog / PrizePicks standard line when HotStreak's ladder lists it (same-line copy, letter and stake), else the
    app's default line (NBA: ungraded at another line). Counted in coverage; the shared state offer is never changed."""
    on(monkeypatch)
    ud = board_rec(line_=23.5, platform="underdog", grade="B", units=1.0, p=0.6, side="under")
    pp = board_rec(line_=25.5, platform="prizepicks", grade="A", units=2.0, p=0.7, side="under")
    other = board_rec(name="Mikal Bridges", line_=12.5, platform="prizepicks", grade="B", p=0.6)
    recs = [ud, pp, other]
    monkeypatch.setattr(wb, "records", lambda srv, sport: (recs, {"body": "x", "index": {}}))
    monkeypatch.setattr(wb, "reader", lambda srv, sport, s: None)
    o1, o2 = _offer(), _offer(name="Mikal Bridges", main=24.5)
    bp.state("hotstreak").update(at=NOW, offers=[o1, o2])
    st, doc = wb.build(None, "nba", "hotstreak", now=NOW + 1)
    assert st == 200 and doc["platforms"]["hotstreak"]["graded"] is True and doc["platforms"]["hotstreak"]["short"] == "HS"
    by = {r["player"]["name"]: r for r in doc["records"]}
    b = by["Jalen Brunson"]
    # Underdog first (_pick_base's order): its 23.5 is on the ladder -> that rung, Underdog's own read; 55% under = graded
    assert b["offer"]["line"] == 23.5 and b["extra"]["same_line_as"] == "Underdog"
    assert (b["scout"]["side"], b["scout"]["grade"], b["scout"]["units"]) == ("under", "B", 0.0)
    assert b["offer"]["over"]["payout"] == round(1 / 0.66, 4) and b["offer"]["under"]["payout"] == round(1 / 0.55, 4)
    m = by["Mikal Bridges"]                                                         # 12.5 not on its ladder: the default line
    assert m["offer"]["line"] == 24.5 and m["extra"]["same_line_as"] is None and m["scout"]["grade"] is None
    assert doc["coverage"]["ladder_board_line"] == 1 and doc["coverage"]["ladder_default_line"] == 1
    assert o1["line"] == 24.5 and "rung" not in o1 and o1["over"]["payout"] == round(1 / 0.61, 4)
    # PrizePicks' 25.5 alone: HotStreak prices Grader's side (under) at 66% there -> held
    recs[:] = [pp]
    wb.reset()
    st, doc = wb.build(None, "nba", "hotstreak", now=NOW + 1)
    (r,) = doc["records"]
    assert r["offer"]["line"] == 25.5 and r["scout"]["grade"] is None and r["scout"]["hold"]["label"] == wb.CAP_HOLD_LABEL


# ------------------------------------------------------------------------------------------------------------- server

def _cs2_offer(line_, over, under, now):
    from array import array
    return [{"provider": "hotstreak", "book": "hotstreak", "sport": "cs2", "raw_stat": "x", "stat": "kills", "period": "maps12",
             "subject_id": "7", "player": "vargo", "player_norm": "vargo", "team": "Halcyon", "team_norm": "halcyon", "game_id": "g",
             "line": line_, "over": hs_side(over), "under": hs_side(under), "source_at": None, "observed_at": now,
             "ladder": array("d", [line_, over, under])}]


def _cs2_on(monkeypatch):
    """The test server's board is CS2 only: let HotStreak list CS2 for these tests (match rule off, as Sleeper)."""
    p = cfg()
    monkeypatch.setitem(p, "sports", ["cs2", "nba", "nfl"])
    monkeypatch.setitem(p, "match", None)


def test_flags_off_is_the_base_branch_and_on_leaves_prizepicks_underdog_unchanged(env, monkeypatch):
    import card_books
    import server
    import workspace_api
    import workspace_market_edge as wme
    from tests.test_dfs_more_1209 import _member_bytes
    now = time.time()
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    off = _member_bytes(env)
    snap_off = workspace_api.snapshot(server)["body"]
    assert get(env, "book-board?sport=nba&book=hotstreak")[0] == 404
    monkeypatch.setenv("SCOUT_BOOK_HOTSTREAK", "1")                                 # one flag alone: still nothing
    assert _member_bytes(env) == off and bp.features() is None
    on(monkeypatch)
    _cs2_on(monkeypatch)
    ud = records(env)[("vargo", "underdog")]
    bp.state("hotstreak").update(at=now, offers=_cs2_offer(ud["offer"]["line"], 0.6, 0.6, now))
    got, end = _member_bytes(env), time.time() + 12
    while got["counts"] == off["counts"] and time.time() < end:       # the count joins once the card's own index is made, behind the board
        card_books.ready(server, "cs2")
        st, edge = wme.build(server, "cs2")
        got["counts"] = {k: p["n"] for k, p in edge["props"].items()}
    for route in ("board", "board?sport=cs2", "edge"):
        assert got[route] == off[route], route                                      # PrizePicks / Underdog bytes unchanged
    assert {got["counts"][k] - n for k, n in off["counts"].items()} - {0} == {1}    # ... but it counts as a book that lists the prop
    assert workspace_api.snapshot(server)["body"] == snap_off
    assert [x["id"] for x in json.loads(got["me"])["extra_books"]] == ["hotstreak"]
    server._RESULTS.clear()
    st, doc = get(env, "book-board?sport=cs2&book=hotstreak")
    assert st == 200 and doc["platforms"]["hotstreak"]["graded"] is True
    (v,) = doc["records"]
    assert v["offer"]["slip"] is False and v["extra"]["graded"] == dp.VERSION and v["extra"]["same_line_as"] == "Underdog"
    assert (v["scout"]["side"], v["scout"]["grade"], v["scout"]["units"]) == (ud["scout"]["side"], ud["scout"]["grade"], 0.0)
    assert '"hotstreak"' not in got["edge"]
    rec_ = next(r for r in json.loads(workspace_api.snapshot(server)["body"])["records"] if r["player"]["name"] == "vargo")
    assert not any(x["platform"] == "hotstreak" for x in wb.prop_lines(server, "cs2", rec_))
    st, gen = get(env, "generate?platform=underdog&type=standard&slips=4&picks=2&sports=cs2")
    assert st == 200 and "hotstreak" not in json.dumps(gen).lower()


def test_many_members_at_once_share_one_build(env, monkeypatch):
    import threading
    import server
    from concurrent.futures import ThreadPoolExecutor
    on(monkeypatch)
    _cs2_on(monkeypatch)
    now = time.time()
    bp.state("hotstreak").update(at=now, offers=_cs2_offer(38.5, 0.6, 0.6, now))
    server._RESULTS.clear()
    wb.reset()
    builds, lock, real = [0], threading.Lock(), wb.build

    def counted(srv, sport, pid):
        with lock:
            builds[0] += 1
        time.sleep(0.05)
        return real(srv, sport, pid)
    monkeypatch.setattr(wb, "build", counted)

    def member(i):
        return [get(env, "me")[0], get(env, "book-board?sport=cs2&book=hotstreak")[0]]
    with ThreadPoolExecutor(max_workers=60) as ex:
        out = list(ex.map(member, range(60)))
    assert all(r == [200, 200] for r in out) and builds[0] == 1, builds


# ------------------------------------------------------------------------------------------------------------- +EV / arbitrage

from tests.test_phase4_markets import fake  # noqa: E402,F401


def test_never_in_the_ev_feed_or_the_arbitrage_sheet(fake, monkeypatch):  # noqa: F811
    """board_only: HotStreak's multipliers carry its margin and stay on its own tab - never a +EV row or an arbitrage leg
    (workspace_markets.groups). Control: the same offer without board_only would be priced there, so this test can fail."""
    import workspace_markets as wm
    on(monkeypatch)
    monkeypatch.setitem(cfg(), "match", None)
    off = {"provider": "hotstreak", "sport": "nba", "stat": "points", "period": "game", "player": "Nba p1", "player_norm": "nbap1",
           "team": "A", "team_norm": "a", "line": 20.5, "subject_id": "1", "raw_stat": "1", "game_id": "g",
           "over": hs_side(1 / 2.6), "under": hs_side(1 / 1.2), "source_at": None, "observed_at": fake}
    bp.state("hotstreak").update(at=fake, offers=[off])
    s = wm.sheet(None, "nba", fake)
    assert not any(x["book"] == "hotstreak" for x in s["ev"])
    assert "hotstreak" not in json.dumps(s).lower()                          # no row, leg, flag or source names it
    monkeypatch.setitem(cfg(), "board_only", False)
    wb.reset()
    assert any(x["book"] == "hotstreak" for x in wm.sheet(None, "nba", fake)["ev"])
