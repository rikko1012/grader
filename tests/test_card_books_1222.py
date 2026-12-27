"""bl-1222 (owner 2026-12-22: "sportsbooks count as dfs books ... on player cards here line is better at"): every book's line for one
prop on its card (card_books), the board's own count and best line, and one sportsbook pick tracked (book_track). Fixture data only."""
import json
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

import book_track
import card_books as cb
import public_record
import review_ask
import workspace_api
import workspace_books as wb
import workspace_market_edge as wme
from tests.test_market_edge import board  # noqa: F401
from tests.test_pickem_ev import book, rec, snap
from tests.test_workspace_all_sports import call, env, get, idem, mine, past, recs, track  # noqa: F401
from tests.workspace_other_fixture import leg, market, quote

ROOT = Path(cb.__file__).parent
NOW = 1_800_000_000.0


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def ln(name, line, over=None, under=None, kind="sportsbook", pk="decimal", end=NOW + 900, main=True, lt="standard"):
    s = lambda v: None if v is False else {"offered": True, "price": v}            # noqa: E731
    return {"book": name, "book_label": name.title(), "kind": kind, "line": line, "line_type": lt, "price_kind": pk, "over": s(over),
            "under": s(under), "seen_at": iso(NOW - 60), "expires_at": iso(end), "id": None, "main": main, "_end": end}


@pytest.fixture(autouse=True)
def clean():
    for d in (cb._IDX, cb._EXTRA, cb._BOARD, cb._TAIL):
        d.clear()
    yield
    for d in (cb._IDX, cb._EXTRA, cb._BOARD, cb._TAIL):
        d.clear()


# ---------------------------------------------------------------------------------------------------------------- better line
def test_the_higher_line_is_better_for_an_under_and_the_lower_for_an_over():
    xs = [ln("fanduel", 7.5, 1.9, 1.9), ln("bovada", 6.5, 1.8, 2.0), ln("prizepicks", 6.5, kind="app", pk="multiplier")]
    under, over = cb.rank(xs, "under", NOW), cb.rank(xs, "over", NOW)
    assert (under[2]["kind"], under[2]["book"], under[2]["line"]) == ("better", "fanduel", 7.5) and under[0][0]["book"] == "fanduel"
    assert over[2]["line"] == 6.5 and set(over[2]["books"]) == {"bovada", "prizepicks"}


def test_on_one_line_the_better_price_wins_and_only_sportsbook_odds_are_compared():
    xs = [ln("fanduel", 7.5, 1.83, 1.95), ln("betrivers", 7.5, 1.95, 1.83), ln("sleeper", 7.5, 3.0, 3.0, kind="app", pk="multiplier"),
          ln("novig", 7.5, 0.4, 0.5, kind="exchange", pk="ask")]
    mains, _, v = cb.rank(xs, "over", NOW)
    assert v["kind"] == "same" and v["price"]["book"] == "betrivers" and mains[0]["book"] == "betrivers"
    assert cb.rank(xs, "under", NOW)[2]["price"]["book"] == "fanduel"
    assert "price" not in cb.rank(xs[2:], "over", NOW)[2]                 # a multiplier and an exchange price are never compared


def test_goblins_ladders_wide_exchanges_and_closed_sides_are_never_called_better():
    std = ln("fanduel", 20.5, 1.9, 1.9)
    for x in (ln("prizepicks", 15.5, kind="app", pk="multiplier", lt="goblin"), ln("hardrockbet", 10.5, 1.02, 9.0, lt="alternate"),
              ln("novig", 18.5, 0.9, 0.5, kind="exchange", pk="ask"), ln("underdog", 19.5, False, 1.2, kind="app", pk="multiplier"),
              ln("sleeper", 19.5, 3.4, 1.2, kind="app", pk="multiplier")):
        v = cb.rank([std, x], "over", NOW)[2]
        assert v is None or v["book"] == "fanduel", x["book"]
    assert cb.rank([std, ln("bovada", 15.5, 1.1, 6.0, main=False)], "over", NOW)[2]["kind"] == "only"


def test_an_expired_quote_is_gone_from_the_order_and_the_verdict():
    xs = [ln("fanduel", 6.5, 1.9, 1.9, end=NOW - 1), ln("bovada", 7.5, 1.9, 1.9)]
    mains, _, v = cb.rank(xs, "over", NOW)
    assert [x["book"] for x in mains] == ["bovada"] and v["kind"] == "only"


def test_a_missing_price_is_none_never_zero_and_a_quote_without_a_time_is_never_shown():
    r = rec("p1", 7.5, app="fanduel")
    r["offer"].update(over={"offered": True, "price": 0}, under={"offered": False, "price": 1.9}, seen_at=iso(time.time()))
    x = cb.line_of(r, "decimal")
    assert x["over"] == {"offered": True, "price": None} and x["under"] is None
    r["offer"]["seen_at"] = None
    assert cb.line_of(r, "decimal")["_end"] == 0.0


def test_the_chance_on_a_row_is_the_records_own_printed_chance_and_a_held_one_is_not_sent():
    r = rec("p1", 7.5, app="fanduel", p_over=0.6123, p_under=0.3877)
    r["offer"]["seen_at"] = iso(time.time())
    assert cb.line_of(r, "decimal")["p_over"] == 0.6123
    r["scout"]["shown"] = {"basis": "excl_push", "p_over": 0.65, "p_under": 0.35, "p_push": 0.1}
    assert cb.line_of(r, "decimal")["p_over"] == 0.65
    r["scout"]["chance_withheld"] = True
    assert "p_over" not in cb.line_of(r, "decimal")


# --------------------------------------------------------------------------------------------------------------------- collect
def test_only_the_same_player_stat_and_period_share_a_prop(board):
    recs_, s = wb.records(None, "nba")
    idx = cb.collect(None, "nba", recs_, s, time.time())
    pk = wme.prop_key(board[0][0])
    assert {(x["book"], x["line"]) for x in idx[pk]} >= {("underdog", 6.5), ("prizepicks", 7.5), ("fanduel", 6.5), ("betrivers", 6.5)}
    assert all(k.split("|")[1:3] == [x["player"].split()[-1], x["stat"]] for k, xs in idx.items() for x in xs)
    stale = next(k for k in idx if "|p4|" in k)
    assert {x["book"] for x in idx[stale]} == {"prizepicks"}                 # an hour-old price is not a current one


def test_the_board_counts_every_book_and_names_the_best_line(board, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    old = wme.build(None, "nba")[1]["props"]
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "1")

    class Srv:
        def shared(self, key, compute, **k):
            return compute()
    st, d = wme.build(Srv(), "nba")
    pk = wme.prop_key(board[0][0])
    assert st == 200 and d["props"][pk]["n"] == 4 and d["props"][pk]["over"]["line"] == 6.5 and d["props"][pk]["under"]["line"] == 7.5
    p3 = next(k for k in d["props"] if "|p3|" in k)
    assert d["props"][p3]["n"] == 2 >= (old.get(p3) or {"n": 0})["n"]           # PrizePicks and the sportsbook are two books


def test_a_short_quote_leaves_the_board_with_what_replaces_it():
    xs = [ln("novig", 6.5, 0.5, 0.52, kind="exchange", pk="ask", end=NOW + 100), ln("fanduel", 7.5, 1.9, 1.9, end=NOW + 1500),
          dict(ln("prizepicks", 7.5, kind="app", pk="multiplier", end=NOW + 9000), id="pp1")]
    d = cb.summarise({}, {"p": xs}, NOW)["p"]
    assert d["over"]["book"] == "novig" and d["over"]["line"] == 6.5 and d["expires_at"] == iso(NOW + 100)
    assert [x["line"] for x in d["after_expiry"]["over"]] == [7.5] and d["under"]["line"] == 7.5 and d["n"] == 3


def test_the_board_keeps_its_summary_when_the_index_cannot_be_read(board):
    assert wme.build(None, "nba")[1]["props"]                                    # no shared cache to read from: the old answer


def test_off_switch(env, monkeypatch):
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "0")
    assert get(env, "card-lines?sport=nba&prop=a|b|c|d")[0] == 404
    assert "card_lines" not in get(env, "me")[1]["features"]
    import ui_v3
    assert b"V.bookLines=" not in ui_v3.bundle("member.js").replace(b" ", b"")
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "1")
    assert get(env, "me")[1]["features"]["card_lines"] is True and b"V.bookLines=" in ui_v3.bundle("member.js").replace(b" ", b"")


# ------------------------------------------------------------------------------------------------------- the card and one pick
def towns(env):
    # as on the live board: a sportsbook row has no forecast of its own, its chance is read at its line from the pick'em offer's forecast
    env.sports.boards["nba"][0]["markets"][0]["q"][2]["lr"] = {"f": "fc-aaaaaaaa00000002", "ln": 20.5, "po": 0.4412, "pu": 0.5588, "pp": 0.0}
    r = recs(env, "nba")
    prop = wme.prop_key(r[("Karl Anders", "underdog")])
    st, d = get(env, "card-lines?sport=nba&prop=" + prop.replace("|", "%7C"))
    assert st == 200, d
    return r, prop, d


def test_the_card_answer_over_http(env):
    _, prop, d = towns(env)
    by = {x["book"]: x for x in d["lines"]}
    assert {"prizepicks", "underdog", "fanduel"} <= set(by) and d["books"] == len({x["book"] for x in d["lines"] if x["main"]})
    assert by["fanduel"]["kind"] == "sportsbook" and by["fanduel"]["over"]["price"] == 1.91 and by["fanduel"]["seen_at"]
    assert by["fanduel"]["track"] is True and "track" not in by["prizepicks"] and "track" not in by["underdog"]
    assert not any(k.startswith("_") for x in d["lines"] for k in x)
    assert get(env, "card-lines?sport=nba&prop=x")[0] == 400
    assert get(env, "card-lines?sport=nba&prop=" + prop, user=None)[0] in (401, 404)


def press(env, at, **kw):
    return call(env, "POST", "card-track", dict({"sport": "nba", "prop": at, "book": "fanduel", "side": "under", "line": 20.5, "idem": idem()}, **kw))


def test_a_sportsbook_pick_is_saved_and_settles_at_its_own_line_from_the_official_value(env):
    _, prop, d = towns(env)
    key = idem()
    st, out = press(env, prop, idem=key)
    assert st == 200 and press(env, prop, idem=key)[1]["receipts"] == out["receipts"]            # the same press, one receipt
    st, again = press(env, prop)
    assert st == 409 and again["text"] == "You already tracked this pick."
    m = mine(env)
    r, = m["receipts"]
    x = next(x for x in d["lines"] if x["book"] == "fanduel")
    assert (r["platform"], r["platform_label"], r["side"], r["line"], r["status"]) == ("fanduel", "FanDuel", "under", 20.5, "pending")
    assert r["displayed_p"] == pytest.approx(x["p_under"], abs=1e-4) and r["book_price"] == 1.91 and r.get("units") is None
    assert m["slips"][0]["entry_type"] == "single" and m["slips"][0]["platform"] == "fanduel"
    import workspace_rechecks
    with workspace_api.store().reader() as con:                                  # a late correction still finds it after its leg is archived
        w, rc = dict(con.execute("SELECT * FROM leg_watch").fetchone()), con.execute("SELECT * FROM receipts").fetchone()
    w["ref"] = json.loads(w["ref"])
    assert rc["forecast_id"] in ("fc-aaaaaaaa00000001", "fc-aaaaaaaa00000002") and workspace_rechecks.same_leg(rc, w)
    assert not workspace_rechecks.same_leg(rc, dict(w, ref=dict(w["ref"], book="betrivers")))
    past(env)
    # the box score is held by a pick'em offer of the same prop; its own line may differ, the pick is asked at 20.5
    asked = []
    real = env.sports.route

    def route(path, q):
        if path == "/api/sports/slips/settle":
            asked.extend(json.loads(q["slip"])["legs"])
        return real(path, q)
    env.sports.route = route
    for k in ("ud:1", "pp:1"):
        env.sports.settled[(k, "under")] = {"status": "win", "value": 18.0, "settlement_id": "st-1", "revision": 1}
    assert workspace_api.store().settle_once()["first"] == 1
    assert asked and asked[0]["platform"] in ("underdog", "prizepicks") and asked[0]["line"] == 20.5
    r, = mine(env)["receipts"]
    assert r["status"] == "hit" and r["final"] == 18.0


def test_a_single_pick_is_never_a_slip_on_the_public_record_or_a_review_ask(env):
    _, prop, _ = towns(env)
    assert press(env, prop)[0] == 200
    assert public_record.slip_rows(str(workspace_api.store().path)) == []
    st = workspace_api.store()
    with st.reader() as con:
        member = con.execute("SELECT member FROM slips").fetchone()[0]
    assert review_ask.read_member(st, member)[0] in ([], {}, None) or not list(review_ask.read_member(st, member)[0])


def test_pickem_slips_keep_their_own_rules(env):
    r, prop, _ = towns(env)
    assert press(env, prop, book="underdog")[0] == 404 and press(env, prop, book="prizepicks")[0] == 404
    st, doc = track(env, [leg(r[("Karl Anders", "fanduel")], "under")], "fanduel")
    assert st == 400                                                             # a sportsbook line is never an entry leg
    assert mine(env)["receipts"] == []
    assert press(env, prop)[0] == 200                                            # a single at a book never blocks the same prop on a slip
    legs = [leg(r[("Karl Anders", "underdog")], "under"), leg(r[("Reed Lean", "underdog")], "over")]
    assert track(env, legs, "underdog", "standard")[0] == 200
    m = mine(env)
    assert sorted((s["platform"], s["entry_type"]) for s in m["slips"]) == [("fanduel", "single"), ("underdog", "standard")]


def test_a_book_whose_rules_differ_or_were_not_read_is_never_tracked():
    x = ln("fanduel", 20.5, 1.9, 1.9)
    assert book_track._can(x, "over", NOW, "nba") and book_track._can(dict(x, line=20.0), "over", NOW, "nfl")
    assert not book_track._can(dict(x, line=20.0), "over", NOW, "nba")           # FanDuel NBA: what a tie does was not read
    for bk in ("bovada", "pointsbet_au", "thunderpick"):
        assert not book_track._can(dict(x, book=bk), "over", NOW, "nba") and not book_track._can(dict(x, book=bk), "over", NOW, "nfl")


@pytest.mark.parametrize("sport", ["cs2", "lol"])
def test_the_esports_cards_answer_with_their_apps(env, sport):
    st, doc = get(env, f"board?sport={sport}")
    r = next(r for r in doc["records"] if r["event"]["status"] != "started")
    st, d = get(env, f"card-lines?sport={sport}&prop=" + wme.prop_key(r).replace("|", "%7C").replace(" ", "%20"))
    assert st == 200 and r["offer"]["platform"] in {x["book"] for x in d["lines"]} and not any(x.get("track") for x in d["lines"])


@pytest.mark.parametrize("bad", [{"line": 21.5}, {"book": "bovada"}, {"prop": "nba:espn:1|x|points|full_game"}])
def test_a_line_that_is_not_there_is_refused_in_words(env, bad):
    _, prop, _ = towns(env)
    st, d = press(env, prop, **bad)
    assert st == 409 and d["text"] == book_track.GONE and mine(env)["receipts"] == []


@pytest.mark.parametrize("bad", [{"side": "both"}, {"line": True}, {"line": "20.5"}, {"idem": "x"}, {"prop": 3}])
def test_a_malformed_press_is_refused(env, bad):
    assert press(env, towns(env)[1], **bad)[0] == 400


def test_no_button_when_grader_has_no_chance_at_that_line(env):
    env.sports.boards["nba"][0]["markets"][0]["q"][2].update(f=None, l=22.5)
    r = recs(env, "nba")
    _, d = get(env, "card-lines?sport=nba&prop=" + wme.prop_key(r[("Karl Anders", "fanduel")]).replace("|", "%7C"))
    x = next(x for x in d["lines"] if x["book"] == "fanduel" and x["line"] == 22.5)
    assert "p_over" not in x and "track" not in x


def test_no_button_without_a_pickem_offer_to_settle_from(env):
    doc, _ = env.sports.boards["nba"]
    doc["markets"].append(market("nba", "nba:espn:1", "nba:player:espn:309", "Only Book", "G", "NYK", "nba:team:espn:NYK", "points",
                                 [quote("fanduel", "fd:9", 9.5, "fc-aaaaaaaa00000001", decimal=[1.9, 1.9])]))
    r = recs(env, "nba")
    prop = wme.prop_key(r[("Only Book", "fanduel")])
    _, d = get(env, "card-lines?sport=nba&prop=" + prop.replace("|", "%7C"))
    assert d["lines"] and not any(x.get("track") for x in d["lines"])
    assert press(env, prop, line=9.5)[0] == 409


# ------------------------------------------------------------------------------------------------------------------------ load
def test_700_cards_at_once_cost_one_collection(env, monkeypatch):
    _, prop, _ = towns(env)
    import server
    n, lock, real = [0], threading.Lock(), cb.collect

    def slow(*a):
        with lock:
            n[0] += 1
        time.sleep(0.05)
        return real(*a)
    monkeypatch.setattr(cb, "collect", slow)
    server._RESULTS.clear()
    with ThreadPoolExecutor(64) as pool:
        out = list(pool.map(lambda _: cb.card(server, "nba", prop)[0], range(700)))
    assert set(out) == {200} and n[0] <= 2


# ------------------------------------------------------------------------------------------------------------------------ text
NODE = r"""
const B=require(process.argv[1]);const now=Date.parse('2026-12-23T02:00:00Z');
const odds=d=>d>=2?'+'+Math.round((d-1)*100):'\u2212'+Math.round(100/(d-1));
const L=(book,line,o,u,x)=>Object.assign({book,book_label:book[0].toUpperCase()+book.slice(1),kind:'sportsbook',line,line_type:'standard',price_kind:'decimal',over:{offered:true,price:o},under:{offered:true,price:u},seen_at:'2026-12-23T01:55:00Z',main:true},x);
const lines=[L('fanduel',7.5,1.9,1.9,{track:true,p_under:.6,p_over:.4}),L('bovada',6.5,1.8,null),L('<b>',6.5,1.8,2)];
const doc={lines,other:[],over:{order:[1,2,0],say:{kind:'better',line:6.5,book:'bovada',label:'Bovada',books:['bovada','<b>']}},under:{order:[0,1,2],say:{kind:'better',line:7.5,book:'fanduel',label:'FanDuel',books:['fanduel']}}};
const ctx={side:'under',now,odds,logo:()=>'',here:{book:'bovada',line:6.5}};
const out={under:B.say(doc,'under',ctx.here,odds,()=>''),over:B.say(doc,'over',{book:'fanduel',line:7.5},odds,()=>''),mine:B.say(doc,'under',{book:'fanduel',line:7.5},odds,()=>''),
 same:B.say({over:{say:{kind:'same',line:7.5,book:'fanduel',label:'FanDuel',books:['fanduel','bovada'],price:{book:'fanduel',label:'FanDuel',price:1.95,price_kind:'decimal'}}}},'over',{book:'x',line:7.5},odds,()=>''),
 html:B.html(doc,Object.assign({open:'fanduel|7.5'},ctx)),gone:B.html({lines:[L('fanduel',7.5,1.9,1.9,{expires_at:'2026-12-23T01:59:00Z'})],other:[],over:{order:[0],say:null},under:{order:[0],say:null}},Object.assign({},ctx)),
 done:B.html(doc,Object.assign({open:'fanduel|7.5',tracked:()=>true},ctx)),px:[B.price({over:null,price_kind:'decimal'},'over',odds),B.price({over:{offered:true,price:null},price_kind:'multiplier'},'over',odds),B.price({over:{offered:true,price:.61},price_kind:'ask'},'over',odds)]};
process.stdout.write(JSON.stringify(out));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node missing")
def test_the_words_and_the_rows():
    out = json.loads(subprocess.run(["node", "-e", NODE, str(ROOT / "web/v3/book-lines.js")], capture_output=True, check=True, encoding="utf-8").stdout)
    assert out["under"] == "Line is better at FanDuel: Under 7.5." and out["over"] == "Line is better at Bovada and 1 more: Over 6.5."
    assert out["mine"] == "Best line for the Under: 7.5." and out["same"].startswith("Same line everywhere. Best sportsbook price: FanDuel")
    h = out["html"]
    assert h.index("Fanduel") < h.index("Bovada") and "5 min ago" in h and "Track Under 7.5 at Fanduel" in h and "Under 60.0%" in h
    assert "<b><b>" not in h and "&lt;b&gt;" in h                                # a label is always text
    assert "Track Under" not in out["done"] and "Under 7.5 is in My picks." in out["done"]
    assert out["gone"] == "" and out["px"] == ["\u2014", "Offered", "61\u00a2"]
    for w in ("hit rate", "win ", "profit", "no bet", "0.00"):
        assert w not in h.lower()


@pytest.mark.parametrize("total_first", [True, False])
def test_a_book_lists_one_number_once_and_an_app_keeps_its_goblin(monkeypatch, total_first):
    """afterreview-1225: DraftKings has a total of 1.5 and a "2 or more"; the card printed 1.5 as its line and again under Other lines"""
    def row(name, line, lt, main, **kw):
        return "p", dict(ln(name, line, 1.9, 1.9, lt=lt, main=main, **kw), id=f"nba|{name}|{line}|{lt}")
    dk = [row("draftkings", 1.5, "book line", True), row("draftkings", 1.5, "alternate", False), row("draftkings", 2.5, "alternate", False)]
    app = [row("prizepicks", 1.5, lt, True, kind="app", pk="multiplier") for lt in ("standard", "goblin")]
    for name in ("_live", "_listing_records", "_board", "_board_lines", "_snapshot_rows", "_live_rows", "_comparison_lines"):
        monkeypatch.setattr(cb, name, lambda *a, _n=name: {} if _n == "_live" else [])
    monkeypatch.setattr(cb, "_touchdowns", lambda *a: set())
    monkeypatch.setattr(cb, "_extra_lines", lambda *a: (dk if total_first else dk[1::-1] + dk[2:]) + app)
    lines = cb.collect(None, "nba", [], None, NOW)["p"]
    mine = [(x["line"], x["line_type"], x["main"]) for x in lines if x["book"] == "draftkings"]
    assert mine == [(1.5, "book line", True), (2.5, "alternate", False)]
    assert sorted(x["line_type"] for x in lines if x["book"] == "prizepicks") == ["goblin", "standard"]


SEEN = r"""
const B=require(process.argv[1]);
const rec=(book,id,line,po,g,x)=>({sport:'cs2',market:{line_type:'standard'},offer:{platform:book,offer_id:id,line,seen_at:'2026-12-23T02:00:00Z',over:{offered:true,price:2.1},under:{offered:true,price:1.7}},scout:Object.assign({side:'over',p_over:po,p_under:+(1-po).toFixed(4),grade:g},x)});
const L=(book,line,id,p)=>({book,book_label:book,line,line_type:'standard',price_kind:'decimal',over:{offered:true,price:1.92},under:{offered:true,price:1.88},id,p_over:p,p_under:1-p,side:'over',grade:'B',track:true,main:true});
const say={kind:'same',line:38.5,book:'underdog',label:'Underdog',books:['underdog']};
const doc={lines:[L('underdog',38.5,'cs2|underdog|1',.6123),L('prizepicks',38.5,'cs2|prizepicks|7',.6123),{book:'sleeper',book_label:'S',line:38.5,line_type:'standard',price_kind:'decimal',over:null,under:null,p_over:.6123,p_under:.3877}],other:[],over:{order:[0,1,2],say},under:{order:[0,1,2],say}};
const kept=JSON.stringify(doc),of=(...rows)=>{const at={};rows.forEach(r=>at[['cs2',r.offer.platform,r.offer.offer_id].join('|')]=r);return B.onScreen(doc,rows[0],id=>at[id],rows)};
const short=d=>[!!d.moved,d.over.say&&d.over.say.kind,d.lines.map(x=>[x.book,x.line,x.p_over??null,x.grade??null,x.over&&x.over.price,x.id??null,!!x.track])];
process.stdout.write(JSON.stringify({
 still:short(of(rec('underdog','1',38.5,.6123,'B'),rec('prizepicks','7',38.5,.6123,'B'))),
 nums:short(of(rec('underdog','1',38.5,.6471,'B+'),rec('prizepicks','7',38.5,.6471,'B+'))),
 line:short(of(rec('underdog','1',49.5,.3329,'A-'),rec('prizepicks','7',38.5,.6123,'B'))),
 all:short(of(rec('underdog','1',49.5,.3329,'A-'),rec('prizepicks','7',49.5,.3329,'A-'))),
 newid:short(of(rec('underdog','2',40.5,.57,'B'),rec('prizepicks','7',38.5,.6123,'B'))),
 held:short(of(rec('underdog','1',38.5,.6123,'B',{chance_withheld:true}),rec('prizepicks','7',38.5,.6123,'B',{chance_withheld:true}))),
 push:short(of(rec('underdog','1',38.5,.5,'B',{shown:{basis:'excl_push',p_push:.1,p_over:.55,p_under:.45}}),rec('prizepicks','7',38.5,.5,'B'))),
 side:(()=>{const r=rec('underdog','1',38.5,.6123,'B');r.offer.under.offered=false;const x=of(r,rec('prizepicks','7',38.5,.6123,'B')).lines[0];return [!!x.over,x.under]})(),
 ends:(()=>{const r=rec('underdog','1',38.5,.6123,'B'),q=rec('prizepicks','7',38.5,.6123,'B'),of2=(a,b)=>{r.offer.expires_at=a;doc.lines[0].expires_at=b;const x=of(r,q).lines[0].expires_at;delete doc.lines[0].expires_at;return x};
   return [of2('2026-12-23T03:00:00Z','2026-12-23T02:30:00Z'),of2('2026-12-23T02:10:00Z','2026-12-23T02:30:00Z'),of2(undefined,'2026-12-23T02:30:00Z'),of2('2026-12-23T02:10:00Z',undefined)??null]})(),
 same:JSON.stringify(doc)===kept}));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node missing")
def test_the_block_says_what_the_rows_on_screen_say():
    """live4-1225: the answer is up to a minute old, the rows are of now."""
    o = json.loads(subprocess.run(["node", "-e", SEEN, str(ROOT / "web/v3/book-lines.js")], capture_output=True, check=True, encoding="utf-8").stdout)
    ud, pp = "cs2|underdog|1", "cs2|prizepicks|7"
    assert o["same"]                                                              # the answer itself is never changed
    assert o["still"] == [False, "same", [["underdog", 38.5, .6123, "B", 1.92, ud, True], ["prizepicks", 38.5, .6123, "B", 1.92, pp, True], ["sleeper", 38.5, .6123, None, None, None, False]]]
    assert o["nums"][:2] == [False, "same"] and [x[2:4] for x in o["nums"][2]] == [[.6471, "B+"], [.6471, "B+"], [.6471, None]]
    # one line moved: its own price, no saved pick of the line that was; nothing compared is said. The other book's line keeps its chance.
    assert o["line"] == [True, None, [["underdog", 49.5, .3329, "A-", 2.1, ud, False], ["prizepicks", 38.5, .6123, "B", 1.92, pp, True], ["sleeper", 38.5, .6123, None, None, None, False]]]
    assert o["all"][2][2] == ["sleeper", 38.5, None, None, None, None, False]     # no row has that number any more: no chance is known at it
    assert o["newid"][0] and o["newid"][2][0][:6] == ["underdog", 40.5, .57, "B", 2.1, "cs2|underdog|2"]
    assert [x[2] for x in o["held"][2]] == [None, None, None]
    assert o["push"][2][0][2] == .55
    assert o["side"] == [True, None]                                              # a side the app took down stays down
    assert o["ends"] == ["2026-12-23T02:30:00Z", "2026-12-23T02:10:00Z", "2026-12-23T02:30:00Z", "2026-12-23T02:10:00Z"]      # whichever ends first, the answer's or the row's
