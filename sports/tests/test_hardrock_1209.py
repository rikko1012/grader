"""more-books-1209: Hard Rock Bet's own public sportsbook API (sports/books/hardrock.py), default OFF (again since
hardrock-1210: books-on-1209 had turned it on, and the API answered the Render service HTTP 403 on every read).

Real answer: fixtures/new_books/hardrock-nfl.json (one NFL game page + the price ladder, read 2026-12-09, markets trimmed).
Flag off = the provider, book, route and source tables are exactly main's; collecting is SPORTS_HARDROCK=1, counting it in
the board's market chance is a separate SPORTS_HARDROCK_COUNT=1."""
import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sports import config, market_view, net
from sports.books import SOURCES, bridge
from sports.books import hardrock as hr
from sports.contracts import SideQuote
from sports.tests import helpers as h

F = json.loads((Path(__file__).parent / "fixtures" / "new_books" / "hardrock-nfl.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 9, 18, tzinfo=timezone.utc)
LAD = hr.ladder(F["ladder"])
ROOT = Path(__file__).resolve().parents[2]


def game():
    return copy.deepcopy(F["page"]["data"]["betSync"]["events"]["data"][0])


def parse(e=None, unmapped=None):
    e = e or game()
    ev = hr.event_of(e, "nfl", NOW)
    return ev, hr.parse_props(e, ev, "nfl", LAD, unmapped)


def test_real_page_prices_from_the_ladder_exact_lines_both_sides_inside_the_band():
    un = []
    ev, rows = parse(unmapped=un)
    assert ev.home == "Patriots" and ev.away == "Vikings" and ev.start == "2026-12-11T01:15:00Z"
    assert rows and {r["market"] for r in rows} == {"pass_yds", "rec_yds", "rec", "pass_td"}
    assert all(r["book"] == r["provider"] == "hardrockbet" and r["jurisdiction"] == "oh" and r["period"] == "game"
               for r in rows)
    pairs = {}
    for r in rows:
        pairs.setdefault((r["player"], r["market"], r["line"]), {})[r["side"]] = r["price_decimal"]
    assert all(set(p) == {"over", "under"} for p in pairs.values())                 # no one-sided rung stored
    for p in pairs.values():
        po = (1 / p["over"]) / (1 / p["over"] + 1 / p["under"])
        assert hr.BAND[0] <= po <= hr.BAND[1]
    # every price is a ladder price of that selection (rootIdx), never computed
    sel = {s["id"]: LAD[s["rootIdx"]] for m in game()["markets"] for s in m["selection"] if s.get("rootIdx") in LAD}
    assert all(r["price_decimal"] == pytest.approx(sel[r["provider_selection_id"]], abs=1e-5) for r in rows)
    # several lines in one market = no main-line marker: alternates, never an invented main line
    assert {r["market_type"] for r in rows} == {"alternate"}
    # "Interceptions" (thrown or caught is not said) is listed for review, never mapped; halves / spreads are not read
    assert any("PROPINTMULTILINE" in u for u in un) and not any(r["market"] == "pass_int" for r in rows)
    assert not any("1st Half" in r["stat_label"] for r in rows)
    jj = sorted(line for (pl, mk, line) in pairs if pl == "Justin Jefferson" and mk == "rec_yds")
    assert jj and all(line % 1 == 0.5 for line in jj)


@pytest.mark.parametrize("change", ["live", "outright", "other_comp", "started", "not_vs", "other_sport"])
def test_game_guards(change):
    e = game()
    if change == "live":
        e["inplay"] = True
    if change == "outright":
        e["outright"] = True
    if change == "other_comp":
        e["compId"] = "1"
    if change == "started":
        e["eventTime"] = NOW.timestamp() * 1000 - 1
    if change == "not_vs":
        e["name"] = "Patriots @ Vikings"
    if change == "other_sport":
        e["sport"] = "BASKETBALL"
    assert hr.event_of(e, "nfl", NOW) is None


@pytest.mark.parametrize("change", ["closed", "hidden_market", "hidden_sel", "no_ladder", "suffix", "duplicate"])
def test_market_guards(change):
    e = game()
    m = next(x for x in e["markets"] if x["name"] == "Justin Jefferson - Receiving Yards")
    if change == "closed":
        m["state"] = "CLOSED"
    if change == "hidden_market":
        m["displayed"] = False
    if change == "hidden_sel":
        for s in m["selection"]:
            s["displayed"] = False
    if change == "no_ladder":
        for s in m["selection"]:
            s["rootIdx"] = 10 ** 6
    if change == "suffix":
        m["name"] = "Justin Jefferson - Receiving Yards (1st Half)"
    if change == "duplicate":
        m["selection"] = m["selection"] + [dict(s, id=s["id"] + "x") for s in m["selection"]]
    _, rows = parse(e)
    assert rows and not [r for r in rows if r["player"] == "Justin Jefferson"], change


def test_suspended_market_is_stored_suspended_and_one_line_market_is_standard():
    e = game()
    m = next(x for x in e["markets"] if x["name"] == "Jordan Addison - Receptions")
    m["state"] = "SUSPENDED"
    _, rows = parse(e)
    assert {r["status"] for r in rows if r["player"] == "Jordan Addison"} == {"suspended"}
    e = game()
    m = next(x for x in e["markets"] if x["name"] == "Jordan Addison - Receptions")
    m["selection"] = [s for s in m["selection"] if s["name"] in ("Over 3.5", "Under 3.5")]   # 2.30 / 1.59: in the band
    _, rows = parse(e)
    ja = [r for r in rows if r["player"] == "Jordan Addison"]
    assert len(ja) == 2 and {r["market_type"] for r in ja} == {"standard"} and {r["line"] for r in ja} == {3.5}


def test_bridge_stores_its_lines_as_ladder_rungs_under_its_own_platform():
    _, rows = parse()
    b = bridge.to_offers(rows, config.league("nfl"), "espn:1", "2026-12-09T18:00:00Z")
    assert b.records and {r.platform for r in b.records} == {"hardrockbet"}
    assert {r.variant for r in b.records} == {"ladder_rung"}
    assert all(r.side("over").offered and r.side("under").offered for r in b.records)


class _R:
    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def _pages(*games, count=None):
    out = []
    for g in games:
        out.append({"data": {"betSync": {"events": {"count": len(games) if count is None else count, "data": [g]}}}})
    return out


def test_league_read_pages_one_game_at_a_time_and_never_reads_a_game_twice(monkeypatch):
    g1, g2 = game(), game()
    g2["id"], g2["name"] = "222", "Commanders vs Texans"
    pages = _pages(g1, g1, g2, count=3)                              # the listing shifted: game 1 twice
    calls = []

    def get(url, params=None, **kw):
        calls.append((url, dict(params or {}), kw))
        if url.endswith(hr.LADDER_PATH):
            return _R(F["ladder"])
        return _R(pages[params["offset"]])
    monkeypatch.setattr(net, "get", get)
    out = list(hr.HardRock().read_batches(None, config.league("nfl"), NOW))
    games = [b.events[0].provider_event_id for b in out if b.events]
    assert games == [g1["id"], "222"] and all(b.error is None for b in out)
    assert all(kw["tries"] == 1 and kw["max_bytes"] == hr.MAX_BYTES for _, _, kw in calls)
    assert [p.get("offset") for u, p, _ in calls if u.endswith(hr.EVENTS_PATH)] == [0, 1, 2]
    assert all(p.get("segment") == "oh" and p.get("compIds") == hr.COMP["nfl"] for u, p, _ in calls
               if u.endswith(hr.EVENTS_PATH))
    assert sum(b.requests for b in out) == 4


@pytest.mark.parametrize("fail", ["ladder_403", "ladder_shape", "page_shape"])
def test_a_failed_read_fails_the_league_read_with_no_game(monkeypatch, fail):
    def get(url, params=None, **kw):
        if url.endswith(hr.LADDER_PATH):
            if fail == "ladder_403":
                raise net.HttpError(403, url, "refused")
            return _R({"nope": 1} if fail == "ladder_shape" else F["ladder"])
        return _R({"data": {}})
    monkeypatch.setattr(net, "get", get)
    out = list(hr.HardRock().read_batches(None, config.league("nfl"), NOW))
    assert len(out) == 1 and out[0].error and not out[0].events and not out[0].offers
    assert out[0].blocked is (fail == "ladder_403")


def test_flag_off_tables_are_mains_and_flag_on_registers_the_book():
    code = ("import json; from sports.books import providers as p, SOURCES as S; from sports import market_view as m;"
            "print(json.dumps([sorted(p.PROVIDERS), list(p.BOOKS), sorted(p.ROUTES), sorted(S), list(m.display_books())]))")
    def run(**extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("SPORTS_HARDROCK")}
        env.update(extra, PYTHONPATH=str(ROOT))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120)
        assert r.returncode == 0, r.stderr[-2000:]
        return json.loads(r.stdout.strip().splitlines()[-1])
    off = run(SPORTS_HARDROCK="0")                                  # the rollback: main's tables exactly
    assert all("hardrockbet" not in x for x in off)
    assert off[1] == ["draftkings", "fanduel", "betmgm", "caesars", "betrivers", "bovada", "unibet_au", "pointsbet_au"]
    assert off[4] == ["bovada"]
    on = run(SPORTS_HARDROCK="1")
    assert "hardrockbet" in on[0] and on[1][-1] == "hardrockbet" and "hardrockbet" in on[2] and "hardrockbet" in on[3]
    assert on[4] == ["bovada"]                                       # collected and shown, not counted
    assert run() == off                                              # hardrock-1210: unset = OFF again (HTTP 403 on Render)
    assert run(SPORTS_HARDROCK="") == off and run(SPORTS_HARDROCK="true") == off
    assert run(SPORTS_HARDROCK="1", SPORTS_HARDROCK_COUNT="1")[4] == ["bovada", "hardrockbet"]
    assert run(SPORTS_HARDROCK_COUNT="1") == off[:4] + [["bovada", "hardrockbet"]]      # unset: nothing collected to count
    assert run(SPORTS_HARDROCK="0", SPORTS_HARDROCK_COUNT="1") == off[:4] + [["bovada", "hardrockbet"]]   # no row to count


def test_one_reader_of_the_flag_default_off():
    """hardrock-1210: default OFF again (the books-on-1209 default never collected a line - HTTP 403 to Render); only "1"."""
    from sports.books import hardrock_on
    assert hardrock_on({}) is False and hardrock_on({"SPORTS_HARDROCK": ""}) is False
    assert hardrock_on({"SPORTS_HARDROCK": "1"}) is True and hardrock_on({"SPORTS_HARDROCK": " 1 "}) is True
    assert hardrock_on({"SPORTS_HARDROCK": "0"}) is False and hardrock_on({"SPORTS_HARDROCK": "yes"}) is False
    assert hr.enabled({}) is False and hr.enabled({"SPORTS_HARDROCK": "1"}) is True
    assert hr.HardRock().configured()[0] is hr.enabled()


def _book(platform, oid, line=20.5, over=1.80, under=2.05, variant="main"):
    sides = (SideQuote("over", True, "decimal", price=over), SideQuote("under", True, "decimal", price=under))
    return h.offer(platform=platform, oid=oid, line=line, variant=variant, sides=sides, observed_at=h.T0)


def test_market_chance_counts_it_only_with_its_own_switch(monkeypatch):
    pp = h.offer()
    fd = _book("fanduel", "fd:1")
    hrq = _book("hardrockbet", "hr:1", over=2.0, under=1.80, variant="ladder_rung")
    its = [(f"rid:{o.platform}:{o.offer_id}", o, {"last_seen_at": o.observed_at}) for o in (pp, fd, hrq)]
    now = "2026-10-23T20:05:00Z"

    def view():
        mv = market_view.row_view([(its[0][0], pp)], its, h.event(), now, "nba", 0.0)
        return {b["p"]: b for b in mv["bk"]}, mv["c"]
    monkeypatch.delenv("SPORTS_HARDROCK_COUNT", raising=False)
    monkeypatch.delitem(SOURCES, "hardrockbet", raising=False)
    by, c = view()                                                  # collected without the flag: unknown source
    assert not by["hardrockbet"]["in"] and c["used"] == ["fanduel"]
    monkeypatch.setitem(SOURCES, "hardrockbet", {"key_env": None, "verified": True, "consensus": False})
    by, c = view()                                                  # SPORTS_HARDROCK=1: shown with its reason
    assert not by["hardrockbet"]["in"] and by["hardrockbet"]["why"] and c["used"] == ["fanduel"]
    monkeypatch.setenv("SPORTS_HARDROCK_COUNT", "1")
    by, c = view()
    assert by["hardrockbet"]["in"] and c["used"] == ["fanduel", "hardrockbet"]


def test_exact_line_book_evidence_never_reads_its_rungs():
    from sports import board_view
    assert board_view.family_of("hardrockbet") == "hardrockbet" != board_view.family_of("betrivers")
    target = {"platform": "prizepicks", "line": 20.5, "record_id": "t"}
    q = {"platform": "hardrockbet", "line": 20.5, "variant": "ladder_rung", "availability": "open", "record_id": "x",
         "sides": [{"side": "over", "offered": True, "price_format": "decimal", "price": 2.0},
                   {"side": "under", "offered": True, "price_format": "decimal", "price": 1.8}],
         "last_seen_at": "2026-12-09T17:59:00Z"}
    assert board_view.exact_line_books(target, [q], "2026-12-09T18:00:00Z", "nfl") == {"excl": "no_exact_line_price"}


def test_many_rungs_only_the_exact_line_rung_is_counted(monkeypatch):
    monkeypatch.setitem(SOURCES, "hardrockbet", {"key_env": None, "verified": True, "consensus": False})
    monkeypatch.setenv("SPORTS_HARDROCK_COUNT", "1")
    fd = _book("fanduel", "fd:1")
    rungs = [_book("hardrockbet", f"hr:{x}", line=x, over=o, under=u, variant="ladder_rung")
             for x, o, u in ((19.5, 1.70, 2.15), (20.5, 1.95, 1.87), (21.5, 2.20, 1.68))]
    now = "2026-10-23T20:05:00Z"

    def view(line):
        pp = h.offer(line=line)
        its = [(f"rid:{o.platform}:{o.offer_id}", o, {"last_seen_at": o.observed_at}) for o in (pp, fd, *rungs)]
        mv = market_view.row_view([(its[0][0], pp)], its, h.event(), now, "nba", 0.0)
        return {b["p"]: b for b in mv["bk"]}, mv["c"]
    by, c = view(20.5)                                              # the 20.5 rung, its own pair's chance
    assert by["hardrockbet"]["l"] == 20.5 and by["hardrockbet"]["in"] and c["used"] == ["fanduel", "hardrockbet"]
    assert by["hardrockbet"]["c"] == pytest.approx((1 / 1.95) / (1 / 1.95 + 1 / 1.87), abs=1e-4)
    by, c = view(20.0)                                              # no rung at 20.0: shown, never moved and counted
    assert not by["hardrockbet"]["in"] and by["hardrockbet"]["why"] == "no price at this exact line"
    assert c["used"] == ["fanduel"] and by["fanduel"]["in"]       # other books keep the mc-1 rule


def test_books_verify_never_reads_a_league_the_provider_does_not_read(monkeypatch, tmp_path):
    from sports.books import providers, store, worker
    calls = []
    prov = hr.HardRock()
    monkeypatch.setattr(prov, "configured", lambda: (True, None))
    monkeypatch.setattr(prov, "read", lambda db, lg, now=None: calls.append(lg["key"]) or hr.FetchResult())
    monkeypatch.setitem(providers.PROVIDERS, "hardrockbet", prov)
    out = worker.verify(store.connect(tmp_path / "books.db", dsn=""), ["hardrockbet"], now=NOW)
    assert calls == ["nfl"] and "hardrockbet:nba" not in out and out["hardrockbet:nfl"]["games"] == 0


def test_every_target_line_and_the_stale_fallback_follow_the_count_switch(monkeypatch):
    monkeypatch.setitem(SOURCES, "hardrockbet", {"key_env": None, "verified": True, "consensus": False})
    fd = _book("fanduel", "fd:1", line=20.5)
    rungs = [_book("hardrockbet", f"hr:{x}", line=x, over=1.95, under=1.87, variant="ladder_rung") for x in (20.5, 22.5)]
    pp, ud = h.offer(line=20.5), h.offer(platform="underdog", oid="ud:1", line=21.5)
    its = [(f"rid:{o.platform}:{o.offer_id}", o, {"last_seen_at": o.observed_at}) for o in (pp, ud, fd, *rungs)]
    monkeypatch.setenv("SPORTS_HARDROCK_COUNT", "1")
    mv = market_view.row_view([(its[0][0], pp), (its[1][0], ud)], its, h.event(), "2026-10-23T20:05:00Z", "nba", 0.0)
    assert mv["c"]["used"] == ["fanduel", "hardrockbet"]              # PrizePicks 20.5: the exact rung counts
    assert mv["at"][its[1][0]]["used"] == ["fanduel"]                 # Underdog 21.5: no 21.5 rung, none moved there
    # display-only stale fallback: a collected, not-counted Hard Rock price never enters it
    books = [{"p": "hardrockbet", "kind": "devig", "c": 0.6, "l": 20.5, "age": 60},
             {"p": "fanduel", "kind": "devig", "c": 0.5, "l": 20.5, "age": 60}]
    assert market_view.fallback_at(books, 20.5)["books"] == ["fanduel", "hardrockbet"]
    monkeypatch.delenv("SPORTS_HARDROCK_COUNT")
    assert market_view.fallback_at(books, 20.5)["books"] == ["fanduel"]
