"""all-props-1222: books' own player markets on every sport's board. Fixtures are trimmed real answers and a trimmed live board of
22 December 2026 (tests/fixtures/all_props_1222). No request is made here."""
import copy
import importlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import book_tabs
import prop_lines_all
import supplemental_books as web
import supplemental_quotes as sq
import workspace_books as wb
from price_contracts import player_prices, prop_labels
from quote_identity import Fixtures
from sports import config, net
from sports.books import extra_markets, league_store
from sports.books import supplemental_sources as parsers

FILES = Path(__file__).parent / "fixtures" / "all_props_1222"
SEEN = datetime(2026, 12, 23, 2, 20, tzinfo=timezone.utc).timestamp()
NOW = SEEN + 30


def load(name):
    return json.loads((FILES / name).read_text(encoding="utf8"))


@pytest.fixture(autouse=True)
def quiet(tmp_path, monkeypatch):
    for k in ("SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_BETRIVERS", "SCOUT_BOOK_BOVADA", "SCOUT_BOOK_UNIBET_AU", "SCOUT_BOOK_NOVIG",
              "SCOUT_RESEARCH_1220", "SCOUT_SUPPLEMENTAL_BOOKS", "SPORTS_INGEST", "SCOUT_NEWSPORT_MEMBER_NHL"):
        monkeypatch.setenv(k, "1")
    for k in ("SCOUT_ALL_PROPS", "SPORTS_EXTRA_MARKETS", "SCOUT_PRICE_COMPARISON"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(net, "get_json", lambda *a, **k: pytest.fail("a request was made"))
    monkeypatch.setattr(web, "_QUOTES", {})
    monkeypatch.setattr(web, "_PANEL", {})
    for held in (sq.CACHE, book_tabs._TAIL, book_tabs._GAMES, extra_markets._HELD, extra_markets._PANELS):
        held.clear()
    yield
    for held in (sq.CACHE, book_tabs._TAIL, book_tabs._GAMES, extra_markets._HELD, extra_markets._PANELS):
        held.clear()


def read(book, sport, name, drops=None):
    d = load(name)
    e, = parsers.events(book, sport, d, SEEN, detail=True)
    return parsers.detail(book, sport, e, d, SEEN, drops)


def prices(rows):
    return {(r["player"], r["stat"], r["period"], r["line"]): (r["over"], r["under"]) for r in rows}


# --- market names -------------------------------------------------------------------------------------------------------------

def test_fanduel_hockey_names_periods_and_what_stays_unread():
    drops = {}
    got = prices(read("fanduel", "nhl", "fanduel_nhl.json", drops))
    kinds = {(k[1], k[2]) for k in got}
    assert {("goals", "full_game"), ("first_goal_scorer", "full_game"), ("shots_on_goal", "full_game"), ("saves", "full_game"),
            ("goals", "p1"), ("saves", "p1"), ("shots_on_goal", "p2")} <= kinds
    assert ("first_goal_scorer", "p2") not in kinds                       # first goal of a period is no market of ours
    assert {v[1] for k, v in got.items() if k[1:] == ("shots_on_goal", "p2", 1.5)} == {None}      # "2+" is Over 1.5, and nothing is made up for the Under
    names = {k[2] for k in drops}
    assert any("Parlay" in n for n in names)
    assert len([k for k in got if k[1] == "points"]) == 0                  # "1+ Point Each Period" is not "1+ Points"


def test_kambi_and_bovada_hockey_names():
    kambi, bovada = prices(read("betrivers", "nhl", "betrivers_nhl.json")), prices(read("bovada", "nhl", "bovada_nhl.json"))
    assert {k[1] for k in kambi} == {"goals", "first_goal_scorer", "points", "shots_on_goal", "power_play_points"}
    assert {k[3] for k in kambi if k[1] == "goals"} == {.5, 1.5}            # "at least 2 goals" = Over 1.5
    assert {k[3] for k in kambi if k[1] == "points"} == {1.5}
    assert {k[2] for k in kambi} == {k[2] for k in bovada} == {"full_game"}
    # Bovada prints a 1st period scorer under the period "Game": the name says otherwise, so it is not read
    assert sum(k[1] == "goals" for k in bovada) == 4
    over, under = next(v for k, v in bovada.items() if k[:2] == ("Jack Eichel", "shots_on_goal"))
    assert over > 1 and under > 1
    assert not any("(" in k[0] for k in bovada)


def test_soccer_names_halves_and_other_scopes():
    drops = {}
    fd = {(k[1], k[2], k[3]) for k in prices(read("fanduel", "soccer", "fanduel_soccer.json", drops))}
    assert fd == {("goals", "regulation", .5), ("first_goal_scorer", "regulation", .5), ("shots", "regulation", 1.5),
                  ("shots", "first_half", .5)}
    kambi = {k[1] for k in prices(read("betrivers", "soccer", "betrivers_soccer.json", drops))}
    assert kambi == {"goals", "first_goal_scorer", "shots_on_target", "goals_assists"}
    left = " / ".join(k[2] for k in drops)
    for words in ("header", "Create", "Player To Score N:N"):
        assert words in left


def test_college_football_ladders():
    got = {(k[1], k[3]) for k in prices(read("unibet_au", "cfb", "unibet_cfb.json"))}
    assert {("rec", 2.5), ("rush_rec_td", 1.5), ("pass_rush_yds", 199.5), ("first_td_scorer", .5), ("rush_yds", 34.5)} == got


@pytest.mark.parametrize("label", ["Points Assists Parlay", "Team Total Goals", "Last Goalscorer", "To Score in Both Halves", "", None])
def test_an_unknown_name_is_never_mapped(label):
    for sport in ("nhl", "soccer", "cfb", "nba", "nfl", "mlb"):
        assert prop_labels.fanduel(sport, label or "") is None


# --- who a line is for ----------------------------------------------------------------------------------------------------------

def board():
    b = load("board_nhl.json")
    return b, [(r, {}) for r in b["records"]]


def quote(**kw):
    q = dict(sport="nhl", book="fanduel", kind="decimal", player="Jack Eichel", stat="goals", period="full_game", line=.5, over=2.5,
             under=None, teams=["Vegas Golden Knights", "Anaheim Ducks"], start=SEEN + 600, seen=SEEN, expires=NOW + 900, source_id="q1")
    return dict(q, **kw)


def attached(quotes, recs, now=NOW, sport="nhl"):
    games = Fixtures(sport, recs, now)
    people = prop_lines_all.People(sport, games, recs, now)
    rows, _ = sq.build(sport, games, quotes, now, people)
    return rows, people


def test_a_line_goes_to_the_same_player_in_the_same_match_or_nowhere():
    _, recs = board()
    good, _ = attached([quote()], recs)
    assert {r["player"]["name"] for r in good} == {"Jack Eichel"} and good[0]["offer"]["over"]["price"] == 2.5
    wrong = [quote(source_id="other match", teams=["San Jose Sharks", "Seattle Kraken"]),
             quote(source_id="one team off", teams=["Vegas Golden Knights", "Seattle Kraken"]),
             quote(source_id="initial", player="J. Eichel"), quote(source_id="surname", player="Eichel"),
             quote(source_id="other day", start=SEEN + 86400), quote(source_id="old", seen=NOW - 7200),
             quote(source_id="ended", expires=NOW - 1), quote(source_id="started", start=NOW - 5)]
    rows, people = attached(wrong, recs)
    assert rows == []


def test_two_players_of_one_name_get_nothing():
    b, _ = board()
    twin = copy.deepcopy(next(r for r in b["records"] if r["player"]["name"] == "Jack Eichel"))
    twin["player"].update(id="nhl:nhl:1", key="nhl:nhl:1", team="ANA", opponent="VGK")
    rows, _ = attached([quote(stat="goals", period="p1")], [(r, {}) for r in b["records"] + [twin]])
    assert rows == []


def test_a_stat_no_app_lists_has_no_projection_side_or_letter():
    _, recs = board()
    row, = attached([quote(stat="goals", period="p1", over=6.0)], recs)[0]
    assert row["market"] == {"stat": "goals", "stat_label": "Goals", "period": "p1", "line_type": "alternate", "period_label": "1st period"}
    assert row.get("book_only") is True
    s = row.get("scout") or {}
    assert not any(s.get(k) for k in ("side", "p_side", "p_over", "p_under", "projection", "grade", "units"))


@pytest.mark.parametrize("name,label,same", [
    ("Louisiana", "Louisiana Ragin' Cajuns", True), ("UL Lafayette", "Louisiana Ragin' Cajuns", True),
    ("Georgia", "Georgia State Panthers", False), ("Miami", "Miami (OH) RedHawks", False), ("Texas", "Texas Tech Red Raiders", False)])
def test_college_names_never_reach_a_different_school(name, label, same):
    assert prop_lines_all._college_same(name, label) is same


def test_a_book_touchdown_goes_to_the_anytime_prop_only():
    def row(label, key):
        return {"sport": "nfl", "key": key, "state": {"kind": "ok", "reason": None}, "scout": {},
                "event": {"id": "nfl:espn:401873153", "id_kind": "canonical", "label": "SF at KC", "teams": ["SF", "KC"], "competition": "NFL",
                          "start_utc": "2026-12-23T03:00:00Z", "lock_utc": "2026-12-23T03:00:00Z", "status": "scheduled"},
                "player": {"id": "nfl:player:espn:3117251", "key": "nflplayerespn3117251", "name": "Christian McCaffrey", "team": "SF",
                           "opponent": "KC", "role": "RB", "team_abbr": "SF"},
                "market": {"stat": "rush_rec_td", "stat_label": label, "period": "full_game", "period_label": "Full game", "line_type": "standard"},
                "offer": {"platform": "underdog", "offer_id": key, "line": .5}}
    q = quote(sport="nfl", player="Christian McCaffrey", stat="rush_rec_td", teams=["San Francisco 49ers", "Kansas City Chiefs"],
              start=SEEN + 2400)
    only = attached([q], [(row("Rush + Rec TDs", "a"), {})], sport="nfl")[0]
    assert [(r["market"]["stat"], r["market"]["stat_label"]) for r in only] == [("anytime_td", "Anytime TD")]     # its own prop, never the app's
    assert only[0]["scout"].get("grade") is None                            # "Rush + Rec TDs": a return touchdown pays there, not here
    both = attached([q], [(row("Rush + Rec TDs", "a"), {}), (row("Anytime TD", "b"), {})], sport="nfl")[0]
    assert [r["market"]["stat_label"] for r in both] == ["Anytime TD"]


# --- board bytes, tabs and cards ------------------------------------------------------------------------------------------------

def serve(monkeypatch, on=True):
    import novig_quotes
    if not on:
        monkeypatch.setenv("SCOUT_ALL_PROPS", "0")
    b, _ = board()
    body = json.dumps(b, separators=(",", ":")).encode()
    index = {(r["offer"]["platform"], r["offer"]["offer_id"]): {"rec": r, "offer": {}} for r in b["records"]}
    snap = {"body": body, "index": index, "at": NOW - 60, "props": {}}
    rows = read("fanduel", "nhl", "fanduel_nhl.json") + read("betrivers", "nhl", "betrivers_nhl.json") + read("bovada", "nhl", "bovada_nhl.json")
    web._QUOTES["nhl"] = web._rows("nhl", NOW, rows)
    monkeypatch.setattr(novig_quotes, "snapshot", lambda s, n: None)
    monkeypatch.setattr(time, "time", lambda: NOW)
    monkeypatch.setattr(sq.attach, "__defaults__", (lambda: NOW, 0.0))      # clock, ahead
    monkeypatch.setattr(wb, "snap", lambda srv, s: snap)
    return b, snap, body


class Srv:
    def shared(self, key, make, *a, **k):
        return make()


def test_the_board_stays_the_same_size_and_the_cards_get_every_row(monkeypatch):
    _, snap, body = serve(monkeypatch)
    out = sq.attach("nhl", snap, body, lambda: NOW)
    assert len(out) <= len(body) * 1.03 + 200
    tail = json.loads(b"{" + sq.CACHE["nhl"][7][1:] + b"}")["comparison_rows"]
    assert {r["offer"]["platform"] for r in tail} == {"fanduel", "betrivers", "bovada"}
    assert any(r["market"]["period"] == "p1" for r in tail)
    assert all(NOW < wb._ts(r["offer"]["expires_at"]) for r in tail)


def test_a_books_own_tab_and_the_card_of_a_line_no_app_lists(monkeypatch):
    b, _, _ = serve(monkeypatch)
    before = json.dumps(b["records"], sort_keys=True)
    status, doc = wb.build(Srv(), "nhl", "fanduel", now=NOW)
    assert status == 200 and doc["records"]
    alone = [r for r in doc["records"] if r["extra"].get("line_only")]
    same = [r for r in doc["records"] if not r["extra"].get("line_only")]
    assert alone and same
    for r in alone + same:
        assert r["research_only"] is True
        assert r["slip_ok"] is False and r["offer"]["slip"] is False
        assert r["market"]["line_type"] in ("book line", "alternate")
    assert any(r["market"]["line_type"] == "book line" for r in same)
    for r in alone:
        assert not any(r["scout"][k] for k in ("side", "p_side", "p_over", "p_under", "projection", "grade", "units"))
        assert r["offer"]["platform"] == "fanduel" and r["offer"]["over"]["price"] > 1
        assert r["offer"]["slip"] is False
    card = book_tabs.card(alone[0])
    assert card["forecast"] is None and card["books"][0]["line"] == alone[0]["offer"]["line"]
    assert book_tabs.card(same[0]) is None
    assert json.dumps(b["records"], sort_keys=True) == before              # the board's own rows are never touched


def test_missing_comparison_index_cannot_promote_an_alternate(monkeypatch):
    import card_books
    b, snap, _ = serve(monkeypatch)
    monkeypatch.setattr(card_books, "counts", lambda *_: {})
    rows, *_ = book_tabs.build(Srv(), "nhl", "fanduel", NOW, b["records"], snap)
    assert rows and all(r["market"]["line_type"] == "alternate" for r in rows)
    assert all(r["slip_ok"] is False and r["offer"]["slip"] is False for r in rows)


def test_every_line_of_every_books_tab_opens_its_card(monkeypatch):
    import workspace_api as api
    b, snap, _ = serve(monkeypatch)
    asked = []

    def app_card(srv, sport, book, rid):                                    # the app's own card of the same prop
        asked.append((book, rid))
        return 200, json.dumps({"record": snap["index"][book, rid]["rec"], "history": {"series": []}, "books": [], "h2h": None}).encode()
    monkeypatch.setattr(api, "_line_for", app_card)
    monkeypatch.setattr(api, "_held_card", lambda sport, book, rid, got: got)
    monkeypatch.setattr(wb, "board", lambda srv, sport, pid: (200, boards[pid]))
    boards, kinds = {}, set()
    for pid in ("fanduel", "betrivers", "bovada"):
        boards[pid] = json.dumps(wb.build(Srv(), "nhl", pid, now=NOW)[1]).encode()
        rows = json.loads(boards[pid])["records"]
        assert rows
        for r in rows:
            status, doc = wb.line_doc(Srv(), "nhl", pid, r["offer"]["offer_id"])
            assert status == 200 and doc["record"]["offer"] == r["offer"] and doc["books"][-1]["line"] == r["offer"]["line"]
            kinds.add((bool(r["extra"].get("line_only")), r["extra"]["same_line_as"] is not None))
    assert {(True, False), (False, True), (False, False)} <= kinds and asked


def test_too_many_rows_lose_far_rungs_not_the_board(monkeypatch):
    _, snap, body = serve(monkeypatch)
    monkeypatch.setattr(sq, "CARD_ROWS", 20)
    sq.attach("nhl", snap, body, lambda: NOW)
    tail = json.loads(b"{" + sq.CACHE["nhl"][7][1:] + b"}")["comparison_rows"]
    assert 0 < len(tail) <= 20


def test_the_off_switch_brings_the_old_board_back(monkeypatch):
    _, snap, body = serve(monkeypatch, on=False)
    assert web._QUOTES["nhl"][1]                                            # rows are here (the other service still has it on)
    assert sq.attach("nhl", snap, body, lambda: NOW) == body                # and none reaches the board
    assert not book_tabs.serves("nhl", "fanduel")
    table = {"fanduel": {"sports": ("nba", "nfl")}}
    assert book_tabs.widen(table) is table
    monkeypatch.delenv("SCOUT_ALL_PROPS")
    assert "nhl" in book_tabs.widen(table)["fanduel"]["sports"] and table["fanduel"]["sports"] == ("nba", "nfl")


def test_one_sided_exchange_prices_only_where_the_reader_proves_them():
    ask = quote(book="novig", kind="ask", over=.4, under=None)
    assert sq._valid(ask, "nhl", NOW) and sq._valid(dict(ask, sport="soccer"), "soccer", NOW)
    assert not sq._valid(dict(ask, sport="nba"), "nba", NOW)
    assert not sq._valid(dict(ask, over=1.0), "nhl", NOW)


# --- the sports service's stores -------------------------------------------------------------------------------------------------

def test_the_league_file_is_bounded_and_old_rows_leave(tmp_path):
    path, doc = tmp_path / "fanduel-nhl.json", league_store.load(tmp_path / "none.json")
    for g in range(12):                                                     # twelve matches of 60 players with 40 rungs each
        doc["lists"][str(g)] = {"at": NOW, "events": [[str(g), SEEN + 600 + g, ["A", "B"], "", ""]]}
        league_store.put(doc, f"{g}|a", SEEN + 600 + g, [quote(source_id=f"{g}-{i}", line=i % 40 + .5, player=f"Player Number{g}x{i // 40}",
                                                              expires=NOW + 500) for i in range(2400)], NOW)
    league_store.save(path, doc, NOW)
    assert path.stat().st_size <= league_store.FILE_CAP + 4096
    held = league_store.rows(league_store.load(path))
    assert held
    most = {}
    for r in held:
        most[r["player"]] = most.get(r["player"], 0) + 1
    assert max(most.values()) <= league_store.RUNGS
    assert not [r for r in league_store.valid(league_store.load(path), "fanduel", "nhl", NOW + 3600) if r["expires"] <= NOW + 3600]


def test_nba_nfl_extra_markets_use_the_same_answer_and_have_their_own_switch(monkeypatch):
    from sports.books import base
    d = json.loads(next((Path(__file__).parents[1] / "sports/tests/fixtures").rglob("betrivers_nba_event.json")).read_bytes())
    raw = d["events"][0]
    start = player_prices.epoch(raw["start"])
    monkeypatch.setattr(time, "time", lambda: start - 600)
    event = type("E", (), dict(provider_event_id=str(raw["id"]), away=raw["awayName"], home=raw["homeName"], start=raw["start"]))
    assert base.make_offer
    monkeypatch.setenv("SPORTS_EXTRA_MARKETS", "0")
    extra_markets.note("betrivers", "nba", event, d, [])
    assert not extra_markets._HELD
    monkeypatch.delenv("SPORTS_EXTRA_MARKETS")
    extra_markets.note("betrivers", "nba", event, d, [])
    everything = extra_markets._HELD["betrivers", "nba"][str(raw["id"])][1][""]
    assert everything
    r = next(x for x in everything if x["period"] == "full_game")
    own = [{"player": r["player"], "market": r["stat"], "line": r["line"], "period": "game"}]
    extra_markets.note("betrivers", "nba", event, d, own)                   # a line the main reader already carries is not repeated
    left = extra_markets._HELD["betrivers", "nba"][str(raw["id"])][1][""]
    assert not any((x["player"], x["stat"], x["line"], x["period"]) == (r["player"], r["stat"], r["line"], "full_game") for x in left)
    assert extra_markets.flush() and not extra_markets._HELD
    doc = json.loads(extra_markets.panel("nba", start - 590))
    assert doc["offers"] and all(o["book"] == "betrivers" and o["sport"] == "nba" for o in doc["offers"])
    assert extra_markets.panel("nba", start + 1) is None
    extra_markets.note("betrivers", "nba", event, None, None)               # broken input never raises into the book's read


def test_a_full_slate_keeps_every_match_and_the_main_lines():
    rows = [quote(source_id=f"{g}-{i}-{n}-{p}", player=f"Player Number{g}x{i}", start=SEEN + 600 + g, line=n + .5, over=1.9 + n, period=p)
            for g in range(15) for i in range(30) for n in range(3) for p in ("full_game", "p1", "p2")]
    kept = league_store.fit(rows, 900)
    assert len(kept) == 900 and len({r["start"] for r in kept}) == 15
    full = {(r["player"], r["line"]) for r in kept if r["period"] == "full_game" and r["line"] == .5}
    assert len(full) == 450                                                 # the nearest full-game line of every player


def through_the_wire(monkeypatch, sport):
    """The web service's own read of the sports service's route, both real, in one process."""
    import workspace_sports
    from types import SimpleNamespace
    from sports import web as routes
    calls = []

    def call(srv, path, query):
        calls.append(path)
        module, name = routes.ROUTES[path][0].split(":")
        status, body = getattr(importlib.import_module(module), name)(SimpleNamespace(query=query))
        return (json.loads(body) if isinstance(body, bytes) else body) if status == 200 else None, None
    monkeypatch.setattr(workspace_sports, "call", call)
    monkeypatch.setattr(web, "_NEXT", {})
    web.refresh(None, sport, wait=True)
    web.refresh(None, sport, wait=True)
    assert calls == ["/api/sports/books/lines"]                             # one read a minute, however many boards are asked for
    return web.offers(sport, time.time())


def test_soccer_lines_travel_from_the_file_to_the_card_side(monkeypatch):
    from sports.books import supplemental_leagues as job
    d = load("fanduel_soccer.json")
    e, = parsers.events("fanduel", "soccer", d, SEEN, detail=True)
    rows = parsers.detail("fanduel", "soccer", e, d, SEEN)
    monkeypatch.setattr(time, "time", lambda: NOW)
    monkeypatch.setattr(job, "_PANELS", {})
    doc = league_store.load(job._path("fanduel", "soccer"))
    doc["lists"]["x"] = {"at": NOW, "events": [[e.id, e.start, list(e.teams), "", ""]]}
    league_store.put(doc, f"{e.id}|goals", e.start, rows, SEEN)
    league_store.save(job._path("fanduel", "soccer"), doc, NOW)
    got = through_the_wire(monkeypatch, "soccer")
    assert {r["source_id"] for r in got} == {r["source_id"] for r in rows}
    assert web.publication("soccer", NOW) is not None
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "0")
    assert web.offers("soccer", NOW) == []


def test_nba_extra_lines_travel_the_same_way(monkeypatch):
    d = json.loads(next((Path(__file__).parents[1] / "sports/tests/fixtures").rglob("betrivers_nba_event.json")).read_bytes())
    raw = d["events"][0]
    at = player_prices.epoch(raw["start"]) - 600
    monkeypatch.setattr(time, "time", lambda: at)
    event = type("E", (), dict(provider_event_id=str(raw["id"]), away=raw["awayName"], home=raw["homeName"], start=raw["start"]))
    extra_markets.note("betrivers", "nba", event, d, [])
    extra_markets.flush()
    got = through_the_wire(monkeypatch, "nba")
    assert got and {r["book"] for r in got} == {"betrivers"}
