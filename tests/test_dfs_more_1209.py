"""dfs-2 (owner 2026-12-09, "I need more DFS boards"): Splash and EPICK as their own pick'em board tabs, graded by dfs-1's rules
(same line = the PrizePicks / Underdog row's side, chance and letter only (0U on a separate entry); CS2 at another line = the CS2 re-read; other sports at
another line ungraded; a side the platform does not list = no letter) plus the 65% hold: Grader's side priced by the platform
itself above 65% (Splash: its published probability; EPICK: 1 / its exchange price after the fee) gets cap-3's hold - no side, letter or stake.
Each platform needs SCOUT_BOOK_<KEY> AND SCOUT_DFS_<KEY>; either off = the platform does not exist (base branch bytes). The rows
never reach a slip, the +EV / arbitrage sheets, the market-edge column or the Ask tab's other lines. No network: every feed is a
fake built from samples the 2026-12-09 probe saved (tests/fixtures/dfs_more_1209)."""
import copy
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import book_providers as bp
import dfs_platforms as dp
import workspace_books as wb
from tests.test_workspace_api import env, get, records  # noqa: F401

FX = Path(__file__).parent / "fixtures" / "dfs_more_1209"
NOW = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc).timestamp()          # before every sample game starts
NEW = ("SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH", "SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK")
FLAGS = NEW + ("SCOUT_BOOK_SLEEPER", "SCOUT_BOOK_DABBLE", "SCOUT_DFS_SLEEPER", "SCOUT_DFS_DABBLE", "SCOUT_BOOK_FANDUEL",
               "SCOUT_BOOK_BETRIVERS", "SCOUT_BOOK_ODDSAPI", "SCOUT_UNITS_ALL", "SCOUT_SIDE_FACTS", "SCOUT_MARKET_EDGE")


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


def all_on(monkeypatch, *names):
    for n in names or NEW:
        monkeypatch.setenv(n, "1")


# ------------------------------------------------------------------------------------------------------------- config

def test_both_boards_are_direct_pickem_providers_with_sourced_rules_and_board_only():
    shorts = [p.get("short") for p in bp.providers().values()] + [b.get("short") for b in bp.config()["blocked"].values()]
    assert len(shorts) == len(set(shorts))                                         # every 2-letter code unique
    for pid, flag, board in (("splash", "SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH"), ("epick", "SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK")):
        p = bp.providers()[pid]
        assert p["kind"] == "pickem" and p["source"] == "direct" and pid in bp.POLLERS and p["flag"] == flag and p["board_flag"] == board
        assert p["board_only"] is True and p["price_comparable"] is False and p["price_label"] and p["implied_chance"] in ("price", "inverse_price")
        assert set(p["sports"]) == {"nba", "nfl"} and p["match"]["event"] and dp.FLAG[pid] == board
        f = p["feed"]
        assert f["poll_s"] >= 120 and f["stale_after_s"] >= 900 and f["stale_after_s"] > f["poll_s"] and f["checked_at"] and f["checked_note"]
        assert f["max_offers"] > 0 and p["rules"]["sources"] and all(s["url"].startswith("https://") for s in p["rules"]["sources"])
    # the shared poller thread: neither board shrinks Sleeper's or Dabble's time budget
    for pid in ("sleeper", "dabble"):
        assert bp.poll_budget_s(bp.providers()[pid]["feed"]) == min(bp.providers()[pid]["feed"]["poll_s"], 300)


def test_each_platform_needs_both_flags_and_the_server_turns_them_on():
    import server
    assert not bp.enabled("splash") and not bp.enabled("epick") and bp.features() is None
    for a, b in (("SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH"), ("SCOUT_BOOK_EPICK", "SCOUT_DFS_EPICK")):
        assert a in server.DEFAULT_ON and b in server.DEFAULT_ON
    env_ = {"SCOUT_DFS_SPLASH": "0"}
    server.apply_default_flags(env_)
    assert env_["SCOUT_DFS_SPLASH"] == "0" and env_["SCOUT_BOOK_SPLASH"] == "1"     # Render "0" is the rollback
    import os
    os.environ["SCOUT_BOOK_SPLASH"] = "1"
    try:
        assert not bp.enabled("splash") and not dp.on("splash")                    # the board flag off: no platform
        os.environ["SCOUT_DFS_SPLASH"] = "1"
        assert bp.enabled("splash") and dp.on("splash") and not bp.enabled("epick")
        os.environ["SCOUT_BOOK_SPLASH"] = "0"
        assert not bp.enabled("splash")
    finally:
        os.environ.pop("SCOUT_BOOK_SPLASH", None)
        os.environ.pop("SCOUT_DFS_SPLASH", None)
    assert "SCOUT_DFS_SLEEPER" in server.DEFAULT_ON and "SCOUT_DFS_DABBLE" in server.DEFAULT_ON           # the base branch's own call, unchanged


def test_blocked_section_is_rechecked_today_with_exact_reasons():
    b = bp.config()["blocked"]
    assert {"betr", "parlayplay", "boom", "pick6", "thrive", "fliff", "thrillzz", "rebet", "chalkboard", "ownersbox",
            "vivid", "jockmkt", "1v1me", "sportsbattle",
            # books-on-1209: the sportsbooks / exchanges tried the same day (tests/test_books_on_1209.py)
            "thescore", "fanatics", "caesars", "betmgm", "bet365", "betfair", "novig", "prophetx", "sporttrade"} == set(b)
    for pid, x in b.items():
        assert x["label"] and x["status"] in ("blocked", "defunct", "no_board") and x["checked_at"].startswith("2026-12-09"), pid
        assert x["reason"] and x["evidence"] and x["endpoints"] and pid not in bp.providers() and pid not in bp.POLLERS, pid
    assert "hotstreak" not in b and "hotstreak" in bp.providers()           # hs-1: left "blocked" on the owner's partner attestation
    assert any(e["status"] == 401 for e in b["betr"]["endpoints"]) and any(e["status"] == 403 for e in b["parlayplay"]["endpoints"])
    assert any(e["status"] == 403 for e in b["pick6"]["endpoints"]) and any(e["status"] == 403 for e in b["thrive"]["endpoints"])
    rows = {r["id"]: r for r in bp.health(NOW)}
    assert rows["hotstreak"]["state"] == "off" and rows["splash"]["state"] == "off" and rows["epick"]["state"] == "off"


# ------------------------------------------------------------------------------------------------------------- Splash parse

def splash_stats():
    return bp.providers()["splash"]["stats"]


def test_parse_splash_reads_both_sides_as_its_own_chance_with_board_team_codes():
    offers, skipped = bp.parse_splash(load("splash_nba.json"), NOW, splash_stats(), {"nba": "nba"})
    by = {(o["player"], o["stat"]): o for o in offers}
    assert len(offers) == 10 and not skipped                                     # every card and related prop, all mapped
    t = by[("Trae Young", "assists")]
    assert t["line"] == 8.5 and t["over"] == {"offered": True, "payout": None, "price": 0.52} and t["under"]["price"] == 0.48
    assert t["team"] == "WAS" and t["team_norm"] == "was" and t["event_teams"] == ["ind", "was"]       # its own code = the board's
    assert t["event_start"] == 1796947200.0 and t["period"] == "game" and t["raw_stat"] == "assists"
    assert by[("Zion Williamson", "rebounds")]["team"] == "NOP" and by[("Michael Porter Jr.", "threes")]["team"] == "BKN"


def test_parse_splash_counts_unmapped_cut_short_and_started_and_never_reads_a_prop_twice():
    doc = load("splash_nfl.json")
    offers, skipped = bp.parse_splash(doc, NOW, splash_stats(), {"nfl": "nfl"})
    assert {o["stat"] for o in offers} == {"rec_yds", "rec", "pass_yds", "pass_cmp", "pass_td"}
    assert skipped["unmapped stat: nfl interceptions"] == 2 and skipped["unmapped stat: nfl longest_reception"] == 1
    assert skipped["unmapped stat: nfl anytime_touchdown"] == 1 and skipped["related props cut short by the feed"] == 3
    assert {o["team"] for o in offers} == {"NE", "MIN"}
    # NFL: Splash's own codes are not the board's (LA, JAC); the feed config reads market + name through the exact full-name table
    assert bp.providers()["splash"]["feed"]["team_by"] == {"nba": "alias", "nfl": "full_name"}
    rams = copy.deepcopy(doc)
    for t in rams["included"]["teams"]:
        if t["alias"] == "NE":
            t.update(alias="LA", market="Los Angeles", name="Rams")
        else:
            t.update(alias="JAC", market="Atlantis", name="Unknowns")             # not in the table: stays as it is, never guessed
    by_team = {o["team"] for o in bp.parse_splash(rams, NOW, splash_stats(), {"nfl": "nfl"}, None, {"nfl": "full_name"})[0]}
    assert by_team == {"LAR", "Atlantis Unknowns"}
    assert {o["team"] for o in bp.parse_splash(rams, NOW, splash_stats(), {"nfl": "nfl"})[0]} == {"LA", "JAC"}
    seen = set()
    first, _ = bp.parse_splash(doc, NOW, splash_stats(), {"nfl": "nfl"}, seen)
    again, _ = bp.parse_splash(doc, NOW, splash_stats(), {"nfl": "nfl"}, seen)
    assert first and again == []                                                  # a prop on two pages is read once
    late, sk = bp.parse_splash(doc, 1796951700.0, splash_stats(), {"nfl": "nfl"})
    assert late == [] and sk["not open before the game"] == 11                    # started: nothing
    other, sk = bp.parse_splash(load("splash_nba.json"), NOW, splash_stats(), {"nfl": "nfl"})
    assert other == [] and sk["league not on the board"] == 10


def test_parse_splash_one_side_listed_and_unreadable_sides():
    doc = load("splash_nba.json")
    card = doc["data"][0]
    card["related_props"] = []
    card["has_more_related"] = False
    doc["data"] = [card]
    card["pick_config"]["options"] = [o for o in card["pick_config"]["options"] if o["direction"] == "over"]
    (o,), _ = bp.parse_splash(copy.deepcopy(doc), NOW, splash_stats(), {"nba": "nba"})
    assert o["over"]["offered"] and o["under"] == {"offered": False, "payout": None, "price": None}
    card["pick_config"]["options"] = [{"direction": "over", "probability": 0.5}, {"direction": "over", "probability": 0.5}]
    assert bp.parse_splash(copy.deepcopy(doc), NOW, splash_stats(), {"nba": "nba"})[1] == {"sides unreadable": 1}
    card["pick_config"]["options"] = [{"direction": "over", "probability": 1.2}]
    assert bp.parse_splash(copy.deepcopy(doc), NOW, splash_stats(), {"nba": "nba"})[1] == {"no chance on either side": 1}


class SplashFake:
    def __init__(self):
        self.calls, self.err = [], None

    def __call__(self, url, etag=None, timeout=None, tries=None):
        self.calls.append(url)
        if self.err:
            raise self.err
        league = url.split("league=", 1)[1].split("&", 1)[0]
        offset = int(url.rsplit("offset=", 1)[1])
        doc = load(f"splash_{league}.json")
        doc["total"] = 6                                                          # 4 cards here, 2 more on page 2
        doc["data"] = doc["data"][:4] if offset == 0 else doc["data"][:2]       # page 2 repeats props: read once
        return 200, json.dumps(doc).encode(), None


def test_poll_splash_pages_every_league_inside_the_budget_and_caps(tmp_path, monkeypatch):
    all_on(monkeypatch)
    f, slept = SplashFake(), []
    st = bp.poll_splash(tmp_path, now=NOW, fetch=f, sleep=slept.append, clock=lambda: NOW)
    assert st["at"] == NOW and st["failures"] == 0 and len(f.calls) == 4 and len(slept) == 3
    assert all("api.splashsports.com/props-service/api/v1/props?league=" in u and "&limit=40&" in u for u in f.calls)
    assert [u.rsplit("offset=", 1)[1] for u in f.calls] == ["0", "4", "0", "4"]
    assert {o["sport"] for o in st["offers"]} == {"nba", "nfl"} and len(st["offers"]) == 10 + 7
    assert bp.offers("splash", "nba", NOW + 1) and bp.freshness(st, bp.providers()["splash"]["feed"], NOW + 1) == "ok"
    assert bp.poll_splash(tmp_path, now=NOW + 5, fetch=f, sleep=slept.append) is st and len(f.calls) == 4   # rate limit
    # a refusal: recorded, long wait, the last good lines stay until stale - never worked around
    f.err = bp.FetchError("HTTP 403", 403)
    st = bp.poll_splash(tmp_path, now=NOW + 200, fetch=f, sleep=slept.append, clock=lambda: NOW + 200)
    assert st["failures"] == 1 and st["last_status"] == 403 and st["backoff_until"] >= NOW + 200 + 21600 and len(st["offers"]) == 17
    assert {x["id"]: x for x in bp.health(NOW + 201)}["splash"]["state"] == "refused"
    assert bp.offers("splash", None, NOW + 901) == []                              # stale: hidden, never shown as current
    # the page cap and the row cap
    bp.reset()
    monkeypatch.setitem(bp.providers()["splash"]["feed"], "max_pages_per_league", 1)
    monkeypatch.setitem(bp.providers()["splash"]["feed"], "max_offers", 5)
    st = bp.poll_splash(tmp_path, now=NOW, fetch=SplashFake(), sleep=lambda s: None, clock=lambda: NOW)
    assert len(st["offers"]) == 5 and st["skipped"]["over the page cap: nba"] == 1 and st["skipped"]["over the row cap"] == 12


def test_poll_splash_stops_at_its_time_budget(tmp_path, monkeypatch):
    all_on(monkeypatch)
    t = [NOW]

    def clock():
        t[0] += 200
        return t[0]
    st = bp.poll_splash(tmp_path, now=NOW, fetch=SplashFake(), sleep=lambda s: None, clock=clock)
    assert st["failures"] == 1 and st["last_error"] == "time budget" and not st["at"]


# ------------------------------------------------------------------------------------------------------------- EPICK parse

def epick_parse(now=NOW):
    p = bp.providers()["epick"]
    return bp.parse_epick(load("epick_board.json"), now, p["stats"], p["feed"]["tournaments"])


def test_parse_epick_reads_nba_nfl_player_totals_by_exact_suffix_and_side_name():
    offers, skipped = epick_parse()
    by = {(o["player"], o["stat"]): o for o in offers}
    assert {o["sport"] for o in offers} == {"nba", "nfl"} and not any("Obradovic" in o["player"] for o in offers)   # tennis: never read
    h = by[("Tyrese Haliburton", "points")]
    # the price AFTER ProphetX's fee (priceFormatsAfterFee 1.4149; the pre-fee priceFormats.decimal is 1.4444)
    assert h["line"] == 15.5 and h["over"] == {"offered": True, "payout": None, "price": 1.4149} and h["under"]["price"] == 1.4149
    assert h["team"] == "" and h["event_teams"] == ["ind", "was"] and h["event_start"] == datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp()
    k = by[("Karl-Anthony Towns", "rebounds")]
    assert k["over"]["offered"] and k["under"] == {"offered": False, "payout": None, "price": None}   # one side listed
    assert by[("Jalen Brunson", "pra")]["line"] == 36.5 and by[("Jalen Brunson", "ra")]["line"] == 9.5
    d = by[("DeVonta Smith", "rec_yds")]
    assert d["line"] == 49.5 and d["over"]["price"] == 1.3425 and d["under"]["price"] == 2.37 and d["sport"] == "nfl"
    assert by[("Saquon Barkley", "rush_yds")]["under"]["price"] == 1.33
    # listed with no after-fee price on the board: still offered, no price (its letter is held, never "no number")
    assert by[("DeVonta Smith", "rec")]["over"] == {"offered": True, "payout": None, "price": None}
    assert skipped["no price on either side"] == 4 and skipped["unmapped stat: nfl player_to_score_first_touchdown"] == 2


def test_parse_epick_never_guesses_a_name_or_a_side():
    doc = load("epick_board.json")
    m = doc["markets"][1]["markets"][0]
    m["name"] = "Tyrese Haliburton Points Total"                                # not the exact suffix
    c = doc["markets"][1]["markets"][1]["marketContracts"][0]
    c["selections"] = [[dict(s, name="yes " + s["name"]) for s in side] for side in c["selections"]]   # side not named
    p = bp.providers()["epick"]
    offers, skipped = bp.parse_epick(doc, NOW, p["stats"], p["feed"]["tournaments"])
    assert skipped["player name not in the expected form"] == 1 and skipped["no price on either side"] == 5
    assert not any(o["player"] in ("Tyrese Haliburton Points Total",) for o in offers)
    late, sk = bp.parse_epick(load("epick_board.json"), datetime(2026, 12, 14, tzinfo=timezone.utc).timestamp(), p["stats"], p["feed"]["tournaments"])
    assert late == [] and sk["not open before the game"] > 0


def test_poll_epick_one_get_conditional_and_failures(tmp_path, monkeypatch):
    all_on(monkeypatch)
    calls = []
    body = (FX / "epick_board.json").read_bytes()

    def fetch(url, etag=None, timeout=None, tries=None):
        calls.append((url, etag))
        if etag:
            return 304, None, etag
        return 200, body, 'W/"e1"'
    st = bp.poll_epick(tmp_path, now=NOW, fetch=fetch, sleep=lambda s: None, clock=lambda: NOW)
    n = len(st["offers"])
    assert n == len(epick_parse()[0]) and calls == [("https://epick-services.prod.epickfantasy.com/prophetx/board", None)]
    st = bp.poll_epick(tmp_path, now=NOW + 300, fetch=fetch, sleep=lambda s: None)
    assert calls[-1][1] == 'W/"e1"' and st["not_modified"] == 1 and len(st["offers"]) == n and st["offers"][0]["observed_at"] == NOW + 300
    st = bp.poll_epick(tmp_path, now=NOW + 600, fetch=lambda *a, **k: (_ for _ in ()).throw(bp.FetchError("HTTP 503", 503)), sleep=lambda s: None)
    assert st["failures"] == 1 and len(st["offers"]) == n and bp.offers("epick", None, NOW + 600)    # last good read until stale
    assert bp.offers("epick", None, NOW + 300 + 1201) == []


def _ev(eid=1, t="NBA"):
    return {"eventId": eid, "tournamentName": t, "status": "not_started", "scheduled": "2026-12-11T00:00:00Z", "competitors": []}


# 200 answers that are not a readable page / board: a failure with backoff (never a raise, never a success with no lines)
SPLASH_BAD = [b"[]", b"null", b'"Forbidden"', b"{}", json.dumps({"data": "x"}).encode(),
              json.dumps({"data": [], "included": {"games": 5}}).encode(),
              json.dumps({"data": [], "included": {"teams": [{"id": [1]}]}}).encode()]
EPICK_BAD = [b"[]", b"null", b'"Forbidden"', b"{}", json.dumps({"markets": 5}).encode(),
             json.dumps({"markets": [], "sportEvents": 5}).encode()]
# 200 boards with a broken part: that part is counted and skipped, the rest read (never a raise)
SPLASH_PARTLY = [json.dumps({"data": [{"id": "a", "related_props": 5}], "total": 1}).encode()]
EPICK_PARTLY = [json.dumps({"markets": [{"eventId": 1, "markets": 5}], "sportEvents": [_ev()]}).encode(),
                json.dumps({"markets": [{"eventId": 1, "markets": []}], "sportEvents": [_ev([1])]}).encode(),
                json.dumps({"markets": [{"eventId": 1, "markets": []}], "sportEvents": [_ev(1, ["NBA"])]}).encode(),
                json.dumps({"markets": [{"eventId": [1], "markets": []}], "sportEvents": [_ev()]}).encode()]


@pytest.mark.parametrize("pid", ["splash", "epick"])
def test_a_bad_200_answer_backs_off_and_keeps_the_last_good_lines(tmp_path, monkeypatch, pid):
    """Review finding (2026-12-09): a 200 that is not a readable page raised out of the poller (AttributeError / TypeError), so
    on_failure never ran and the poller thread re-read the feed every 5 s (EPICK: ~9.5 MB per read). Now every such answer is a
    failure: failures counted, backoff set, the next tick makes no request, the last good lines stay until stale."""
    all_on(monkeypatch)
    poll = bp.poll_splash if pid == "splash" else bp.poll_epick
    good = (FX / "splash_nba.json").read_bytes() if pid == "splash" else (FX / "epick_board.json").read_bytes()
    feed = bp.providers()[pid]["feed"]
    for body in SPLASH_BAD if pid == "splash" else EPICK_BAD:
        bp.reset()
        calls = []

        def fetch(url, etag=None, timeout=None, tries=None, b=body):
            calls.append(url)
            return 200, b, 'W/"bad"'
        st = poll(tmp_path, now=NOW, fetch=fetch, sleep=lambda s: None, clock=lambda: NOW)
        assert st["failures"] == 1 and st["last_error"].startswith("unreadable answer") and not st["at"], body
        assert not bp.due(st, feed, NOW + 5) and st["next_at"] >= NOW + feed["poll_s"] and st["backoff_until"] > NOW, body
        n = len(calls)
        assert poll(tmp_path, now=NOW + 5, fetch=fetch, sleep=lambda s: None, clock=lambda: NOW + 5) is st and len(calls) == n
        if pid == "epick":
            assert st["etag"] is None, body                                       # an unread board's ETag is never kept
        # after a good read, a bad answer keeps the good lines until stale
        bp.reset()
        st = poll(tmp_path, now=NOW, fetch=lambda *a, **k: (200, good, 'W/"g"'), sleep=lambda s: None, clock=lambda: NOW)
        kept = len(st["offers"])
        assert kept and st["failures"] == 0
        st = poll(tmp_path, now=NOW + 400, fetch=fetch, sleep=lambda s: None, clock=lambda: NOW + 400)
        assert st["failures"] == 1 and len(st["offers"]) == kept and st["at"] == NOW and bp.offers(pid, None, NOW + 400), body
        if pid == "epick":
            assert st["etag"] == 'W/"g"', body
    for body in SPLASH_PARTLY if pid == "splash" else EPICK_PARTLY:
        bp.reset()
        st = poll(tmp_path, now=NOW, fetch=lambda *a, b=body, **k: (200, b, None), sleep=lambda s: None, clock=lambda: NOW)
        assert st["failures"] == 0 and st["at"] == NOW and st["offers"] == [] and st["skipped"], body
        assert not bp.due(st, feed, NOW + 5), body


def test_an_escaped_poller_error_still_backs_off():
    """The poller thread's backstop (poll_one): if a poller ever raises, the provider still backs off - never a re-read every tick."""
    def boom(data_dir):
        raise TypeError("x")
    bp.poll_one("epick", boom, None, now=NOW)
    st, feed = bp.state("epick"), bp.providers()["epick"]["feed"]
    assert st["failures"] == 1 and st["last_error"] == "TypeError" and not bp.due(st, feed, NOW + 5) and st["next_at"] >= NOW + feed["poll_s"]


# ------------------------------------------------------------------------------------------------------------- matching

def board_rec(name, team, start, line_=24.5, stat="points", platform="prizepicks", side="over", p=0.6, grade="B", units=0.5, teams=("WAS", "IND")):
    return {"sport": "nba", "key": f"nba.e.{name}.{stat}.{line_}.{platform}",
            "event": {"id": "e-" + start, "label": "x", "start_utc": start, "teams": list(teams)},
            "player": {"key": bp.norm(name), "name": name, "team": team},
            "market": {"stat": stat, "stat_label": stat, "period": "game", "period_label": "Game", "line_type": "standard"},
            "offer": {"platform": platform, "platform_label": platform.title(), "offer_id": "o-" + name, "line": line_,
                      "over": {"offered": True, "payout": 1.0}, "under": {"offered": True, "payout": 1.0}},
            "scout": {"side": side, "p_side": p, "p_over": p if side == "over" else 1 - p, "p_under": p if side == "under" else 1 - p,
                      "p_push": 0.0, "projection": 25.0, "grade": grade, "units": units, "units_model": units, "stake_reason": None,
                      "hold": None, "model_version": "M", "read_rev": "r", "validation": {"kind": "live"}},
            "history": {"l10": {"over": 6, "under": 4, "n": 10}}, "state": {"kind": "ok"}}


def test_epick_match_is_the_game_never_a_later_one_or_a_namesake():
    rule = bp.providers()["epick"]["match"]
    offers, _ = epick_parse()
    h = next(o for o in offers if o["player"] == "Tyrese Haliburton" and o["stat"] == "points")
    today = board_rec("Tyrese Haliburton", "IND", "2026-12-11T00:00:00+00:00", 15.5)
    assert wb.match(wb.subjects([today]), h, rule) == ([today], None)
    later = board_rec("Tyrese Haliburton", "IND", "2026-12-13T00:00:00+00:00", 15.5, teams=("IND", "BOS"))
    assert wb.match(wb.subjects([later]), h, rule) == (None, "another match")
    twin = board_rec("Tyrese Haliburton", "WAS", "2026-12-11T00:00:00+00:00", 15.5)
    assert wb.match(wb.subjects([today, twin]), h, rule) == (None, "two board players share this name")
    # a namesake on another team at the same kickoff never copies a read (a start alone never decides)
    other = board_rec("Tyrese Haliburton", "BOS", "2026-12-11T00:00:00+00:00", 15.5, teams=("BOS", "NYK"))
    assert wb.match(wb.subjects([other]), h, rule) == (None, "team not in this game")
    # Splash uses Dabble's rule: the board team and the board's game
    s = next(o for o in bp.parse_splash(load("splash_nba.json"), NOW, splash_stats(), {"nba": "nba"})[0] if o["player"] == "Trae Young" and o["stat"] == "points")
    ty = board_rec("Trae Young", "WAS", "2026-12-10T10:00:00+00:00", 16.5)
    srule = bp.providers()["splash"]["match"]
    # Splash's IND/WAS game starts Dec 11 at 00:00 UTC. Same clubs 14 hours earlier is not the fixture.
    assert wb.match(wb.subjects([ty]), s, srule) == (None, "another match")
    ty = board_rec("Trae Young", "WAS", "2026-12-11T00:00:00+00:00", 16.5)
    assert wb.match(wb.subjects([ty]), s, srule) == ([ty], None)
    assert wb.match(wb.subjects([dict(ty, player=dict(ty["player"], team="ATL"))]), s, srule) == (None, "team does not match")


# ------------------------------------------------------------------------------------------------------------- grading

def _row(base, pid, line_, over, under, sport="nba"):
    return wb.derive(pid, pid.title(), "pickem", sport, [base], line_, over, under, None, NOW, "k", dfs=lambda b: None)


def side(price):
    return {"offered": price is not None, "payout": None, "price": price}


def test_same_line_copies_the_pickem_row_and_the_65_percent_hold(monkeypatch):
    base = board_rec("Trae Young", "WAS", "2026-12-10T10:00:00+00:00", 16.5, grade="B+", units=1.0, p=0.66)
    r = _row(base, "splash", 16.5, side(0.65), side(0.35))                      # exactly 65%: graded
    s = r["scout"]
    assert (s["side"], s["p_side"], s["grade"], s["units"]) == ("over", 0.66, "B+", 0.0) and r["extra"]["graded"] == dp.VERSION
    assert not s.get("hold") and r["offer"]["slip"] is False
    r = _row(base, "splash", 16.5, side(0.651), side(0.349))                    # just above: cap-3's hold
    s = r["scout"]
    assert s["side"] is None and s["p_side"] is None and s["grade"] is None and s["units"] is None
    assert s["hold"] == {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT} and "units_model" not in s
    # the side Grader does NOT pick is over the cap: nothing held
    r = _row(base, "splash", 16.5, side(0.30), side(0.70))
    assert r["scout"]["grade"] == "B+" and r["scout"]["units"] == 0.0
    # EPICK: 1 / its decimal price; 1.4444 = 69% on Grader's side -> held; 1.60 = 62.5% -> graded
    assert _row(base, "epick", 16.5, side(1.4444), side(1.4444))["scout"]["grade"] is None
    assert _row(base, "epick", 16.5, side(1.60), side(2.5))["scout"]["grade"] == "B+"
    # a Lean (no letter) priced past the cap loses its stake too
    lean = board_rec("Trae Young", "WAS", "2026-12-10T10:00:00+00:00", 16.5, grade=None, units=0.5, p=0.53)
    s = _row(lean, "splash", 16.5, side(0.70), side(0.30))["scout"]
    assert s["units"] is None and s["side"] is None


def test_other_line_nba_stays_ungraded_and_an_unlisted_side_gets_no_letter():
    base = board_rec("Trae Young", "WAS", "2026-12-10T10:00:00+00:00", 16.5, grade="B+", units=1.0, p=0.66)
    s = _row(base, "splash", 17.5, side(0.5), side(0.5))["scout"]
    assert s["grade"] is None and s["side"] is None and s["units"] is None
    s = _row(base, "epick", 16.5, side(None), side(1.9))["scout"]                # Grader's Over not listed on EPICK
    assert s["grade"] is None and s["units"] is None and s["offer_fact"]["kind"] == "side_not_offered"


def test_cs2_other_line_uses_the_dfs1_reread_then_the_hold():
    from tests.test_dfs_platforms_1209 import rec
    chance = {"side": "over", "p_side": 0.664, "p_over": 0.664, "p_under": 0.336, "p_push": 0.0}

    def row(o, u):
        return wb.derive("splash", "Splash", "pickem", "cs2", [rec()], 36.5, side(o), side(u), None, NOW, "k",
                         read=lambda b, ln: (chance, None), dfs=lambda b: {"ua_cap": None})
    assert row(0.55, 0.45)["scout"]["grade"] == "B+"
    held = row(0.70, 0.30)["scout"]
    assert held["grade"] is None and held["hold"] == {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT}


def test_one_price_hold_for_every_platform_sleeper_and_dabble_as_the_base_branch():
    """dfs-2 adds no hold of its own: Splash / EPICK go through dfs-1's price_held (own_implied reads "implied_chance");
    Sleeper / Dabble read their payout / price exactly as on the base branch (1 / 1.35 = 74% held, 1 / 1.60 = 62.5% graded)."""
    base = board_rec("Trae Young", "WAS", "2026-12-10T10:00:00+00:00", 16.5, grade="A", units=1.0, p=0.72)
    sl = _row(base, "sleeper", 16.5, {"offered": True, "payout": 1.35, "price": None}, {"offered": True, "payout": 2.53, "price": None})
    db = _row(base, "dabble", 16.5, {"offered": True, "payout": None, "price": 1.60}, {"offered": True, "payout": None, "price": 2.5})
    assert sl["scout"]["grade"] is None and sl["scout"]["hold"] == {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT}
    assert db["scout"]["grade"] == "A" and db["scout"]["units"] == 0.0
    assert abs(dp.own_implied("sleeper", sl, "over") - 1 / 1.35) < 1e-9 and abs(dp.own_implied("dabble", db, "over") - 0.625) < 1e-9
    sp = {"offer": {"over": side(0.61), "under": side(0.39)}}
    ep = {"offer": {"over": side(1.6), "under": side(2.5)}}
    assert dp.own_implied("splash", sp, "over") == 0.61 and dp.own_implied("epick", ep, "over") == 0.625
    assert dp.own_implied("splash", {"offer": {"over": side(1.2)}}, "over") is None          # not a probability: never a hold
    assert dp.own_implied("epick", {"offer": {"over": side(0.9)}}, "over") is None           # not a decimal price
    assert dp.own_implied("splash", {"offer": {"over": side(None)}}, "over") is None


@pytest.mark.parametrize("sides_rule", [True, False])
def test_epick_hold_reads_the_price_after_the_fee(monkeypatch, sides_rule):
    """Review finding (2026-12-09): the hold read EPICK's price BEFORE ProphetX's fee, so a side paying past 65% after the fee kept
    its letter (Brunson P+R over 29.5: 1.5495 = 64.5% before, 1.5181 = 65.9% after; Taylor receiving yards over 14.5: 1.5435 =
    64.8% before, 1.5128 = 66.1% after). Both are held now; 1.6993 (58.8%) keeps its letter; a side the board lists with no
    after-fee price is held too, whether or not the os-3 side rule is on (its pre-fee price is only a lower bound)."""
    import offer_sides
    monkeypatch.setattr(offer_sides, "enabled", lambda: sides_rule)
    by = {(o["player"], o["stat"], o["line"]): o for o in epick_parse()[0]}

    def row(name, stat, line_):
        o = by[(name, stat, line_)]
        base = board_rec(name, "NYK", "2026-12-11T00:00:00+00:00", line_, stat=stat, grade="B", units=1.0, p=0.6)
        return _row(base, "epick", line_, o["over"], o["under"])
    for name, stat, line_ in (("Jalen Brunson", "pr", 29.5), ("Jonathan Taylor", "rec_yds", 14.5), ("DeVonta Smith", "rec", 2.5)):
        s = row(name, stat, line_)["scout"]
        assert s["grade"] is None and s["units"] is None and s["side"] is None, (name, s)
        assert s["hold"] == {"label": wb.CAP_HOLD_LABEL, "reason": wb.CAP_TEXT}, name
    assert by[("Jalen Brunson", "pr", 29.5)]["over"]["price"] == 1.5181 and by[("Jonathan Taylor", "rec_yds", 14.5)]["over"]["price"] == 1.5128
    s = row("Karl-Anthony Towns", "points", 19.5)["scout"]                       # 1 / 1.6993 = 58.8%: graded
    assert (s["side"], s["grade"], s["units"]) == ("over", "B", 0.0) and not s.get("hold")
    # Splash: a side with no number still keeps its letter (unchanged); EPICK: listed with no after-fee price = held
    assert dp.price_held("splash", {"offer": {"over": {"offered": True, "payout": None, "price": None}}, "scout": {"side": "over"}}) is False
    assert dp.price_held("epick", {"offer": {"over": {"offered": True, "payout": None, "price": None}}, "scout": {"side": "over"}}) is True
    assert dp.price_held("epick", {"offer": {"over": {"offered": False, "payout": None, "price": None}}, "scout": {"side": "over"}}) is False
    assert dp.price_held("epick", {"offer": {"over": side(1.6)}, "scout": {"side": None}}) is False


# ------------------------------------------------------------------------------------------------------------- HTTP

def _cs2_offer(pid, line_, over, under, now):
    return [{"provider": pid, "book": pid, "sport": "cs2", "raw_stat": "kills", "stat": "kills", "period": "maps12", "subject_id": "7",
             "player": "vargo", "player_norm": "vargo", "team": "Halcyon", "team_norm": "halcyon", "game_id": "g", "line": line_,
             "over": side(over), "under": side(under), "source_at": None, "observed_at": now}]


def _cs2_on(monkeypatch, pid):
    """The test server's board is CS2 only: let the platform list CS2 for these tests (match rule off, as Sleeper)."""
    p = bp.providers()[pid]
    monkeypatch.setitem(p, "sports", ["cs2", "nba", "nfl"])
    monkeypatch.setitem(p, "match", None)


def _member_bytes(env):
    """The PrizePicks / Underdog board records (both routes), /me's features and the CS2 market-edge doc (minus its build time)."""
    import server
    import workspace_market_edge as wme
    server._RESULTS.clear()
    wb.reset()
    out = {}
    for route in ("board", "board?sport=cs2"):
        st, doc = get(env, route)
        assert st == 200, route
        out[route] = json.dumps(doc["records"], sort_keys=True, default=str)
    st, doc = get(env, "me")
    assert st == 200
    out["me"] = json.dumps(doc["features"], sort_keys=True, default=str)
    # The price panel reads a ready card index without waiting. We just reset
    # that index, so finish the normal first card read for each flag combination.
    import card_books
    assert card_books.index(server, "cs2")
    st, edge = wme.build(server, "cs2")
    assert st == 200
    edge.pop("as_of", None)
    out["counts"] = {k: p.pop("n") for k, p in edge["props"].items()}         # bl-1222: "N books" counts every app that lists the prop
    out["edge"] = json.dumps(edge, sort_keys=True, default=str)
    return out


def test_flags_off_is_the_base_branch_and_flags_on_leave_prizepicks_underdog_unchanged(env, monkeypatch):
    import server
    import workspace_api
    now = time.time()
    monkeypatch.setenv("SCOUT_MARKET_EDGE", "1")
    off = _member_bytes(env)
    snap_off = workspace_api.snapshot(server)["body"]
    for pid in ("splash", "epick"):
        assert get(env, f"book-board?sport=nba&book={pid}")[0] == 404
    # either flag alone: still nothing
    monkeypatch.setenv("SCOUT_BOOK_SPLASH", "1")
    monkeypatch.setenv("SCOUT_DFS_EPICK", "1")
    assert _member_bytes(env) == off and bp.features() is None
    # everything on, with a live-looking feed on both platforms
    all_on(monkeypatch)
    for pid in ("splash", "epick"):
        _cs2_on(monkeypatch, pid)
    bp.state("splash").update(at=now, offers=_cs2_offer("splash", 38.5, 0.52, 0.48, now))
    bp.state("epick").update(at=now, offers=_cs2_offer("epick", 38.5, 1.9, 1.9, now))
    on = _member_bytes(env)
    for route in ("board", "board?sport=cs2", "edge"):
        assert on[route] == off[route], route                                     # PrizePicks / Underdog bytes unchanged
    assert {on["counts"][k] - n for k, n in off["counts"].items()} - {0} == {2}   # ... but both apps count as books that list it
    assert workspace_api.snapshot(server)["body"] == snap_off
    assert [x["id"] for x in json.loads(on["me"])["extra_books"]] == ["splash", "epick"]
    # their own tabs: graded rows, never on a slip; the market-edge column and the Ask tab's other lines never list them
    rec_ = records(env)
    ud = rec_[("vargo", "underdog")]["scout"]
    for pid in ("splash", "epick"):
        server._RESULTS.clear()
        st, doc = get(env, f"book-board?sport=cs2&book={pid}")
        assert st == 200 and doc["platforms"][pid]["graded"] is True and doc["platforms"][pid]["short"] in ("SP", "EP")
        v = doc["records"][0]
        assert v["offer"]["slip"] is False and v["extra"]["graded"] == dp.VERSION
        assert (v["scout"]["side"], v["scout"]["grade"], v["scout"]["units"]) == (ud["side"], ud["grade"], 0.0)
        # Splash publishes a chance per side (shown 52.0%), EPICK a price (shown 1.90): the hub formats by price_chance
        assert v["extra"]["price_chance"] is (pid == "splash") and doc["platforms"][pid]["price_chance"] is (pid == "splash")
    assert '"splash"' not in on["edge"] and '"epick"' not in on["edge"]          # ("prizepicks" contains 'epick')
    board_rec_ = next(r for r in json.loads(workspace_api.snapshot(server)["body"])["records"] if r["player"]["name"] == "vargo")
    assert not any(x["platform"] in ("splash", "epick") for x in wb.prop_lines(server, "cs2", board_rec_))
    st, doc = get(env, "generate?platform=underdog&type=standard&slips=4&picks=2&sports=cs2")
    assert st == 200 and '"splash' not in json.dumps(doc).lower() and '"epick' not in json.dumps(doc).lower()


def test_a_held_side_on_the_board_tab_and_its_card(env, monkeypatch):
    import server
    all_on(monkeypatch, "SCOUT_BOOK_SPLASH", "SCOUT_DFS_SPLASH")
    _cs2_on(monkeypatch, "splash")
    now = time.time()
    ud = records(env)[("vargo", "underdog")]["scout"]
    hi = 0.70 if ud["side"] == "over" else 0.30
    bp.state("splash").update(at=now, offers=_cs2_offer("splash", 38.5, hi, round(1 - hi, 2), now))
    server._RESULTS.clear()
    st, doc = get(env, "book-board?sport=cs2&book=splash")
    v = doc["records"][0]
    assert v["scout"]["grade"] is None and v["scout"]["units"] is None and v["scout"]["side"] is None and v["scout"]["hold"]
    st, card = get(env, f"line?sport=cs2&book=splash&id={v['offer']['offer_id']}")
    assert st == 200 and card["record"]["scout"]["grade"] is None
    assert [b for b in card["books"] if b["platform"] == "splash"][0]["grade"] is None


def test_many_members_at_once_share_one_build_per_platform_board(env, monkeypatch):
    """The load700 sequence's dfs-2 part at small N (load700 itself runs in CI with both platforms ON and fed): members opening
    /me (the hub's line counts) and the Splash / EPICK board tabs at once get 200s from one shared build per (sport, platform)."""
    import threading
    import server
    from concurrent.futures import ThreadPoolExecutor
    all_on(monkeypatch)
    now = time.time()
    for pid in ("splash", "epick"):
        _cs2_on(monkeypatch, pid)
    bp.state("splash").update(at=now, offers=_cs2_offer("splash", 38.5, 0.52, 0.48, now))
    bp.state("epick").update(at=now, offers=_cs2_offer("epick", 38.5, 1.9, 1.9, now))
    server._RESULTS.clear()
    wb.reset()
    builds, lock, real = {}, threading.Lock(), wb.build

    def counted(srv, sport, pid):
        with lock:
            builds[(sport, pid)] = builds.get((sport, pid), 0) + 1
        time.sleep(0.05)                                                           # widen the window where members overlap
        return real(srv, sport, pid)
    monkeypatch.setattr(wb, "build", counted)

    def member(i):
        pid = ("splash", "epick")[i % 2]
        return [get(env, "me")[0], get(env, f"book-board?sport=cs2&book={pid}")]
    with ThreadPoolExecutor(max_workers=60) as ex:
        out = list(ex.map(member, range(60)))
    assert all(r[0] == 200 and r[1][0] == 200 for r in out)
    for pid in ("splash", "epick"):
        assert builds[("cs2", pid)] == 1, builds
        docs = [r[1][1] for i, r in enumerate(out) if i % 2 == ("splash", "epick").index(pid)]
        assert all(d["platforms"][pid]["graded"] is True and d["records"][0]["offer"]["slip"] is False for d in docs)


def test_epick_withdrawal_retires_quotes_until_new_board(tmp_path, monkeypatch):
    all_on(monkeypatch)
    good = (FX / "epick_board.json").read_bytes()

    def read(*a, **kw):
        return 200, good, "v1"

    def gone(*a, **kw):
        raise bp.FetchError("HTTP 410", 410)

    st = bp.poll_epick(tmp_path, now=NOW, fetch=read)
    assert st["offers"]
    st["extra_rows"] = {"nhl": [1]}
    bp.poll_epick(tmp_path, now=NOW + 301, fetch=gone)
    assert not st["offers"] and not st["extra_rows"] and not st["etag"]
    assert "epick" not in {r["id"] for r in bp.features()}
    assert st["next_at"] >= NOW + 301 + 86400
    bp.poll_epick(tmp_path, now=st["next_at"], fetch=read)
    assert st["offers"] and "epick" in {r["id"] for r in bp.features()}
