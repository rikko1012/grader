"""Integration with the actual workspace queue and synthetic resident prices only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from io import BytesIO
import json
import re
from types import SimpleNamespace

import pytest

import research_games
import research_tickets as rt
import workspace_api
import workspace_store
from sports import game_books
from tests.test_research_games_1220 import NOW, TEAMS, doc, install, iso, league_winner, make_form_event, server, soccer_game


A, B = "synthetic-account-a", "synthetic-account-b"
ALLOW = {"nba", "nfl", "tennis", "soccer", "cs2"}
IDEM = "unique-request-1"


@pytest.fixture
def srv(monkeypatch):
    monkeypatch.setenv("SCOUT_TEAM_ODDS", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_TICKETS", "1")
    monkeypatch.setattr(rt, "_now", lambda: NOW)
    monkeypatch.setattr(research_games, "_PREVIOUS", research_games.OrderedDict())
    s = server()
    s._IDEM_RE = re.compile(r"[A-Za-z0-9_.:-]{8,64}")
    s.studio_rate_ok = lambda *args, **kw: True
    s._no_json_constant = lambda value: None
    return s


@pytest.fixture
def store(tmp_path):
    st = workspace_store.Store(tmp_path / "workspace.db")
    try:
        yield st
    finally:
        st.close()


def make(srv, sport="nba", side=0):
    eid = sport + ":espn:1"
    if sport in ("nba", "nfl"):
        feed, raw = league_winner(sport), make_form_event(sport)
        feed["games"][0]["seen_at"] = raw["seen_at"] = iso(-29.8)
        install(srv, ("winner_games", sport), feed)
        install(srv, ("ws_game_books", sport), {"league": sport, "source": "ESPN", "observed_at": iso(), "events": [raw]})
        cut = doc(sport, eid)
    elif sport == "soccer":
        game = soccer_game()
        eid = "soccer:event:1"
        game["id"] = "fixture:" + json.dumps([TEAMS[1], TEAMS[0], game["start"]])
        game["quotes"][0]["description"] = "American odds · US"
        game["quotes"][1]["description"] = "American odds · US-OH"
        install(srv, ("winner_games", sport), {"league": sport, "observed_at": iso(), "games": [game]})
        cut = doc(sport, eid, prices=[242, 150], draw=210)
    elif sport == "tennis":
        eid = "tennis:event:1"
        fixture = {"id": "fixture:" + json.dumps([*TEAMS, iso(3600)]), "teams": TEAMS, "start": iso(3600),
                   "quotes": [{"source": "BetRivers", "kind": "american", "prices": [120, -140],
                               "description": "American odds · US-OH", "seen_at": iso(-30)}]}
        install(srv, ("winner_games", sport), {"league": sport, "observed_at": iso(), "games": [fixture]})
        cut = doc(sport, eid, source="BetRivers")
    else:
        eid = "hltv:1"
        match = {"match_id": eid, "scope": "series", "start": iso(3600), "bo": 3,
                 "teams": {"a": TEAMS[1], "b": TEAMS[0]}, "thunderpick": {
                     "eligible": True, "odds_a": 1.45, "odds_b": 2.65, "retrieved_at": iso(-30)}}
        install(srv, ("moneylines",), {"matches": [match], "at": iso()})
        cut = doc(sport, eid, source="Thunderpick", kind="decimal", prices=[2.65, 1.45])
    install(srv, ("ws_team_odds", sport), cut)
    event = research_games.payload(srv, sport, cut, NOW)["events"][eid]
    book = event["books"][0]
    return {"sport": sport, "event": eid, "side": side, "jurisdiction": book.get("jurisdiction", ""),
            **{k: event[k] for k in ("market_id", "scope", "start", "market_expires_at")},
            **{k: book[k] for k in ("teams", "kind", "source", "seen_at", "expires_at")},
            "prices": book["prices"] + ([book["draw"]] if "draw" in book else [])}


@pytest.mark.parametrize("sport,side", [("nba", 0), ("nfl", 1), ("soccer", 2), ("cs2", 1), ("tennis", 0)])
def test_exact_research_record_is_separate_and_private(srv, store, sport, side):
    offer = make(srv, sport, side)
    before = store.rev(A)
    research_games._PREVIOUS.clear()
    assert rt.history(store, A, ALLOW) == []
    assert rt._public(rt.recheck(srv, offer, ALLOW)[0]) == offer
    assert not research_games._PREVIOUS
    with store.reader() as con:
        assert not rt._exists(con)
    result = rt.track(store, srv, A, ALLOW, offer, IDEM)
    assert result["offer"] == offer and not result["archived"] and result["result"] is None
    assert "team_ids" not in result["offer"] and not ({"grade", "stake", "amount", "wager", "slip_id"} & set(result))
    assert rt.history(store, A, ALLOW) == [result]
    assert not rt.history(store, A, ALLOW - {sport}) and not rt.history(store, B, ALLOW)
    assert store.rev(A) == before
    if sport not in ("nba", "nfl"):
        with pytest.raises(rt.Refused, match="no_final"):
            rt.change(store, srv, A, ALLOW, "result", result["id"])
    with store.reader() as con:
        assert con.execute("SELECT COUNT(*) FROM receipts").fetchone()[0] == 0
    for member, allowed in ((B, ALLOW), (A, set())):
        for action in ("archive", "remove", "result", "restore"):
            with pytest.raises(rt.Refused, match="missing"):
                rt.change(store, srv, member, allowed, action, result["id"])
    with pytest.raises(rt.Refused, match="archive_first"):
        rt.change(store, srv, A, ALLOW, "remove", result["id"])
    assert rt.change(store, srv, A, ALLOW, "archive", result["id"])["archived"]
    assert not rt.change(store, srv, A, ALLOW, "restore", result["id"])["archived"]
    rt.change(store, srv, A, ALLOW, "archive", result["id"])
    rt.change(store, srv, A, ALLOW, "remove", result["id"])
    assert not rt.history(store, A, ALLOW)


@pytest.mark.parametrize("mutate", [
    {"side": True}, {"side": 2}, {"side": -1}, {"prices": [121, -140]}, {"prices": [120, -143]},
    {"prices": [float("nan"), -140]}, {"kind": "chance"}, {"source": "Kalshi"}, {"source": "Polymarket"},
    {"source": "PrizePicks"}, {"market_id": "espn:2"}, {"event": "nba:espn:2"}, {"start": iso(200)},
    {"start": iso(-1)}, {"seen_at": iso(-32)}, {"seen_at": iso(1)}, {"expires_at": iso(0)},
    {"market_expires_at": iso(2)}, {"teams": list(reversed(TEAMS))}, {"scope": "First half"},
    {"amount": 10}, {"grade": "A"}, {"jurisdiction": "US-OH"}, {"sport": "lol"}, {"sport": []},
])
def test_recheck_rejects_untrusted_or_different_offer(srv, mutate):
    offer = make(srv)
    with pytest.raises(rt.Refused):
        rt.recheck(srv, dict(offer, **mutate), ALLOW)
    with pytest.raises(rt.Refused):
        rt.recheck(srv, offer, {"cs2"})


def test_same_press_is_idempotent_even_after_close_concurrent_distinct_saves_are_bounded(srv, store, monkeypatch):
    offer = make(srv)
    monkeypatch.setattr(rt, "LIMIT", 1)
    with ThreadPoolExecutor(max_workers=5) as pool:
        saved = list(pool.map(lambda _: rt.track(store, srv, A, ALLOW, offer, IDEM), range(5)))
    assert len({d["id"] for d in saved}) == len(rt.history(store, A, ALLOW)) == 1
    with pytest.raises(rt.Refused, match="already_tracked"):
        rt.track(store, srv, A, ALLOW, offer, IDEM + "1")
    with pytest.raises(rt.Refused, match="idem_conflict"):
        rt.track(store, srv, A, ALLOW, dict(offer, side=1), IDEM)
    with pytest.raises(rt.Refused, match="limit"):
        rt.track(store, srv, A, ALLOW, dict(offer, side=1), IDEM + "2")
    assert rt.track(store, srv, B, ALLOW, offer, IDEM)["id"] != saved[0]["id"]
    srv._RESULTS.clear()
    assert rt.track(store, srv, A, ALLOW, offer, IDEM) == saved[0]


@pytest.mark.parametrize("failure", ["gone", "stale", "refreshing", "failed", "changed", "ambiguous", "crossed",
                                     "queued", "book_halt", "market_halt", "listing_halt", "quote_halt"])
def test_no_partial_record_during_price_drift(srv, store, monkeypatch, failure):
    offer = make(srv)
    key = ("ws_game_books", "nba")
    raw = json.loads(srv._RESULTS[key][2])
    if failure == "gone":
        srv._RESULTS.pop(key)
    elif failure == "stale":
        install(srv, key, raw, when=NOW - timedelta(seconds=31))
    elif failure == "refreshing":
        srv._INFLIGHT = {key: object()}
    elif failure == "failed":
        srv._RESULTS[("!fail", key)] = (0, 503, None, NOW.timestamp() + 30)
    elif failure == "listing_halt":
        key = ("ws_team_odds", "nba")
        body = json.loads(srv._RESULTS[key][2])
        body["events"]["nba:espn:1"]["suspended"] = True
        install(srv, key, body)
    elif failure == "quote_halt":
        key = ("winner_games", "nba")
        body = json.loads(srv._RESULTS[key][2])
        body["games"][0]["quotes"][0]["status"] = "CLOSED"
        install(srv, key, body)
    elif failure == "queued":
        submit = store.submit

        def changed(fn):
            install(srv, key, raw)
            return submit(fn)
        monkeypatch.setattr(store, "submit", changed)
    else:
        if failure == "book_halt":
            raw["events"][0]["books"]["draftkings"]["active"] = False
        if failure == "market_halt":
            raw["events"][0]["books"]["draftkings"]["markets"]["money-line"]["paused"] = True
        if failure == "changed":
            raw["events"][0]["books"]["draftkings"]["markets"]["money-line"]["homeOdds"] = -150
        if failure == "ambiguous":
            raw["events"].append(deepcopy(raw["events"][0]))
        if failure == "crossed":
            raw["events"][0]["winner_team_ids"] = ["1", "1"]
        install(srv, key, raw)
    with pytest.raises(rt.Refused):
        rt.track(store, srv, A, ALLOW, offer, IDEM)
    assert rt.history(store, A, ALLOW) == []


def final_row(**change):
    return dict({"event_id": "1", "start": iso(86400), "ended_at": iso(94700), "fetched_at": iso(98000),
                 "state": "post", "completed": 1, "periods": 4, "n_plays": 450, "away_id": "1", "home_id": "2",
                 "away_score": 100, "home_score": 110,
                 "linescores": json.dumps({"away": [20, 25, 25, 30], "home": [28, 22, 29, 31]})}, **change)


def test_only_full_finals_published_and_bounded():
    now = NOW + timedelta(seconds=100000)
    assert len(game_books.recent_finals([final_row(event_id=str(i + 1)) for i in range(250)], now)) == 128
    for bad in ({"state": "in"}, {"completed": 0}, {"periods": 3}, {"n_plays": 0}, {"linescores": "{}"},
                {"home_score": 90}, {"home_id": "1"}, {"home_score": 100}, {"fetched_at": iso(111000)},
                {"available_at": iso(105000)}, {"ended_at": None}, {"event_id": "other"}):
        assert not game_books.recent_finals([final_row(**bad)], now)


def test_actual_game_snapshot_publishes_scoreproof_from_existing_completed_rows_only(tmp_path, monkeypatch):
    from sports.games import store

    target = tmp_path / "game-books.json"
    monkeypatch.setattr(game_books, "path", lambda league: target)
    db = store.connect(tmp_path / "games.sqlite", dsn="")
    now = NOW + timedelta(seconds=100000)
    try:
        for row in (final_row(), final_row(event_id="2", n_plays=None), final_row(event_id="3", state="in"),
                    final_row(event_id="4", home_score=142)):
            row["linescores"] = json.loads(row["linescores"])
            store.save_game(db, {"game": dict(row, league="nba"), "teams": [], "players": [], "plays": []})
        assert game_books.refresh(db, "nba", now) == {"events": 0}
    finally:
        db.close()
    final = json.loads(target.read_bytes())["recent_finals"]
    assert final == game_books.recent_finals([final_row()], now)
    assert set(final[0]) == {"id", "team_ids", "scores", "start", "ended_at", "fetched_at"}


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_final_requires_exact_game_settlement_evidence_and_preserves_confirmed_result(srv, store, sport, monkeypatch):
    offer = make(srv, sport)
    tid = rt.track(store, srv, A, ALLOW, offer, IDEM)["id"]
    now = NOW + timedelta(seconds=100000)
    monkeypatch.setattr(rt, "_now", lambda: now)
    key = ("ws_game_books", sport)
    correct = game_books.recent_finals([final_row()], now)
    doc0 = {"league": sport, "source": "ESPN", "observed_at": now.isoformat(), "recent_finals": correct}
    action = lambda: rt.change(store, srv, A, ALLOW, "result", tid)
    for diff in ({"team_ids": ["2", "1"]}, {"id": "espn:2"}, {"start": iso(86401)}, {"scores": [100, 100]},
                 {"ended_at": iso(99999)}, {"fetched_at": iso(111111)}):
        install(srv, key, dict(doc0, recent_finals=[dict(correct[0], **diff)]), now)
        with pytest.raises(rt.Refused, match="no_final"):
            action()
    for diff in ({"recent_finals": correct * 2}, {"source": "other"}, {"stale": True}, {"observed_at": iso(98000)}):
        install(srv, key, dict(doc0, **diff), now)
        with pytest.raises(rt.Refused, match="no_final"):
            action()
    assert rt.history(store, A, ALLOW)[0]["result"] is None
    install(srv, key, doc0, now)
    assert action()["result"]["winner"] == 1
    fixed = dict(correct[0], scores=[112, 110], fetched_at=iso(99000))
    install(srv, key, dict(doc0, recent_finals=[fixed]), now)
    assert action()["result"]["winner"] == 0
    install(srv, key, doc0, now)
    assert action()["result"]["scores"] == [112, 110]
    assert rt.history(store, A, ALLOW)[0]["offer"] == offer


def test_route_private_actor_check_and_scratch_never_open_store(monkeypatch, srv, store):
    offer = make(srv)
    monkeypatch.setattr(workspace_api, "access", lambda *a: {"nba": True})
    monkeypatch.setattr(workspace_api, "store", lambda: pytest.fail("an unauthorised call opened the store"))
    h = SimpleNamespace(send=lambda status, body, headers: (status, body, headers))

    def post(body, scratch=False):
        raw = json.dumps(body).encode()
        h.rfile = BytesIO(raw)
        return rt.post_tickets(h, srv, {}, A, scratch, None, len(raw))

    body = {"member": A, "action": "track", "offer": offer, "idem": IDEM}
    assert post(body, scratch=True)[0] == 403
    assert rt.get_tickets(h, srv, {}, A, True, None)[0] == 403
    with monkeypatch.context() as m:
        m.setattr(workspace_api.smoke_ns, "active", lambda: True)
        assert post(body)[0] == 403
        assert rt.get_tickets(h, srv, {}, A, False, None)[0] == 403
    with monkeypatch.context() as m:
        m.setenv("SCOUT_RESEARCH_TICKETS", "0")
        assert post(body)[0] == 404
    assert post(dict(body, member=B))[0] == 409
    assert post(dict(body, amount=1))[0] == 400
    assert post({"member": A, "action": "check", "offer": offer})[0] == 200
    monkeypatch.setattr(workspace_api, "store", lambda: store)
    assert post(body)[0] == 200
    status, own, headers = rt.get_tickets(h, srv, {}, A, False, None)
    assert status == 200 and len(own["tickets"]) == 1 and "no-store" in headers["Cache-Control"]
    assert rt.get_tickets(h, srv, {}, B, False, None)[1]["tickets"] == []
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert post(body)[0] == 404
