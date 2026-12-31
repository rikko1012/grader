"""A shared board may outlive a renewed quote's original 1P research."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as prices, nhl_period
from sports.new_sports import member_research
from sports.tests.test_pp_nhl_period_research_1226 import attach, offer, setup
from tests.test_new_sports_prices_1226_web import fixture
import server
import workspace_api as api
import workspace_newsports as web


@pytest.mark.parametrize("lag", [0, 1, 160])
def test_renewed_nhl_ladder_keeps_every_price_without_outliving_evidence(tmp_path, monkeypatch, lag):
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    for key, val in (("_RESULTS", {}), ("_RES_BYTES", [0., 0.]), ("_INFLIGHT", {}), ("_SWEPT", [0.])):
        monkeypatch.setattr(server, key, val)
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(api, "pools_due", lambda: None)
    doc, primary, full, now = fixture(monkeypatch)
    clock = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(web, "time", clock)
    block = doc["research_prices"][prices.PP]
    built = datetime.fromisoformat(doc["built_at"])
    checked = built - timedelta(seconds=lag)
    original = prices.iso(checked.timestamp() - 1)
    start = prices.iso(now + 3000)
    setup(tmp_path, monkeypatch)
    events, players = member_research.discover.load()
    events[0].update(observed_at=original, start=start)
    players[0]["observed_at"] = original
    offers = [offer(stat, start=start, observed_at=original) for stat in nhl_period.LABELS]
    prior = attach(tmp_path, offers, now=checked)
    # Price-only renewal via the same path as current_quotes.current. The
    # identity and split log are valid now but keep their original deadline.
    fresh = [dict(o, observed_at=block["seen"]) for o in offers]
    renewed = attach(None, fresh, now=built, previous=prior)
    extras = renewed["research_prices"][prices.PP]["other"]
    assert len(extras) == 4
    for entry in extras:
        row, _ = prices.extra("nhl", block["seen"], entry, now)
        assert row["period_until"] == checked.timestamp() + prices.ANALYSIS_LIFE > now
    block["other"].extend(extras)
    snap = web.snapshot(server, "nhl")
    index = snap["index"]
    public = {r["offer"]["offer_id"]: r for r in json.loads(snap["body"])["records"]}
    assert set(index) == {(prices.PP, rid) for rid in (primary, full, *map(prices.rid, fresh))}
    assert index[prices.PP, full]["rec"]["history"]["l10"]["n"] == 5
    assert not index[prices.PP, primary]["rec"].get("price_ladder_only")
    for o in fresh:
        rid = prices.rid(o)
        item = index[prices.PP, rid]
        rec = item["rec"]
        assert rec["market"]["period"] == "first_period" and rec["ladder_size"] == 2
        assert rec["view_only"] and rec["research_only"] and not rec["slip_ok"] and not rec["scout"]["units"]
        assert rec["history"]["l10"]["n"] == 1
        assert public[rid]["history"]["l10"] == rec["history"]["l10"]
        assert rec["player"]["id"] == "nhl:nhl:4" and rec["event"]["id"] == "nhl:nhl:900"
        assert rec["history_until"] == snap["history_until"] == checked.timestamp() + prices.ANALYSIS_LIFE
        for tick in (now, snap["history_until"]):
            clock.time = lambda tick=tick: tick
            code, card = web.line_doc(server, "nhl", prices.PP, rid, snap=snap)
            assert code == 200 and not card["forecast"]
            assert bool(card["history"]["series"]) == (tick < snap["history_until"])
            assert [(p["line_type"], p["line"], p["over"], p["under"]) for p in card["price_ladder"]] == [
                ("goblin", .5, True, False), ("demon", 1.5, True, False)]
            assert all(p["seen_at"] == block["seen"] for p in card["price_ladder"])
    if lag == 160:
        _browser(snap, fresh[0], clock)
        _same_price(snap, clock, monkeypatch)
    _check_expiry(snap, fresh, full, clock, monkeypatch)


def _check_expiry(snap, fresh, full, clock, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import board_first as first
    import board_handoff
    import league_ready
    import workspace_ready
    end = snap["history_until"]
    # The independent full-game price in this fixture lasts 40s. It must
    # retire even if a longer-lived period log still has time left.
    price_end = snap["index"][prices.PP, full]["until"]
    active = int(price_end >= end)
    if not active:
        clock.time = lambda: price_end - .001
        assert web.snapshot(server, "nhl") is snap
        clock.time = lambda: price_end
        current = web.snapshot(server, "nhl")
        assert set(current["index"]) == set(snap["index"]) - {(prices.PP, full)}
        assert all(current["index"][k] is snap["index"][k] for k in current["index"])
        assert current["history_until"] == end
        assert current["hold_rev"] != snap["hold_rev"]
        assert current["coverage"]["with_history"] == len(fresh)
        assert current["coverage"]["pending_history"] == 1
        snap = current
    clock.time = lambda: end - .001
    assert web.snapshot(server, "nhl") is snap
    assert league_ready._hard("nhl", snap) == end
    monkeypatch.setattr(first, "on", lambda: True)
    monkeypatch.setattr(first, "_WORKER", [object()])
    monkeypatch.setattr(first, "_PENDING", {})
    monkeypatch.setattr(first, "_SEEN", {})
    monkeypatch.setattr(first, "time", clock)
    if end - snap["at"] < first._life(server):
        assert first.note(server, "nhl", snap["body"], snap, ((), set()))
        assert first._PENDING["nhl"][-1] <= end
    monkeypatch.setattr(league_ready, "_READY", {})
    monkeypatch.setattr(workspace_ready, "_READY", {})
    monkeypatch.setattr(board_handoff, "_NOTED", {})
    monkeypatch.setattr(board_handoff, "on", lambda: True)
    board_handoff.note("nhl", snap["body"], snap, snap["at"])
    server._RESULTS[("!br", ("ws_board", "nhl"))] = (snap["at"], (snap["body"], "tag"), b"br")
    carried = dict(board_handoff._answers(server, end - .001))["nhl"]
    assert carried["proof_until"] == end
    if end - snap["at"] < workspace_ready.BOARD_S:
        assert board_handoff._why_not("nhl", dict(carried, lock=None), end) == "research expired"
    with monkeypatch.context() as mp:
        _prepared(snap, prices.rid(fresh[0]), clock, mp)
    before = server._RESULTS["ws_newsports", "nhl"]
    clock.time = lambda: end
    built = []
    encode = web._board_bytes

    def count(*args):
        built.append(1)
        return encode(*args)

    monkeypatch.setattr(web, "_board_bytes", count)
    monkeypatch.setattr(web.remote, "call", lambda *a, **kw: pytest.fail("no second read"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        copies = list(pool.map(lambda _: web.snapshot(server, "nhl"), range(12)))
    if end == snap["built_at"] + web.SNAPSHOT_MAX_AGE_S:
        # A log from this exact worker tick expires with the snapshot.
        # No partial answer can survive the worker's own deadline.
        assert copies == [None] * 12 and not built
        assert server._RESULTS["ws_newsports", "nhl"] is before
        return
    after = copies[0]
    assert after is not snap and all(x is after for x in copies) and built == [1]
    cached = server._RESULTS["ws_newsports", "nhl"]
    assert cached[2] is after["body"] and cached[:2] == before[:2] and cached[3:] == before[3:]
    if active:
        assert after["index"][prices.PP, full] is snap["index"][prices.PP, full]
    else:
        assert (prices.PP, full) not in after["index"]
    assert all(snap[name] == after[name] for name in ("at", "built_at", "feeds", "open_until"))
    assert snap["hold_rev"] != after["hold_rev"] and "history_until" not in after
    doc = json.loads(after["body"])
    assert doc["coverage"]["with_history"] == active and doc["coverage"]["pending_history"] == 5
    for o in fresh:
        rid = prices.rid(o)
        old = snap["index"][prices.PP, rid]
        item = after["index"][prices.PP, rid]
        assert old["rec"]["history"]["l10"] and old["row"]["period_until"] == end
        assert item["offer"] is old["offer"] and item["price_data"] is old["price_data"]
        assert not item["rec"]["history"]["l10"] and "history_until" not in item["rec"]
        assert item["rec"]["player"]["id"] == o["player_id"] and item["rec"]["event"]["id"] == o["event_id"]
        status, card = web.line_doc(server, "nhl", prices.PP, rid, snap=after)
        assert status == 200 and not card["history"]["series"] and len(card["price_ladder"]) == 2
        assert not card["record"]["slip_ok"] and not card["record"]["scout"]["units"]


def _prepared(snap, rid, clock, mp):
    """The prepared card, compressed league, grace path and handoff all use the same strict cutoff."""
    import time
    import board_handoff
    import card_ready as cards
    import league_ready as league
    import workspace_ready
    end = snap["history_until"]
    if end - snap["at"] > 30:
        return
    store = {}
    clock.perf_counter = time.perf_counter
    mp.setattr(cards, "time", clock)
    mp.setattr(cards, "_STORE", SimpleNamespace(get=store.get, put=store.__setitem__, pop=store.pop))
    mp.setattr(cards, "_SIGS", {})
    mp.setattr(cards, "_may_build", lambda *_: True)
    mp.setattr(cards, "_books", lambda *_: None)
    mp.setattr(cards, "_odds_here", lambda *_: False)
    mp.setattr(api, "_research_on", lambda: False)

    def answer(srv, sport, book, row):
        status, doc = web.line_doc(srv, sport, book, row, snap=snap)
        return status, json.dumps(doc).encode()

    mp.setattr(api, "_line_answer", answer)
    key = ("nhl", prices.PP, rid)
    assert cards.prepare(server, key) == "ok"
    assert cards.ready(key, end - .001)["until"] == end
    assert cards.ready(key, end) is None
    mp.setattr(league, "time", clock)
    mp.setattr(league, "_first_page", lambda *_: None)
    mp.setattr(league, "_trim", lambda: None)
    mp.setattr(league, "_sources", lambda *_: ((), set(), ()))
    mp.setattr(board_handoff, "drop", lambda *_: None)
    srv = SimpleNamespace(compress_br=lambda *_: ("tag", b"br"), GZIP_MIN=1)
    e = league._keep(srv, "nhl", snap["body"], snap, ((), set(), ()))
    assert e["hard"] == e["proof_until"] == end
    assert not league._why_not("nhl", e, end - .001)
    assert league._why_not("nhl", e, end) == "document too old"
    assert not workspace_ready._late_ok(e, "price or list ended", end)
    assert dict(board_handoff._answers(server, end - .001))["nhl"]["proof_until"] == end


def _browser(snap, offer, clock):
    """Actual hub / classic handlers and exact server card before and after; no browser or HTTP."""
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node"):
        return
    import player_research
    pair = []
    for instant in (snap["history_until"] - .001, snap["history_until"]):
        clock.time = lambda: instant
        pair.append(web.line_doc(server, "nhl", prices.PP, prices.rid(offer), snap=snap)[1])
    assert player_research.identity(pair[0]["record"])["history_until"] == snap["history_until"]
    assert "history_until" not in player_research.identity(pair[1]["record"])
    subprocess.run(["node", "-e", r"""
const assert = require("node:assert/strict"), fs = require("node:fs");
const [full, expired] = JSON.parse(fs.readFileSync(0, "utf8"));
const u = fs.readFileSync("web/upgrade.js", "utf8").replace(/\r/g, "");
const h = fs.readFileSync("web/upgrade-hub.js", "utf8").replace(/\r/g, "");
const s = fs.readFileSync("web/v3/splits.js", "utf8").replace(/\r/g, "");
const clone = o => JSON.parse(JSON.stringify(o));
const at = full.record.history_until * 1000;
let tick = at - 1, timer, visible, classic = 0, hub = 0, board = 0;
const P = {doc: clone(full), rec: clone(full.record)}, R = {boards:{}, lines:{k:{doc:clone(full)}}};
const H = {section:"board", detail:"nhl", detailDoc:clone(full)}, T = {legs:[]};
const document = {addEventListener:(e, f) => {visible=f}}, serverNow=()=>tick, $=()=>({open:true});
const setTimeout = (f, delay) => {timer=f; assert(delay > 0);}, clearTimeout=()=>{};
const own = () => true, PLATFORMS = {}, paintDrawer = ()=>classic++, paintBoard = ()=>board++, expireRows = ()=>{};
const cardOpen = ()=>true, rec = ()=>R.boards.nhl.recs.values().next().value;
const refreshSlip=()=>{}, noteDeadline=()=>{};
const ids=u.split("\n").filter(l=>/^  const (offerKey|sportKey|propKey) =/.test(l)).join("\n");
const handlers=u.slice(u.indexOf("  let nextHistory ="),u.indexOf("  // Notify subscribers only"));
const mounted=h.slice(h.indexOf("  return {refreshSlip,noteDeadline,historyTick"),h.indexOf("  }};",h.indexOf("  return {refreshSlip,noteDeadline,historyTick"))+5);
const detail=h.split("\n").find(l=>l.includes("C.periodHistory(H.detailDoc.record"));
const split=s.slice(s.indexOf("  function prepare(opts)"),s.indexOf("  const button = (action"));
const ident=s.slice(s.indexOf("  function identity(r)"),s.indexOf("  let active = null"));
const SWITCH=false, release=()=>{active=null;}, populate=c=>c.rows=c.source, adopt=()=>{}, researchContext=()=>null;
const filterRows=c=>c.rows,keyCount=()=>0,load=()=>loads++;
let active, loads=0;
const study = (doc)=>({id:"nhl",doc,r:doc.record,source:doc.history.series,box:{__v3SplitHandlers:true}});
eval(ids+"\n"+ident+split+handlers+"\n"+'const C={periodHistory};function paintDetail(){hub++;'+detail+'}\n'+
  'const HUB=(()=>{'+mounted+'})();'+
  'const init={records:[clone(full.record)],coverage:{with_history:1,pending_history:0}};'+
  'R.boards.nhl={...indexBoard("nhl",init),coverage:init.coverage};'+
  'assert.deepEqual(rec(),full.record);assert(timer);timer();assert.equal(board,0);'+
  'const orig=prepare(study(H.detailDoc));assert(orig.rows.length);assert.equal(identity(orig.r).history_until,at/1000);'+
  'orig.research={series:orig.rows};'+
  'tick=at;timer();assert.deepEqual(rec(),expired.record);assert.deepEqual(R.boards.nhl.coverage,{with_history:0,pending_history:1});'+
  'assert.equal(R.boards.nhl.props.get(propKey(rec()))[0],rec());assert.deepEqual(P.doc,expired);'+
  'const ended=prepare(study(H.detailDoc));assert.notEqual(ended,orig);assert(!ended.rows.length&&!ended.research);assert.equal(loads,1);'+
  'assert.deepEqual(P.rec,expired.record);assert.deepEqual(H.detailDoc,expired);assert.deepEqual(R.lines,{});'+
  'assert.deepEqual([hub,board,classic],[1,1,1]);visible();assert.equal(board,1);'+
  'const late=clone(full);periodHistory(late.record,late);assert.deepEqual(late,expired);'+
  'const next=clone(full);next.record.history_until+=1;periodHistory(next.record,next);'+
  'tick+=1000;R.lines.n={doc:next};visible();assert.deepEqual(next,expired);'+
  'const other=clone(full);other.record.market.period="full_game";assert(!periodHistory(other.record,other));assert(other.history.series.length);');
"""], check=True, input=json.dumps(pair), text=True, cwd=Path(__file__).resolve().parents[1])


def _same_price(snap, clock, monkeypatch):
    """An unchanged feed crossing the deadline retains the quote without a second request."""
    cut = snap["history_until"]
    assert snap["good_until"] == cut < snap["quote_until"]
    clock.time = lambda: cut - .001
    calls = []

    def same(*args, etag=None):
        calls.append(etag)
        clock.time = lambda: cut
        return web.remote._NOT_MODIFIED, etag

    with monkeypatch.context() as mp:
        mp.setattr(web.remote, "same_on", lambda: True)
        mp.setattr(web.remote, "call", same)
        mp.setattr(web, "_SNAP", {"nhl": dict(snap, etag="same")})
        code, body = web._build(SimpleNamespace(), "nhl")
        assert code == 200 and calls == ["same"]
        assert b'"history_until"' not in body
        renewed = web._SNAP["nhl"]
        assert renewed["good_until"] == snap["quote_until"]
        assert renewed["built_at"] == snap["built_at"] and renewed["feeds"] == snap["feeds"]
        assert set(renewed["index"]) == set(snap["index"])
        assert all(old["offer"] is renewed["index"][k]["offer"] for k, old in snap["index"].items())
