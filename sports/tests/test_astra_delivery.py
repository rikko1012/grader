"""Real board quote, member adapter and slip admission boundaries, without network."""
from datetime import timedelta

import pytest
import grade_every
import workspace_sports as ws
from sports import board_view, containment, snapshots
from sports.model import astra, chance_cap
from sports.slips import pool
from sports.tests import slip_world as w


_SHIPPED = dict(containment.OWNER_RELEASE)


def test_cap_only_changes_conditional_chance():
    on = {"SPORTS_CHANCE_CAP": "1"}
    prior = dict(po=.072, pu=.008, pp=.92, v="pc-1:x", raw=[.06,.02,.92], calfb="test")
    capped = chance_cap.apply_to_view("nba", "steals", .06, .02, .92, prior, env=on)
    assert capped["pp"] == .92 and capped["po"] == pytest.approx(.068)
    assert capped["pu"] == pytest.approx(.012)
    assert capped["raw"] == prior["raw"] and capped["calfb"] == "test" and prior["po"] == .072
    assert chance_cap.apply_to_view("nba","blocks",.2,.1,.7,env=on) is None
    assert chance_cap.apply_to_view("nba","blocks",.9,.1,.7,env=on) is None
    assert chance_cap.apply_to_view("nba","blocks",float("nan"),.1,0,env=on) is None


def _quote(stat="points", platform="underdog"):
    o = w.offer(1, "H1", 1, stat=stat, platform=platform)
    q = snapshots.offer_view("offer:1", o, {"revision":1})
    m = {"k": f"{o.event_id}|p1|{stat}|full_game", "e": o.event_id,
         "pid": o.player_id, "n":"Sample Player", "st":stat, "cap":"research_only"}
    return o, q, m


@pytest.mark.parametrize("platform", ["underdog", "prizepicks"])
def test_same_clock_controls_sports_web_and_pool(monkeypatch, platform):
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","1")
    o, q, m = _quote(platform=platform)
    at = w.NOW + timedelta(minutes=5)
    signal = dict(ln="over", gr="A", u=1)
    q.update(x=signal, forecast_id="fc1")
    compact = snapshots.compact_quote(q)
    assert compact["source_ttl"] == 600
    doc = {"fc":{"fc1":{"m":"sm-1","po":.7,"pu":.3,"pp":0,"mu":22}}}
    for age in (599, 600, 601, -1):
        clock = at + timedelta(seconds=age-600)
        now = clock.isoformat().replace("+00:00","Z")
        held = age < 0 or age >= 600
        x, code = board_view.price_age_hold("nba",signal,platform,w.OBS,now)
        assert (code == "price_old") == held
        row, due = ws.price_age_hub("nba", compact, clock)
        rec, _ = ws.record_of("nba",doc,m,row,{})
        assert rec["offer"]["expires_at"] == "2026-10-23T20:10:00Z"
        if held:
            assert x["wh"] and not rec["scout"]["grade"] and not rec["scout"]["units"]
        else:
            assert due == at.timestamp()
        why, _ = pool._early("offer:1",o,platform,{o.event_id:w.ev(1)}, {},clock,now)
        assert bool(why) == held
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","0")
    assert "source_ttl" not in snapshots.compact_quote(q)
    assert board_view.price_age_hold("nba",signal,platform,w.OBS,at.isoformat()) == (signal,None)


@pytest.mark.parametrize("units", ["0", "1"])
def test_existing_research_reaches_member_without_view_or_funding(monkeypatch, units):
    monkeypatch.setenv("SCOUT_UNITS_ALL",units)
    monkeypatch.setenv("SCOUT_GRADE_EVERY","1")
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS","1")
    o, q, m = _quote("pra")
    row = dict(key=m["k"], event_id=o.event_id, player_id=o.player_id, quotes=[q],
               scope="full_game", stat="pra", capability="research_only")
    games = [dict(event_id=str(i), start_utc=f"2026-10-0{i}T00:00:00Z",
                  participation="played",values={"pra":20+i}) for i in (3,2,1)]
    view = board_view.player_rows([row],games)[m["k"]]
    astra.attach_research("nba",row,view,w.NOW)
    rec, _ = ws.record_of("nba",{},m,snapshots.compact_quote(q),{})
    assert rec["point_estimate"] == view["point"]
    assert rec["research_only"] and rec["slip_ok"] is False
    assert rec["scout"]["p_side"] is None and rec["scout"]["units"] == 0
    shown = grade_every.view(rec, now=w.NOW.timestamp())
    assert shown["scout"]["units"] == 0 and not shown["slip_ok"]
    why, _ = pool._early("offer:1",o,o.platform,{o.event_id:w.ev(1)}, {},w.NOW,w.NOW.isoformat())
    assert "not gradable" in why
    for bad in (dict(promotional=True),dict(scope="first_half"),dict(sides=[]),
                dict(forecast_id="x"),dict(x={"b":"av_out"}),dict(availability="closed")):
        other = dict(q, **bad)
        other.pop("astra_point",None)
        astra.attach_research("nba",dict(row,quotes=[other]),view,w.NOW)
        assert "astra_point" not in other



@pytest.mark.parametrize("cached",[True,False])
def test_forward_only_reads_current_confirmed_quotes(monkeypatch,cached):
    from types import SimpleNamespace
    from sports.model import forward
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","1")
    monkeypatch.setattr(forward,"now_utc",lambda: "2026-10-23T20:10:00Z")
    db = object()
    seen = {"expired":w.OBS, "renewed":"2026-10-23T20:09:00Z", "future":"2026-10-23T20:11:00Z"}
    o = w.offer(1,"H1",1)
    window = SimpleNamespace(db=db,league="nba",read=lambda *a:[(rid,o) for rid in seen],
                             times=lambda rid:(seen[rid],None)) if cached else None
    monkeypatch.setattr(snapshots,"_slate_offers",lambda *a:[(rid,o,{"last_seen_at":at}) for rid,at in seen.items()])
    def current():
        return [k for k,_ in forward._slate_offers(db,"nba",[o.event_id],window=window)]
    assert current() == ["renewed"]
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE","0")
    assert current() == list(seen)


@pytest.mark.parametrize("pipeline", ["0", "1"])
@pytest.mark.parametrize("projector", ["0", "1"])
def test_independent_compact_display_obeys_earliest_expiry(monkeypatch, pipeline, projector):
    monkeypatch.setenv("SPORTS_UNLOCK_ALL_PROPS", "1")
    monkeypatch.setenv("SPORTS_UNIVERSAL_PROJECTOR", projector)
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE", pipeline)
    o, q, m = _quote("pra")
    ev = w.ev(1)
    row = dict(key=m["k"], event_id=o.event_id, player_id=o.player_id, quotes=[q],
               scope="full_game", stat="pra", capability="research_only")
    games = [dict(event_id=str(i), start_utc=f"2026-10-0{i}T00:00:00Z",
                  participation="played",values={"pra":20+i}) for i in (3,2,1)]
    view = board_view.player_rows([row], games)[m["k"]]
    due = w.NOW + timedelta(seconds=41)
    q.update(lock_utc=due.isoformat(), expires_at=(due+timedelta(seconds=10)).isoformat())
    astra.attach_research("nba", row, view, w.NOW, ev)
    compact = snapshots.compact_quote(q)
    assert compact["source_ttl"] == 341 and compact["astra_point"] == view["point"]
    fresh, refresh = ws.price_age_hub("nba", compact, due-timedelta(seconds=1))
    assert fresh is compact and refresh == due.timestamp()
    closed, _ = ws.price_age_hub("nba", compact, due)
    rec, _ = ws.record_of("nba", {}, m, closed, {})
    assert not rec.get("point_estimate") and not rec["scout"]["units"]
    astra.attach_research("nba", row, view, due, ev)
    assert "astra_point" not in q
    for bad in (dict(last_seen_at=(w.NOW-timedelta(seconds=601)).isoformat()),
                dict(observed_at=due.isoformat()), dict(listed_start_utc=w.NOW.isoformat()),
                dict(player_id="unrelated"), dict(stat="points"), dict(hold="role"),
                dict(platform="underdog",variant="standard")):
        other = dict(q, **bad)
        astra.attach_research("nba", dict(row, quotes=[other]), view, w.NOW, ev)
        assert "astra_point" not in other
    astra.attach_research("nba", row, dict(view, to10=w.NOW.isoformat()), w.NOW, ev)
    assert "astra_point" not in q
    astra.attach_research("nba", row, view, w.NOW, w.ev(2))
    assert "astra_point" not in q


@pytest.mark.parametrize("league,stat", [("nba","points"), ("nfl","rec")])
@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
@pytest.mark.parametrize("pipeline", ["0","1"])
def test_ordinary_pickem_earliest_lock(monkeypatch, league, stat, book, pipeline):
    """A fresh cf-2 read whose book stops before the game. Re-reading cannot unlock it."""
    from datetime import datetime
    from sports import containment, picks, store
    monkeypatch.setattr(containment, 'OWNER_RELEASE', _SHIPPED)   # conftest turns off both leagues
    from sports.contracts import utc
    monkeypatch.setenv("SPORTS_AUTO_PIPELINE", pipeline)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    before = w.NOW - timedelta(seconds=1)
    start = utc(w.NOW + timedelta(minutes=20))
    early = utc(w.NOW)
    ev = w.ev(1, start=start, league=league)
    o = w.offer(1, "H1", 1, stat=stat, league=league, platform=book, start=early)
    with store.opened() as con:
        store.put(con, ev)
        rid, f = w.put_leg(con, o, p=.7, grade="A", model="sm-1")
        item = dict(platform=book, record_id=rid, side="over", forecast_id=f.forecast_id)
        assert picks.check(con, item, now=before)["start_utc"] == start
        with pytest.raises(picks.Refused) as caught:
            picks.check(con, item, now=w.NOW)
        assert caught.value.code == "started"

    def evaluate(clock):
        return pool._evaluate(rid,o,book,{o.event_id:ev},{rid:utc(before)},{rid:[f]},clock,utc(clock),"member")
    why, leg = evaluate(before)
    assert why is None and leg["start_utc"] == early
    assert evaluate(w.NOW) == ("started / locked", None)

    q = snapshots.offer_view(rid, o, {"revision":1, "last_seen_at":utc(before)})
    q.update(x=dict(v="cf-2", ln="over", gr="A", u=1), forecast_id=f.forecast_id)
    m = dict(k=f"{o.event_id}|p1|{stat}|full_game",e=o.event_id,pid=o.player_id,n=o.player_name,st=stat,cap="supported")
    doc = dict(events={o.event_id:dict(start_utc=start)},
               fc={f.forecast_id:dict(m="sm-1",po=.7,pu=.3,pp=0,mu=22,at=w.OBS)})
    compact = snapshots.compact_quote(q)
    fresh, due = ws.price_age_hub(league,compact,before)
    assert fresh is compact and due == w.NOW.timestamp()
    rec, x = ws.record_of(league,doc,m,fresh,{})
    assert rec["scout"]["grade"] == "A"
    assert rec["event"]["start_utc"] == x["start"] == start
    assert rec["event"]["lock_utc"] == rec["offer"]["expires_at"] == early
    assert grade_every.closed(rec, w.NOW.timestamp())
    assert not grade_every.closed(rec, before.timestamp())
    old, _ = ws.price_age_hub(league,compact,w.NOW)
    held, _ = ws.record_of(league,doc,m,old,{})
    assert not held["scout"]["grade"] and not held["scout"]["units"]
    assert not grade_every.view(held,now=w.NOW.timestamp())["scout"]["grade"]
    # Same event, opposite ordering. Neither a later listing nor a missing one can move kickoff.
    for other in (dict(listed_start_utc=utc(w.NOW+timedelta(hours=1))),
                  dict(listed_time_kind="expected_expiration"), dict(listed_time_kind="unknown"),
                  dict(listed_start_utc=None),dict(listed_start_utc="2026-10-23T20:05:00")):
        sibling, _ = ws.record_of(league,doc,m,snapshots.compact_quote(dict(q,**other)),{})
        assert sibling["event"]["lock_utc"] == start
        assert sibling["offer"]["revision"] == rec["offer"]["revision"]
        if pipeline == "1":
            assert datetime.fromisoformat(sibling["offer"]["expires_at"]) == before + timedelta(seconds=600)
    leg = dict(book=book,row_id=x["rid"],side="over",line=o.line,rev=x["rev"],read_rev=x["read_rev"],shown_p=x["po"])
    snap = dict(index={(book,x["rid"]):x}, feeds={book:dict(state="ok")}, at=before.timestamp())
    monkeypatch.setattr(ws, "snapshot", lambda *a: snap)
    monkeypatch.setattr(ws, "live_check", lambda *a: pytest.fail("locked leg reached provider"))
    result = ws.check_leg(None,leg,league,w.NOW)
    assert not result["ok"] and result["current"]["lock_utc"] == early
    assert result["current"]["start_utc"] == start
    assert any(p["code"] == "locked" for p in result["problems"])


@pytest.mark.parametrize("league,stat", [("nba","points"), ("nfl","rec")])
def test_publication_preserves_only_unlocked_siblings(tmp_path, league, stat):
    import json
    from sports import store, sheets
    from sports.contracts import utc
    early, game = utc(w.NOW), utc(w.NOW + timedelta(minutes=20))
    event = w.ev(1, start=game, league=league)
    with store.opened() as con:
        store.put(con, event)
        rows = []
        for book, listed in (("prizepicks",early),("underdog",game)):
            o = w.offer(1,"H1",1,stat=stat,platform=book,league=league,start=listed)
            rid, _ = w.put_leg(con,o,p=.7,grade="A",model="sm-1")
            rows.append(snapshots.offer_view(rid,o,{"revision":1}))
        for at, expected in ((utc(w.NOW-timedelta(seconds=1)),{"prizepicks","underdog"}), (early,{"underdog"})):
            snapshots.build(con,league,now=at,base=tmp_path,history=False,results=False)
            board = json.loads((tmp_path/league/"board.json").read_text(encoding="utf-8"))
            rows_at = [(m,q) for m in board["markets"] for q in m["q"]]
            assert {q["p"] for _,q in rows_at} == expected
            for m, q in rows_at:
                rec, x = ws.record_of(league,board,m,q,{})
                assert rec["event"]["start_utc"] == x["start"] == game
                assert rec["event"]["lock_utc"] == (early if q["p"]=="prizepicks" else game)
    row = dict(quotes=rows, event_id=event.event_id, scope="full_game",stat=stat,key=f"{event.event_id}|p1|{stat}|full_game")
    assert sheets.headline_line(row,early)[0] == "underdog"
    assert sheets.sheet_markets(dict(markets=[row]), [], "prizepicks",
                                {event.event_id:dict(start_utc=game)},early)[0] == []
