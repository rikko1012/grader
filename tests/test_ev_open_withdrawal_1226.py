"""The quick EV open may reuse only currently published, unexpired evidence."""
import json
import time
from types import SimpleNamespace

import pytest

import server
import workspace_api as api
import workspace_books as books
import workspace_ev as ev
import workspace_ev_log
import workspace_listings as listing
import workspace_live_prices as live
import workspace_market_research as research
import workspace_sports as sports
from tests.book_rules_fixture import like_the_app
from tests.test_market_handoff_1215 import GAME, PID, KEY, row
from tests.test_pickem_ev import book, iso, rec, reference_tables, snap  # noqa: F401


@pytest.fixture
def board(monkeypatch, reference_tables):  # noqa: F811
    like_the_app(monkeypatch)
    for field in ("_FAIR", "_LEGS", "_LAST", "_FIT", "_KNOWN"):
        monkeypatch.setattr(ev, field, {})
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0])
    monkeypatch.setattr(workspace_ev_log, "record", lambda *a, **kw: None)
    monkeypatch.setattr(api, "ev_supported", lambda *a, **kw: [])
    monkeypatch.setattr(research, "posted", lambda *a, **kw: [])
    monkeypatch.setattr(research, "inventory", lambda *a, **kw: [])
    monkeypatch.setattr(research, "direct_books", lambda *a: ())
    monkeypatch.setattr(listing, "enabled", lambda: True)
    monkeypatch.setattr(listing, "LIVE", {})
    monkeypatch.setenv("SCOUT_LIVE_BOOK_PRICES", "1")
    now = int(time.time())
    state = SimpleNamespace(now=now, calls=[])
    monkeypatch.setattr(time, "time", lambda: state.now)
    monkeypatch.setattr(sports, "call", lambda *a, **kw: pytest.fail("opening hit started upstream read"))
    monkeypatch.setattr(live, "_CACHE", {
        lg: dict(srv=server, groups={}, retry=now + 7200, etag=None) for lg in ("nba", "nfl")
    })
    r = rec(KEY, 22.5, start=iso(now + 3600))
    r["player"]["id"] = PID
    r["event"]["id"] = GAME
    r["offer"]["seen_at"] = iso(now - 10)
    state.rows = [r]
    state.prices = [book(b, 22.5, 1.4, 3.05, 120) for b in ("fanduel", "betrivers")]
    state.key = ("prizepicks", r["offer"]["offer_id"])
    snapshot = snap([(r, state.prices)])
    snapshot["index"][state.key].update(e=GAME, pkey=KEY, pid=PID, st="points", scope="full_game",
                                        l=22.5, rev="r1", start=r["event"]["start_utc"])
    monkeypatch.setattr(sports, "_SNAP", {"nba": snapshot})
    state.snapshot = snapshot

    def records(srv, lg):
        state.calls.append(lg)
        return (state.rows, sports._SNAP.get(lg)) if lg == "nba" else (None, None)
    monkeypatch.setattr(books, "records", records)
    return state


def ask(*, first=True):
    q = {"app": "prizepicks", "entry": "flex", "n": "6", "open": "1" if first else ""}
    st, body = ev.shared(server, q, {"nba": True})
    assert st == 200
    return json.loads(body)


def positives(doc):
    return [x["side"] for x in doc["rows"] if x["ev"] and x["ev"] > 0]


def test_unmodified_open_does_not_reopen_any_boards_or_run_a_live_read(board, monkeypatch):
    d = ask()
    assert positives(d) == ["over"] and ev._LAST
    before = board.calls.copy()
    monkeypatch.setattr(live, "_read", lambda *a: pytest.fail("fast open polled the feed"))
    assert ask() == d and board.calls == before


@pytest.mark.parametrize("withdrawal", [False, True])
def test_incoming_direct_revision_no_longer_serves_a_previous_positive(board, withdrawal):
    assert positives(ask()) == ["over"]
    direct = live._CACHE["nba"]
    rows = [] if withdrawal else [row(over=3.05, under=1.4)]
    direct["groups"] = {("fanduel", GAME): (board.now - 5, rows)}
    updated = ask()
    assert updated == ask(first=False)
    assert "over" not in positives(updated)
    assert updated["plays"]["prizepicks"] == 0


@pytest.mark.parametrize("reason", ["pulled", "payout_changed", "stale_app", "empty_league"])
def test_an_empty_or_withdrawn_listing_wins_even_inside_the_shared_ttl(board, reason):
    assert positives(ask()) == ["over"]
    if reason == "empty_league":
        sports._SNAP["nba"] = snap([])
        board.rows = []
    elif reason == "stale_app":
        board.snapshot["feeds"] = {"prizepicks": {"state": "stale"}}
    else:
        listing.LIVE["nba"] = {"at": board.now, "cards": {}, "omit": {board.key} if reason == "pulled" else set(),
                               "payouts": {board.key: {}} if reason == "payout_changed" else {}}
    for fresh in (True, False):
        d = ask(first=fresh)
        assert not d["rows"] and not d["model_only"] and d["plays"]["prizepicks"] == 0


@pytest.mark.parametrize("reason", ["locked", "expired", "book_stale"])
def test_clock_expiry_rechecks_both_the_opening_and_current_paths(board, reason):
    if reason == "book_stale":
        for q in board.prices:
            q["seen_at"] = iso(board.now - 1700)
        elapsed = 45
    elif reason == "locked":
        board.rows[0]["event"]["lock_utc"] = iso(board.now + 10)
        elapsed = 11
    else:
        board.rows[0]["offer"]["expires_at"] = iso(board.now + 10)
        elapsed = 11
    assert positives(ask()) == ["over"]
    board.now += elapsed
    assert not positives(ask())
    assert not positives(ask(first=False))


def test_the_same_listing_cards_can_receive_a_new_withdrawal_set(board):
    view = {"at": board.now, "cards": {}, "omit": set(), "payouts": {}}
    listing.LIVE["nba"] = view
    assert positives(ask()) == ["over"]
    listing.LIVE["nba"] = dict(view, omit={board.key})
    assert not positives(ask())


def test_direct_feed_empties_after_a_nonempty_published_revision(board):
    direct = live._CACHE["nba"]
    direct["groups"] = {("fanduel", GAME): (board.now - 5, [row(over=1.40, under=3.05)])}
    assert positives(ask()) == ["over"]
    assert positives(ask()) == ["over"]
    direct["groups"] = {("fanduel", GAME): (board.now - 4, [])}
    assert not positives(ask())
    assert not positives(ask())


def test_a_changed_publication_mid_build_must_not_seed_the_next_quick_open(board, monkeypatch):
    build = ev.build

    def alter(*a, **kw):
        d = build(*a, **kw)
        live._CACHE["nba"]["groups"] = {("fanduel", GAME): (board.now - 2, [])}
        return d
    monkeypatch.setattr(ev, "build", alter)
    ask()
    assert not ev._LAST
    assert not positives(ask())

@pytest.mark.parametrize("league", ["cs2", "lol"])
@pytest.mark.parametrize("reason", ["withdrawn", "feed", "hold", "side", "expiry"])
def test_model_rows_obey_current_esport_board_and_hold_even_on_a_fast_open(board,monkeypatch,league,reason):
    import self_audit
    import workspace_lol
    module = api if league == "cs2" else workspace_lol
    r = dict(rec("a", 11.5, start=iso(board.now + 600)), sport=league)
    r["offer"]["seen_at"] = iso(board.now-3)
    if reason == "expiry":
        r["offer"]["expires_at"] = iso(board.now+4)
    records = [r]
    revision = [1]
    publication = {"body": b"publication a", "index":{}, "feeds":{}, "gen":10}
    monkeypatch.setattr(module, "_SNAP", publication)
    monkeypatch.setattr(self_audit,"gen",lambda:revision[0])
    monkeypatch.setattr(books, "records",lambda srv, lg: (records,publication) if lg==league else (None,None))
    def read(fast):
        q = {"app":"prizepicks","entry":"flex","n":"6","open":"1" if fast else ""}
        st, body = ev.shared(server, q, {league:True})
        assert st==200
        return json.loads(body)["model_only"]
    assert len(read(True)) == 2
    if reason == "withdrawn":
        publication.update(body=b"publication b", gen=11)
        records.clear()
    elif reason == "feed":
        publication["feeds"] = {"prizepicks":{"state":"stale"}}
    elif reason == "hold":
        revision[0]+=1
        records[0] = dict(r,scout={})
    elif reason == "side":
        publication.update(body=b"publication b", gen=11)
        r["offer"]["suspended"] = True
    else:
        board.now+=4
    assert not read(True) and not read(False)


def test_first_delivery_is_rechecked_when_a_price_was_withdrawn_while_building(board,monkeypatch):
    calls=[]
    build=ev.build
    def alter(*args, **kwargs):
        response = build(*args,**kwargs)
        calls.append(1)
        if len(calls)==1:
            live._CACHE["nba"]["groups"] = {("fanduel",GAME):(board.now-2,[])}
        return response
    monkeypatch.setattr(ev,"build",alter)
    assert not positives(ask())
    assert len(calls) == 2


def test_a_slow_open_cannot_serve_a_cached_line_that_just_locked(board,monkeypatch):
    board.rows[0]["event"]["lock_utc"] = iso(board.now+4)
    assert positives(ask())
    shared=server.shared
    def slow(key, *args, **kw):
        response=shared(key,*args,**kw)
        if key[0]=="ws_ev_last":
            board.now+=5
        return response
    monkeypatch.setattr(server,"shared",slow)
    assert not positives(ask())


def test_comparison_examples_may_not_outlast_their_quotes(board):
    ref={"offer_until":iso(board.now+86),"comparisons":[{"expires_at":iso(board.now+7)},{"expires_at":iso(board.now+37)}]}
    assert ev._reuse_until({"as_of":iso(board.now), "research_lines":[ref]})==board.now+7
