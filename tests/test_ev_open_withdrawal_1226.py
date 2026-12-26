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


@pytest.mark.parametrize("change", ["expiry","withdrawal"])
def test_fit_shouldnt_deliver_superseded_board(board,monkeypatch, change):
    board.rows[0]["event"]["lock_utc"]=iso(board.now+2)
    fitted=[]
    def slow_fit(srv,doc,allowed):
        fitted.append(positives(doc))
        if change=="expiry":
            board.now+=3
        else:
            live._CACHE["nba"]["groups"] = {("fanduel",GAME):(board.now-2,[])}
        return None
    monkeypatch.setattr(ev, "fit_entry", slow_fit)
    q={"app":"prizepicks","open":"1"}
    st,body=ev.shared(server,q,{"nba":True})
    assert st==200 and fitted==[["over"]]
    after=positives(json.loads(ev.shared(server,q,{"nba":True})[1]))
    assert not after
    assert not positives(json.loads(body))

def test_late_waiter_cannot_get_locked_positive(board, monkeypatch):
    board.rows[0]["event"]["lock_utc"]=iso(board.now+2)
    assert positives(ask(first=False))==["over"]
    k=next(k for k in server._RESULTS if k[0]=='ws_pickem_ev')
    monkeypatch.setattr(server,'_INFLIGHT',{})
    hit=server._RESULTS.pop(k)
    class Wait:
        def wait(self, timeout):
            server._RESULTS[k]=hit
            board.now+=3
            server._INFLIGHT.pop(k)
            return True
    server._INFLIGHT[k]=Wait()
    answer=ask(first=False)
    assert not positives(ask(first=False))
    assert not positives(answer)

def test_cold_load_populates_fast_open(board,monkeypatch):
    saved=sports._SNAP.pop("nba")
    records=books.records
    def cold(srv,lg):
        if lg=="nba":sports._SNAP["nba"]=saved
        return records(srv,lg)
    monkeypatch.setattr(books, "records",cold)
    assert positives(ask())==["over"]
    assert ev._LAST

def test_clock_rollback_open(board):
    assert positives(ask())==["over"]
    board.now-=300
    got=positives(ask())
    ev._LEGS.clear();ev._FAIR.clear();server._RESULTS.clear();ev._LAST.clear()
    control=positives(ask())
    assert got==control


def _replace_model(board,gen,*,closed):
    from copy import deepcopy
    board.rows=deepcopy(board.rows)
    board.rows[0]["offer"].update(seen_at=iso(board.now-10),suspended=closed)
    for b in board.prices:b["seen_at"]=iso(board.now-120)
    sports._SNAP["nba"]=dict(board.snapshot, body=json.dumps({"records":board.rows}).encode(),gen=gen)

def test_snapshot_per_minute(board):
    for i in range(5):
        board.now+=60
        _replace_model(board,i,closed=i%2==1)
        before=board.calls.count("nba")
        assert positives(ask())==([] if i%2 else ["over"])
        assert positives(ask())==([] if i%2 else ["over"])
        assert board.calls.count("nba")-before==1
    assert len(ev._LAST)==len(ev._FAIR)==1

def test_same_second_correction(board):
    _replace_model(board,11,closed=False)
    assert positives(ask())==["over"]
    _replace_model(board,11,closed=True)
    assert not positives(ask())

def test_same_timestamp_direct_conflict(board,monkeypatch):
    key=("fanduel",GAME)
    slot=live._CACHE["nba"]
    slot["groups"]={key:(board.now-7,[row(1.4,3.05)])}
    assert positives(ask())==["over"]
    slot["retry"]=0
    def fake(*a,**kw):
        return {"version":"live-1","league":"nba","groups":[{"book":"fanduel","event":GAME,
          "at":iso(board.now-7),"complete":True,"rows":[row(3.05,1.4)]}]},None
    monkeypatch.setattr(sports,"call",fake)
    live._read(server,"nba",board.now)
    assert slot["groups"][key][1]==[]
    assert not positives(ask())

def test_withdrawal_pressure_refuses_old_board(board,monkeypatch):
    assert positives(ask())==["over"]
    live._CACHE["nba"]["groups"]={("fanduel",GAME):(board.now-2,[])}
    monkeypatch.setattr(server,"_build_shared",lambda k,c,**kw:(503,b'{"error":"busy"}'))
    status,body=ev.shared(server,{"app":"prizepicks","entry":"flex","n":"6","open":"1"},{"nba":True})
    assert status==503 and "rows" not in json.loads(body)

@pytest.mark.parametrize("lag",[0,1])
def test_late_materialization_does_not_replace_newer_revision(board,monkeypatch,lag):
    # A had already obtained the old NBA snapshot, then stalled while reading NFL.
    # B finishes a later revision before A ever starts materializing.
    _replace_model(board,21,closed=False)
    raw=books.records
    finished=[]
    def records(srv,sport):
        if sport=="nfl" and not finished:
            finished.append(True)
            _replace_model(board,22,closed=True)
            token,legs=ev._legs(server)
            assert not legs
            finished.append(token)
            board.now+=lag
        return raw(srv,sport)
    monkeypatch.setattr(books,"records",records)
    outer,_=ev._legs(server)
    assert outer!=finished[-1]
    assert ev._LEGS["v"][0]==finished[-1]

def test_negative_age_materialization(board):
    assert positives(ask())==["over"]
    board.now-=300
    legs=ev._legs(server)[1]
    assert all(leg["_unavailable"] for leg in legs)

def test_future_fair_results(board):
    assert positives(ask())==["over"]
    stamp=board.now-300
    params=ev.params({"app":"prizepicks","entry":"flex","n":"6"})
    served=ev.build(server, params, {"nba":True}, now=stamp)
    ev._FAIR.clear()
    fresh=ev.build(server, params, {"nba":True}, now=stamp)
    assert positives(served)==positives(fresh)


@pytest.mark.parametrize("left",[1,2,3])
def test_one_aging_quote_cannot_break_fresh_legs(board,left):
    from tests.test_pickem_ev import rec,book
    r2=rec("other",13.5,start=iso(board.now+3600))
    r2["offer"]["seen_at"]=iso(board.now-10)
    board.rows.append(r2)
    key=("prizepicks",r2["offer"]["offer_id"])
    active=[book(b,13.5,1.4,3.05,120) for b in ("fanduel","betrivers")]
    board.snapshot["index"][key]={"books":(active,[]),"st":"points"}
    for q in board.prices:q["seen_at"]=iso(board.now-ev.price_limits()["sportsbook"]+left)
    status,body=ev.shared(server,{"app":"prizepicks","entry":"flex","n":"6","open":"1"},{"nba":True})
    assert status==200
    assert "Player other" in {r["player"] for r in json.loads(body)["rows"]}

def test_cold_with_preloaded_prices(board,monkeypatch):
    live._CACHE["nba"]["groups"]={("fanduel",GAME):(board.now-7,[row(1.4,3.05)])}
    saved=sports._SNAP.pop("nba")
    records=books.records
    def cold(srv,lg):
        if lg=="nba":sports._SNAP["nba"]=saved
        return records(srv,lg)
    monkeypatch.setattr(books, "records",cold)
    assert positives(ask())==["over"]
    assert ev._LAST


def test_feed_status_stays_bound_to_legs_during_cross_sport_scan(board,monkeypatch):
    from tests.test_pickem_ev import snap
    import workspace_market_research as research
    board.snapshot["feeds"]={"prizepicks":{"state":"stale"}}
    calls=[]
    prior=ev._priced
    raw=books.records
    def race(*args,**kw):
        result=prior(*args,**kw)
        assert ev._LEGS["v"][3][("nba","prizepicks")]=="stale"
        new=sports._SNAP["nfl"]=snap([])
        monkeypatch.setattr(books,"records",lambda srv,lg:([],new) if lg=="nfl" else raw(srv,lg))
        ev._legs(server)
        return result
    monkeypatch.setattr(ev,"_priced",race)
    monkeypatch.setattr(research,"inventory",lambda sport,*a:calls.append(sport) or [])
    answer=ask()
    assert (answer["app_status"],calls)==({"nba":"stale"},[])

def test_staggered_expiries_while_one_healthy_game_remains(board,monkeypatch):
    from tests.test_pickem_ev import rec,book
    for uid,left in [("next",4),("lasting",500)]:
        r=rec(uid,13.5,start=iso(board.now+3600))
        r["offer"]["seen_at"]=iso(board.now-10)
        board.rows.append(r)
        key=("prizepicks",r["offer"]["offer_id"])
        prices=[book(b,13.5,1.4,3.05,ev.price_limits()["sportsbook"]-left) for b in ("fanduel","betrivers")]
        board.snapshot["index"][key]={"books":(prices,[]),"st":"points"}
    for q in board.prices:q["seen_at"]=iso(board.now-ev.price_limits()["sportsbook"]+2)
    raw=ev.build
    def slow(*args,**kw):
        d=raw(*args,**kw)
        board.now+=2
        return d
    monkeypatch.setattr(ev,"build",slow)
    status,body=ev.shared(server,{"app":"prizepicks","entry":"flex","n":"6","open":"1"},{"nba":True})
    assert status==200
    assert {r["player"] for r in json.loads(body)["rows"]}=={"Player lasting"}


@pytest.mark.parametrize("first",[True,False])
def test_unopened_app_chip_excludes_expired_game(board,first):
    board.rows[0]["event"]["lock_utc"]=iso(board.now+2)
    def unopened():
        status,body=ev.shared(server,{"app":"underdog","entry":"standard","n":"2","open":"1" if first else ""},{"nba":True})
        assert status==200
        return json.loads(body)["plays"]["prizepicks"]
    assert unopened()==1
    board.now+=3
    actual=unopened()
    ev._LEGS.clear();ev._FAIR.clear();server._RESULTS.clear();ev._LAST.clear()
    assert actual==unopened()==0


def test_other_chip_count_only_covers_eligible_underdog_sides(board):
    from tests.test_pickem_ev import rec,book
    for uid,left,mult in [("closed",2,1.0),("later",2400,1.0),("modified",2400,1.04)]:
        r=rec(uid,13.5,app="underdog",mult=mult,start=iso(board.now+3600))
        r["offer"]["seen_at"]=iso(board.now-10)
        r["event"]["lock_utc"]=iso(board.now+left)
        board.rows.append(r)
        key=("underdog",r["offer"]["offer_id"])
        active=[book(b,13.5,1.4,3.05,120) for b in ("fanduel","betrivers")]
        board.snapshot["index"][key]={"books":(active,[]),"st":"points"}
    doc = ask()
    assert doc["plays"]["underdog"] == 2
    losses = doc["play_expiries"]["underdog"]
    assert losses[0] == [board.now + 2, 1]
    assert sum(count for end, count in losses) == 2
    board.now += 3
    after = ask()
    assert after["plays"]["underdog"] == 1
    assert after["play_expiries"]["underdog"] == losses[1:]


def test_off_tab_counts_share_a_single_timer_per_deadline():
    counts = ev._Plays()
    counts.windows["prizepicks"] = [105, 105, 103, 105]
    assert counts.expiries() == {"prizepicks": [(103, 1), (105, 3)]}


@pytest.mark.parametrize("age",[ev.LAST_S+1,-120])
def test_automatic_fit_rechecks_suspended_clock_despite_fresh_manual_same_view(board,monkeypatch,age):
    import smoke_ns
    # A custom refresh can republish the same 6-pick answer while the automatic
    # entry choice has expired, or was made before a wall clock correction.
    ev._FIT[("prizepicks",("nba",),smoke_ns.active())]=(board.now-age,"flex",6)
    assert positives(ask())==["over"]
    calls=[]
    monkeypatch.setattr(ev,"fit_entry",lambda *a:calls.append(1) or ("flex",3))
    st,body=ev.shared(server,{"app":"prizepicks","open":"1"},{"nba":True})
    assert st==200
    assert (calls,json.loads(body)["n"])==([1],3)
