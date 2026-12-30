"""live-1230: an open page takes the rows that moved in small steps (live_lines, SCOUT_LIVE_LINES=1). A step must always lead to exactly the board
a full download brings, only ever to one the board route would send right now, and with the switch off nothing of it is there."""
import gzip
import hashlib
import json
import random
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

import live_lines as ll
import workspace_api
from tests.test_workspace_newsports_1211 import S, SW, env, ns, offer, publish  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
HEAD = {"v": 1, "sport": "nba", "at": "2026-12-23T08:00:00+00:00", "feeds": {"prizepicks": {"state": "ok"}}, "coverage": None}


def ver(body):
    return hashlib.blake2b(body, digest_size=12).hexdigest()


def dump(doc, ascii_=True):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=ascii_).encode()


def stamp(n):
    return f"2026-12-23T{8 + n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}+00:00"


def row(rng, n, app=None, tail=False, clock=0):
    app = app or rng.choice(("prizepicks", "underdog", "fanduel", "novig"))
    offer = {"platform": app, "platform_label": app.title(), "offer_id": f"{app[:2]}-{n}", "revision": f"r{n}", "revision_kind": "x",
             "line": n % 40 + .5, "seen_at": stamp(clock)}
    if tail:
        offer["expires_at"] = stamp(clock + 300)
    offer.update(over={"offered": True, "price": 1.9}, under={"offered": True, "price": 1.9})
    out = {"sport": "nba", "event": {"id": f"e{n % 7}", "label": "A \"at\" B {x} }],\"" if n % 3 else "A at B", "sport_note": None}, "player": {"key": f"p{n % 50}", "name": rng.choice(("Luka Dončić", "J. Ball", "Bjørn"))},
           "market": {"stat": "PTS", "period": "full_game"}, "offer": offer, "scout": {"side": "over", "p_over": .55, "grade": "B", "units": .5},
           "state": {"kind": "ok"}, "history": {}}
    if not tail and app == "novig":
        out["inventory_until"] = float(1782202000 + clock)       # as workspace_expansion writes it: 1782202000.0
    return out


def change(rng, doc, n, clock):
    """The next board: some of everything a live board does."""
    doc = json.loads(json.dumps(doc))
    kind = rng.choice(("restamp", "restamp", "move", "move", "add", "drop", "grade", "order", "tail", "head", "all", "same line twice"))
    recs = doc["records"]
    if kind in ("restamp", "all"):
        for r in recs:
            if rng.random() < .9:
                r["offer"]["seen_at"] = stamp(clock)
            if "inventory_until" in r:
                r["inventory_until"] = rng.choice((float, int))(1782202000 + clock) + (rng.random() < .1) * .25
        for r in doc.get("novig_rows") or ():
            r["offer"].update(seen_at=stamp(clock), expires_at=stamp(clock + 300))
    if kind in ("move", "all"):
        for r in rng.sample(recs, min(len(recs), 5)):
            r["offer"]["line"] += 1
            r["offer"]["revision"] = f"r{clock}"
    if kind in ("grade", "all"):
        for r in rng.sample(recs, min(len(recs), 5)):
            r["scout"].update(grade=rng.choice(("A", "C", None)), p_over=round(rng.random(), 3), units=1.5)
    if kind in ("drop", "all"):
        i = rng.randrange(len(recs) + 1)
        del recs[i:i + rng.randrange(8)]
        doc["records"] = recs = [r for r in recs if rng.random() > .03]
    if kind in ("add", "all"):
        for _ in range(rng.randrange(1, 9)):
            n[0] += 1
            recs.insert(rng.choice((0, len(recs), rng.randrange(len(recs) + 1))), row(rng, n[0], clock=clock))
    if kind == "order":
        rng.shuffle(recs) if rng.random() < .3 else recs.insert(0, recs.pop()) if recs else None
    if kind == "tail":
        if doc.get("novig_rows") and rng.random() < .5:
            doc.pop("novig_rows")
        else:
            doc["novig_rows"] = [row(rng, 9000 + i, "novig", True, clock) for i in range(rng.randrange(0, 30))]
    if kind == "head":
        doc["at"], doc["feeds"] = stamp(clock), {"prizepicks": {"state": rng.choice(("ok", "stale"))}}
    if kind == "same line twice" and recs:
        recs.append(json.loads(json.dumps(recs[0])))
    return doc


@pytest.fixture
def lines(monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE_LINES", "1")
    monkeypatch.setattr(ll, "_kept", lambda srv, sport: NEWEST.get(sport))
    ll.reset()
    yield ll
    ll.reset()


def settle():
    t0 = time.time()
    while ll._QUEUE and time.time() - t0 < 20:
        time.sleep(.002)
    assert not ll._QUEUE


NEWEST = {}                                       # what the board route would send, in the tests of the journal alone


def put(key, body):
    ll._ASKED[key], NEWEST[key] = time.time(), ver(body)
    ll.note(key, body, '"%s"' % ver(body))
    settle()


def node(tmp_path, job):
    (tmp_path / "job.json").write_text(json.dumps(job), encoding="utf-8")
    script = """const L=require(process.argv[2]),fs=require('fs'),assert=require('assert'),J=JSON.parse(fs.readFileSync(process.argv[3]));
let odd=0;for(const c of J){const base=JSON.parse(c.base),was=JSON.stringify(base);let got;
 try{got=L.apply({v:c.v,doc:base},JSON.parse(c.answer).steps);}catch(e){got=null;}
 assert.strictEqual(JSON.stringify(base),was,'the board in hand was touched');
 if(c.want===null){assert.strictEqual(got,null);odd++;continue;}
 assert.ok(got,'step refused');assert.strictEqual(got.v,c.to);assert.deepStrictEqual(got.doc,JSON.parse(c.want));}
console.log(J.length+' '+odd);"""
    (tmp_path / "run.js").write_text(script, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "run.js"), str(ROOT / "web" / "v3" / "live-lines.js"), str(tmp_path / "job.json")],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    return r.stdout.split()


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("seed", range(4))
def test_a_long_series_of_changes_ends_with_the_full_downloads_rows(lines, tmp_path, seed):
    rng, n, job, held = random.Random(seed), [200], [], {}
    doc = dict(HEAD, records=[row(rng, i) for i in range(120)])
    seen = []
    for t in range(1, 121):
        body = dump(doc, ascii_=seed % 2 == 0)
        put("nba", body)
        seen.append((ver(body), body.decode()))
        since, base = rng.choice(seen[-12:])                     # a page that slept through up to eleven boards
        raw, coding = ll.delta(None, "nba", since, "gzip")
        out = json.loads(gzip.decompress(raw) if coding else raw)
        held[next(iter(out.keys() & {"same", "full", "steps"}))] = held.get(next(iter(out.keys() & {"same", "full", "steps"})), 0) + 1
        if "steps" in out:
            job.append({"v": since, "base": base, "answer": json.dumps(out), "to": ver(body), "want": body.decode()})
        elif "same" in out:
            assert base == body.decode()
        doc = change(rng, doc, n, t * 20)
    assert held["steps"] > 90 and ll.STATS["errors"] == 0
    assert node(tmp_path, job)[0] == str(len(job))


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_step_that_does_not_fit_changes_nothing_on_the_page(lines, tmp_path):
    rng = random.Random(3)
    doc = dict(HEAD, records=[row(rng, i) for i in range(20)])
    a = dump(doc)
    put("nba", a)
    b = dump(change(random.Random(1), dict(doc, records=doc["records"][3:]), [500], 40))
    put("nba", b)
    ans = json.loads(gzip.decompress(ll.delta(None, "nba", ver(a), "gzip")[0]))
    ok = {"v": ver(a), "base": a.decode(), "answer": json.dumps(ans), "to": ver(b), "want": b.decode()}
    short = dict(ok, base=dump(dict(doc, records=doc["records"][1:])).decode(), want=None)
    wrong = dict(ok, v="0" * 24, want=None)
    count = json.loads(json.dumps(ans))
    count["steps"][0]["lists"]["records"]["m"] += 1
    hole = json.loads(json.dumps(ans))
    hole["steps"][0]["lists"]["records"]["gone"] = [[0, 900]]
    assert node(tmp_path, [ok, short, wrong, dict(ok, answer=json.dumps(count), want=None), dict(ok, answer=json.dumps(hole), want=None),
                           dict(ok, answer='{"steps":[]}', want=None)]) == ["6", "5"]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_a_rows_end_written_as_a_decimal_moves_and_an_end_the_page_does_not_know_refuses_the_step(lines, tmp_path):
    rng = random.Random(8)
    doc = dict(HEAD, sport="soccer", records=[dict(row(rng, i, "underdog"), inventory_only=True, inventory_until=1798013952.0 + (i % 5 == 0) * .5) for i in range(20)])
    a = dump(doc)
    assert b"1798013952.0" in a
    put("soccer", a)
    for r in doc["records"]:
        r["inventory_until"] += 60
    b = dump(doc)
    put("soccer", b)
    ans = json.loads(ll.delta(None, "soccer", ver(a), "")[0])
    ok = {"v": ver(a), "base": a.decode(), "answer": json.dumps(ans), "to": ver(b), "want": b.decode()}
    other = json.loads(json.dumps(ans))
    other["steps"][0]["lists"]["records"]["until"][0][0] = "1798013951.0"
    assert node(tmp_path, [ok, dict(ok, answer=json.dumps(other), want=None)]) == ["2", "1"]


def test_nothing_is_kept_of_a_board_nobody_follows(lines):
    body = dump(dict(HEAD, records=[]))
    ll.note("nba", body, '"%s"' % ver(body))
    assert not ll._QUEUE and not ll._B
    put("nba", body)
    assert set(ll._B) == {"nba"}


def test_a_regrade_of_much_of_the_board_is_no_step(lines, monkeypatch):
    """Every open card would be read again within seconds: pages take it at their own timed reads."""
    rng = random.Random(4)
    doc = dict(HEAD, records=[row(rng, i) for i in range(1000)])
    for n, told in ((150, True), (151, False), (3, True)):
        a = dump(doc)
        put("nba", a)
        for r in doc["records"][:n]:
            r["scout"]["p_over"] = round(rng.random(), 6)
        put("nba", dump(doc))
        assert ll._B["nba"].changed == n and ("steps" in json.loads(ll.delta(None, "nba", ver(a), "")[0])) == told, n


def test_700_pages_get_one_made_answer(lines, monkeypatch):
    rng = random.Random(2)
    doc = dict(HEAD, records=[row(rng, i) for i in range(60)])
    a = dump(doc)
    put("nba", a)
    doc["records"][4]["offer"]["line"] += 1
    put("nba", dump(doc))
    made, real = [], ll._pack
    monkeypatch.setattr(ll, "_pack", lambda raw, coding: made.append(1) or time.sleep(.05) or real(raw, coding))
    got = []
    crowd = [threading.Thread(target=lambda: got.append(ll.delta(None, "nba", ver(a), "gzip")[0])) for _ in range(700)]
    [t.start() for t in crowd]
    [t.join() for t in crowd]
    assert len(got) == 700 and len(set(got)) == 1 and len(made) == 1


# ---- the whole way: the web's own board route and kept boards, the route of the steps, the page's half in node

@pytest.fixture
def site(ns, monkeypatch, tmp_path):  # noqa: F811
    """CS2, NBA and Valorant as members read them (every kept board on, as on the site). The reader's round is the test's own."""
    import league_ready
    import server
    import workspace_ready
    import workspace_sports
    for k in ("SCOUT_LIVE_LINES", "SCOUT_LEAGUES_READY", "SCOUT_BOARD_READY", "SCOUT_UI_V3", "SCOUT_UPGRADE", "SCOUT_GRADE_EVERY", SW["valorant"]):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr(server.Handler, "_v3_on", lambda self: True)
    monkeypatch.setattr(ll, "ask", lambda srv, sports, read, now=None: ll._ASKED.update({s: time.time() for s in sports}))
    monkeypatch.setattr(workspace_sports, "BOARD_TTL", 1)
    monkeypatch.setattr("workspace_newsports.SNAP_TTL", 1)
    monkeypatch.setattr(workspace_ready, "FRESH_S", .2)
    monkeypatch.setattr(workspace_ready, "LEAST_S", .1)
    for m in (league_ready, workspace_ready, ll):
        m.reset()
    ns.line = 32.5
    ns.mp = monkeypatch
    # publish() ends with fresh(), which empties everything this web server keeps, the journal too (as a restart does: a page then waits for its
    # ordinary read, for up to a minute). A feed that moves does not do that
    monkeypatch.setattr("tests.test_workspace_newsports_1211.fresh", lambda: None)
    valorant(ns, tmp_path)
    yield ns
    for m in (league_ready, workspace_ready, ll):
        m.reset()


def valorant(ns, tmp_path):  # noqa: F811
    from sports.new_sports import member
    one = offer("valorant", "v1", stat="kills", scope="maps1_2", line=ns.line, platform="underdog", sides=("over", "under"), player="Kaito", team="Paper Rex",
                opponent="Sentinels", teams=["Paper Rex", "Sentinels"], match="Paper Rex vs Sentinels")
    publish(ns, ns.mp, "valorant", [one], p_over=.4, platform="underdog", art=S.artifact(tmp_path))
    member._BOARD.clear()
    member._READ.clear()


def moved(ns, sport, tmp_path):  # noqa: F811
    """One line of this sport is another one in the feed; what a web server keeps is left alone."""
    import copy
    import server
    if sport == "valorant":
        ns.line += 1
        return valorant(ns, tmp_path)
    if sport == "cs2":
        r = ns.rows[0]
        r["line"] = r["graded_line"] = r["line"] + 1
        server._GB.clear()
        return server._RESULTS.clear()
    doc, view = copy.deepcopy(ns.sports.boards["nba"])
    q = doc["markets"][0]["q"][0]
    parts, q["l"] = q["r"].split(":"), q["l"] + 1
    q["r"] = ":".join(parts[:-2] + ["r77", "%010x" % 77])
    doc["fc"][q["f"]]["ln"] = q["l"]
    doc["built_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    ns.sports.boards["nba"] = (doc, view)


def address(ns):  # noqa: F811
    return getattr(ns, "port", None) or int(ns.url.rsplit(":", 1)[1])


def raw(ns, name, **head):  # noqa: F811
    import http.client

    import whop_auth
    c = http.client.HTTPConnection("127.0.0.1", address(ns), timeout=30)
    c.request("GET", "/api/upgrade/" + name, headers={"Cookie": f"{whop_auth.COOKIE}=good-u1", **head})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body, r.headers.get("ETag")


def turn(sport):
    """What the reader and main's own worker do between two questions of a page."""
    import league_ready
    import server
    got = workspace_api._live_read(server, sport)
    if got:
        ll.note(sport, *got)
    if sport in league_ready.SPORTS:
        league_ready.refresh(server, sport, workspace_api._ready_board, workspace_api._league_snapshot)
    settle()


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("sport", ["cs2", "nba", "valorant"])
def test_a_moved_line_is_one_step_and_the_page_is_then_on_the_board_routes_own_version(site, tmp_path, sport):
    st, whole, etag = raw(site, "board?sport=" + sport)
    assert st == 200 and len(json.loads(whole)["records"]) >= 1
    v = ll.version(etag)
    assert json.loads(raw(site, f"live?board={sport}&since={v}")[1]).get("same"), "the page holds the newest board"
    turn(sport)
    lines_of = lambda b: sorted((r["offer"]["offer_id"], r["offer"]["line"]) for r in json.loads(b)["records"])      # noqa: E731
    was, end = lines_of(whole), time.time() + 20
    moved(site, sport, tmp_path)
    while time.time() < end:
        time.sleep(1.1)                                      # the web's own copies last a second here
        turn(sport)
        st, now, tag = raw(site, "board?sport=" + sport)
        settle()
        if lines_of(now) != was:
            break
    assert lines_of(now) != was, "the web's board never had the move"
    out = json.loads(raw(site, f"live?board={sport}&since={v}")[1])
    assert out.get("steps"), (out, ll.state())
    st, now, tag = raw(site, "board?sport=" + sport)
    if ll.version(tag) == out["to"]:
        assert node(tmp_path, [{"v": v, "base": whole.decode(), "answer": json.dumps(out), "to": out["to"], "want": now.decode()}]) == ["1", "0"]
    else:
        pytest.fail("the board moved on between two reads")
    assert raw(site, "board?sport=" + sport, **{"If-None-Match": f'"{out["to"]}"'})[0] == 304, "the page's next ordinary read is a whole download"
    assert ll.STATS["errors"] == ll.STATS["odd"] == 0, ll.STATS


@pytest.mark.parametrize("sport", ["cs2", "nba", "valorant"])
def test_after_a_hold_no_step_is_given(site, tmp_path, sport):
    """A version the board route would not send any more is never the end of a step, however fresh the journal is."""
    import self_audit
    v = ll.version(raw(site, "board?sport=" + sport)[2])
    raw(site, "live?on=" + sport)
    turn(sport)
    assert ll._B[sport].v
    site.mp.setitem(self_audit._STATE, "gen", self_audit._STATE["gen"] + 1)
    assert json.loads(raw(site, f"live?board={sport}&since={v}")[1]) == {"v": 1, "full": True, "wait": True}


def test_the_route_knows_its_members_boards(site):
    v = "0" * 24
    raw(site, "board?sport=cs2")
    raw(site, "live?on=cs2")
    turn("cs2")
    assert raw(site, f"live?board=nope&since={v}")[0] == 404
    assert json.loads(raw(site, "live?board=cs2&since=../x")[1]) == {"v": 1, "full": True}
    assert json.loads(raw(site, f"live?board=cs2&since={v}")[1]) == {"v": 1, "full": True}
    got = json.loads(raw(site, "live?on=cs2,nope,nba")[1])
    assert got["every"] == 15 and list(got["b"]) == ["cs2"]


def test_the_reader_follows_only_what_pages_ask_for_and_goes_when_they_do(lines, monkeypatch):
    monkeypatch.setattr(ll, "FOLLOW_S", .01)
    monkeypatch.setattr(ll, "ASKED_S", 2.5)
    monkeypatch.setattr(ll.time, "sleep", lambda s, real=time.sleep: real(min(s, .02)))
    asked, body = [], dump(dict(HEAD, records=[]))
    ll.ask(None, ["nba"], lambda srv, s: asked.append(s) or (body, '"%s"' % ver(body)))
    end = time.time() + 10
    while ll._READER[0] is not None and time.time() < end:
        time.sleep(.02)
    assert set(asked) == {"nba"} and ll._READER[0] is None and not ll._B and not ll._ASKED


def test_switched_off_nothing_of_it_is_there(site, monkeypatch):
    import ui_v3
    assert b"root.ScoutLiveSteps" in ui_v3.bundle("member.js") and b"ScoutLiveSteps" not in ui_v3.bundle("member.css")
    unknown = None
    for off in (None, "0", "", "true"):
        monkeypatch.delenv("SCOUT_LIVE_LINES") if off is None else monkeypatch.setenv("SCOUT_LIVE_LINES", off)
        ll.reset()
        unknown = unknown or raw(site, "no-such-route")
        assert raw(site, "live?on=cs2") == unknown and unknown[0] == 404
        assert b"ScoutLiveSteps" not in ui_v3.bundle("member.js")
        ll._ASKED["nba"] = time.time()
        ll.note("nba", b"{}", '"%s"' % ver(b"{}"))
        assert not ll._B and not ll._QUEUE


PAGE = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const eq=(a,b,m)=>assert.strictEqual(JSON.stringify(a),JSON.stringify(b),m);
const src=fs.readFileSync(process.argv[2],'utf8'),V=n=>String(n).repeat(24);
function page(late){
  const timers=[],calls=[],drawn=[],on={};
  const row=(id,line)=>({key:id,offer:{offer_id:id,line,seen_at:'t'},scout:{grade:'B'}});
  const doc=line=>({sport:'nba',records:[row('a',line),row('b',5)]});
  const w={document:{hidden:false,addEventListener:(k,f)=>{on[k]=f;}},setTimeout:(f,ms)=>{timers.push({f,ms});return timers.length;},clearTimeout:i=>{if(timers[i-1])timers[i-1].f=null;},
    AbortController,Date,Math,console,Promise,Object,JSON,Number,Array,Map,Set,Uint8Array,String,Error,encodeURIComponent,answers:{}};
  w.window=w;
  w.fetch=async u=>{calls.push(u);const a=w.answers[Object.keys(w.answers).find(k=>u.includes(k))];return a.status?{ok:false,status:a.status}:{ok:true,status:200,json:async()=>JSON.parse(JSON.stringify(a))};};
  const R={boards:{nba:{at:0},cs2:{at:0}},whole:0},H={polledAt:{}};
  const orig=(s,f)=>{R.whole++;return Promise.resolve().then(f);};orig.drain=()=>7;R.readBoard=orig;
  w.scoutLiveHooks=null;
  const hooks={R,H,sports:()=>w.on||['nba'],load:async(force,list,tab,painted)=>{drawn.push([force,[...list],tab,painted]);for(const s of list)await p.read(s,()=>({same:true}));}};
  const p={w,R,H,calls,drawn,timers,orig,doc,on,
    read:async(s,f)=>{const got=await R.readBoard(s,f);H.polledAt[s]=Date.now();if(got.doc)Object.assign(R.boards[s],{at:Date.now(),etag:got.etag,doc:got.doc});return got;},
    run:async()=>{const t=timers.filter(x=>x.f).pop();if(!t)return false;const f=t.f;t.f=null;await f();return true;}};
  vm.createContext(w);
  if(late){vm.runInContext(src,w);w.scoutLiveHooks=hooks;w.ScoutLive.start();}else{w.scoutLiveHooks=hooks;vm.runInContext(src,w);}
  w.ScoutLive.start();                                               // twice is once
  return p;
}
const step=(from,to,line)=>({v:1,to:V(to),steps:[{from:V(from),to:V(to),lists:{records:{n:2,m:2,put:[[0,{key:'a',offer:{offer_id:'a',line,seen_at:'u'},scout:{grade:'C'}}]]}}}]});
(async()=>{
 for(const late of [false,true]){
  const p=page(late);
  assert.strictEqual(p.R.readBoard.drain(),7);
  await p.run();eq(p.calls,[],'nothing is asked before there is a board');
  /* a board that was read before the hub was there: its first change is read whole, once */
  Object.assign(p.R.boards.nba,{at:1,etag:'"'+V(0)+'"'});p.w.answers={'live?board':{v:1,same:true}};await p.run();eq(p.drawn,[]);
  p.w.answers={'live?board':step(0,1,4)};await p.run();eq(p.drawn,[[true,['nba'],false,true]]);assert.strictEqual(p.R.whole,1);p.drawn.length=0;p.R.whole=0;
  await p.read('nba',()=>({doc:p.doc(1),etag:'"'+V(1)+'-br"'}));
  assert.strictEqual(p.R.whole,1);
  p.R.boards.nba.doc.records[1].scout.grade='changed by the page';p.R.boards.nba.doc.records[1].key='x';   // the page's own rows, not the ones kept
  p.w.answers={'live?board':{v:1,same:true}};
  await p.run();eq(p.drawn,[],'nothing new, nothing drawn');
  p.w.answers={'live?board':step(1,2,9)};
  const t=p.timers.filter(x=>x.f).pop();assert.ok(t.ms>=15000&&t.ms<=20000,'every 15 to 20 s: '+t.ms);
  await p.run();
  eq(p.drawn,[[true,['nba'],false,true]]);assert.strictEqual(p.R.whole,1,'no whole read');
  eq(p.R.boards.nba.doc.records.map(r=>[r.key,r.offer.line,r.scout.grade]),[['a',9,'C'],['b',5,'B']]);
  assert.strictEqual(p.R.boards.nba.etag,'"'+V(2)+'"');
  assert.ok(p.H.polledAt.nba<=Date.now()+60000);
  p.w.document.hidden=true;const n=p.calls.length;await p.run();assert.strictEqual(p.calls.length,n,'a hidden page asks nothing');
  assert.strictEqual(p.timers.filter(x=>x.f).length,0);
  p.w.document.hidden=false;p.on.visibilitychange();
  p.w.answers={'live?board':{v:1,full:true}};await p.run();assert.strictEqual(p.drawn.length,1);
  const m=p.calls.length;await p.run();assert.strictEqual(p.calls.length,m,'a version the server cannot lead on is not asked about again');
  await p.read('nba',()=>({doc:p.doc(3),etag:'"'+V(3)+'"'}));
  p.w.answers={'live?board':{v:1,full:true,wait:true}};await p.run();await p.run();assert.strictEqual(p.calls.length,m+2,'"wait" is asked again');
  const bad=step(3,4,1);bad.steps[0].lists.records.n=3;p.w.answers={'live?board':bad};await p.run();assert.strictEqual(p.drawn.length,1,'a step that does not fit draws nothing');
  await p.read('nba',()=>({doc:p.doc(5),etag:'"'+V(5)+'"'}));
  p.R.boards.nba.error=true;const k=p.calls.length;await p.run();assert.strictEqual(p.calls.length,k,'a board in error is read whole');p.R.boards.nba.error=false;
  /* the page reads a newer board whole while the step is on its way */
  p.w.answers={'live?board':step(5,6,6)};const real=p.w.fetch;p.w.fetch=async u=>{const a=await real(u);await p.read('nba',()=>({doc:p.doc(8),etag:'"'+V(8)+'"'}));return a;};
  await p.run();assert.strictEqual(p.R.boards.nba.etag,'"'+V(8)+'"');assert.strictEqual(p.R.boards.nba.doc.records[0].offer.line,8,'an older step never replaces it');
  p.w.fetch=real;
  /* two boards on screen: one question for both, then only the one that moved */
  await p.read('cs2',()=>({doc:p.doc(1),etag:'"'+V(1)+'"'}));p.w.on=['nba','cs2'];
  p.w.answers={'live?on=':{v:1,every:15,b:{nba:V(9),cs2:V(1)}},'live?board=nba':step(8,9,2)};p.drawn.length=0;p.calls.length=0;await p.run();
  eq(p.calls,['/api/upgrade/live?on=nba%2Ccs2'.replace('%2C',','),'/api/upgrade/live?board=nba&since='+V(8)]);eq(p.drawn,[[true,['nba'],false,true]]);
  p.w.answers={'live?':{status:503}};await p.run();const slow=p.timers.filter(x=>x.f).pop();assert.ok(slow.ms>=30000,'busy: less often');
  p.w.answers={'live?':{status:404}};await p.run();
  assert.strictEqual(p.R.readBoard,p.orig,'switched off: the page is as it was');assert.strictEqual(p.timers.filter(x=>x.f).length,0);
 }
 console.log('ok');
})().catch(e=>{console.error(e);process.exit(1);});
"""


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_pages_half_asks_draws_and_steps_aside(tmp_path):
    (tmp_path / "page.js").write_text(PAGE, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "page.js"), str(ROOT / "web" / "v3" / "live-lines.js")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-1500:]


def test_the_hub_has_one_line_for_it():
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert hub.count("scoutLiveHooks") == 1 and hub.index("R.readBoard=readQueue(true);") < hub.index("window.scoutLiveHooks=")
    assert "ScoutLive" not in (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
