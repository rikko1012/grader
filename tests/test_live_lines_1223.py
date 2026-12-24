"""live-1223: moved lines on open pages in seconds (live_lines, SCOUT_LIVE_LINES). The small answers must always lead to exactly the board
a full download brings, cost the server next to nothing per page, and step aside whenever anything is not as expected."""
import gzip
import hashlib
import json
import random
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import live_lines as ll
import workspace_api
from tests.test_workspace_api import env, get  # noqa: F401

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
    monkeypatch.delenv("SCOUT_LIVE_LINES", raising=False)
    ll.reset()
    yield ll
    ll.reset()


def settle():
    t0 = time.time()
    while ll._QUEUE and time.time() - t0 < 20:
        time.sleep(.002)
    assert not ll._QUEUE


def put(key, body, order=0):
    ll.note(key, body, '"%s"' % ver(body), order=time.time() if order == 0 else order)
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
        raw, coding = ll.delta("nba", since, "gzip")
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
    ans = json.loads(gzip.decompress(ll.delta("nba", ver(a), "gzip")[0]))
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
    ans = json.loads(ll.delta("soccer", ver(a), "")[0])
    ok = {"v": ver(a), "base": a.decode(), "answer": json.dumps(ans), "to": ver(b), "want": b.decode()}
    other = json.loads(json.dumps(ans))
    other["steps"][0]["lists"]["records"]["until"][0][0] = "1798013951.0"
    assert node(tmp_path, [ok, dict(ok, answer=json.dumps(other), want=None)]) == ["2", "1"]


def test_only_read_times_moved_is_a_few_bytes(lines):
    rng = random.Random(5)
    doc = dict(HEAD, records=[row(rng, i, clock=0) for i in range(3000)])
    a = dump(doc)
    put("nba", a)
    for r in doc["records"]:
        r["offer"]["seen_at"] = stamp(30)
    b = dump(doc)
    put("nba", b)
    raw, _ = ll.delta("nba", ver(a), "")
    assert len(raw) < 500 and len(b) > 1_000_000 and b"put" not in raw


def test_unknown_old_odd_and_late_versions_answer_full(lines, monkeypatch):
    full, soon = b'{"v":1,"full":true}', b'{"v":1,"full":true,"wait":true}'
    assert ll.delta("nba", "a" * 24)[0] == soon                  # nothing known yet
    rng = random.Random(2)
    docs = [dump(dict(HEAD, records=[row(rng, i, clock=k) for i in range(30)])) for k in range(6)]
    monkeypatch.setattr(ll, "STEPS", 2)
    for d in docs[:4]:
        put("nba", d)
    assert ll.delta("nba", ver(docs[0]))[0] == full              # its step has left the journal
    assert b"steps" in ll.delta("nba", ver(docs[1]), "")[0]
    assert b'"same":true' in ll.delta("nba", ver(docs[3]))[0]
    assert ll.delta("nba", "b" * 24)[0] == full
    put("nba", b'{"records": [1, 2]}')                           # an answer written another way
    assert ll.STATS["odd"] >= 1 and ll.delta("nba", ver(docs[3]))[0] == soon and not ll.stamps(["nba"])
    put("nba", docs[4])
    put("nba", docs[5])
    assert b"steps" in ll.delta("nba", ver(docs[4]), "")[0]      # and it goes on after it
    ll._B["nba"].at -= ll.CHECKED_S + 1                          # nobody confirmed this board for a while
    assert ll.delta("nba", ver(docs[5]))[0] == soon and not ll.stamps(["nba"])


SRV = SimpleNamespace(compress_br=lambda b, c: ('"%s"' % ver(b), b"x"), _board_stale=lambda key: 60)


@pytest.fixture
def kept(lines, monkeypatch):
    """workspace_ready.keep with its own rules over boards of this test."""
    import self_audit
    import supplemental_quotes as sq
    import workspace_ready as wr
    import workspace_sports as ws
    ws.reset()
    wr.reset()
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_inputs", lambda sport, now: ((), (), None, None, ()))
    monkeypatch.setitem(self_audit._STATE, "gen", 5)
    rng = random.Random(1)
    base = [row(rng, i, "prizepicks") for i in range(20)]

    def body(line, grade="B"):
        first = json.loads(json.dumps(base[0]))
        first["offer"]["line"] = line
        first["scout"]["grade"] = grade
        return dump(dict(HEAD, records=[first] + base[1:]))

    def snap(gen):
        ws._SNAP["nba"] = {"body": b"{}", "gen": gen, "at": time.time()}
        return dict(ws._SNAP["nba"])
    yield SimpleNamespace(wr=wr, body=body, snap=snap, hold=lambda: self_audit._STATE.__setitem__("gen", self_audit._STATE["gen"] + 1),
                          keep=lambda b, s, src: wr.keep(SRV, "nba", b, s, None, src), src=lambda: wr._sources("nba", time.time()))
    ws.reset()
    wr.reset()


def newest():
    settle()
    return ll.stamps(["nba"]).get("nba", {}).get("v")


def test_a_slower_pass_with_an_older_board_leads_nobody_back(kept):
    a, b, src = kept.body(1.5), kept.body(2.5), kept.src()
    one = kept.snap(1)
    kept.keep(a, one, src)
    two = kept.snap(2)
    kept.keep(b, two, src)
    assert newest() == ver(b)
    got = kept.keep(a, one, src)                                 # started before board 2 was there, over after it
    assert got["body"] == b and kept.wr._READY["nba"]["body"] == b     # its reader gets the newer board
    assert newest() == ver(b) and b'"same":true' in ll.delta("nba", ver(b))[0]
    ll.sent(SimpleNamespace(_v3_on=lambda: True), ("ws_board", "nba"), a, '"%s"' % ver(a))
    assert newest() == ver(b)                                    # nor does a reader who still sends the older one


def test_an_answer_made_before_a_hold_never_brings_the_grade_back(kept):
    kept.keep(kept.body(1.5), kept.snap(1), kept.src())
    old_src, snap = kept.src(), kept.snap(2)
    kept.hold()
    held = kept.body(2.5, None)
    kept.keep(held, snap, kept.src())
    assert newest() == ver(held)
    assert kept.keep(kept.body(2.5, "A"), snap, old_src)["body"] == held       # same board, made before the hold, over after it
    assert newest() == ver(held) and kept.wr._READY["nba"]["body"] == held
    kept.hold()                                                  # and over before the one made after the hold: nobody is told of it
    kept.keep(kept.body(3.5, "A"), snap, old_src)
    assert newest() is None and kept.wr._READY["nba"]["body"] == held


def test_after_a_hold_nothing_is_vouched_for_until_the_board_is_made_again(kept):
    a = kept.body(1.5)
    kept.keep(a, kept.snap(1), kept.src())
    assert newest() == ver(a)
    kept.hold()
    assert newest() is None and json.loads(ll.delta("nba", ver(a))[0]) == {"v": 1, "full": True, "wait": True}
    kept.keep(a, kept.snap(2), kept.src())                       # the hold touched none of its rows: the same version stands again
    assert newest() == ver(a) and b'"same":true' in ll.delta("nba", ver(a))[0]


def test_readers_side_by_side_never_take_a_step_back(kept, monkeypatch):
    """300 readers making and sending boards at their own pace while boards and holds change under them."""
    wr, told, one = kept.wr, [], ll._one
    state, stop = {"n": 1, "snap": kept.snap(1)}, []
    place = {ver(kept.body(n + .5)): n for n in range(1, 60)}
    monkeypatch.setattr(ll, "_one", lambda key, body, v, *a: (one(key, body, v, *a), told.append(place[v])))
    h = SimpleNamespace(_v3_on=lambda: True)

    def reader(seed):
        r = random.Random(seed)
        while not stop:
            src, n, snap = kept.src(), state["n"], state["snap"]
            time.sleep(r.uniform(0, .12))
            e = kept.keep(kept.body(n + .5), snap, src)
            ll.sent(h, ("ws_board", "nba"), e["body"], e["etag"] or '"%s"' % ver(e["body"]))
    ts = [threading.Thread(target=reader, args=(i,)) for i in range(60)]
    [t.start() for t in ts]
    for n in range(2, 16):
        time.sleep(.1)
        kept.hold()
        state.update(snap=kept.snap(n), n=n)
    stop.append(1)
    [t.join() for t in ts]
    settle()
    assert told == sorted(told) and len(set(told)) >= 5, told


def test_a_board_without_an_order_ignores_a_slow_reader_for_a_moment_only(lines, monkeypatch):
    rng = random.Random(12)
    boards = [dump(dict(HEAD, records=[row(rng, i, clock=k) for i in range(30)])) for k in (10, 20, 30)]
    put("dota", boards[1], None)
    put("dota", boards[2], None)
    late = ll.STATS["late"]
    put("dota", boards[1], None)                                 # it has just been left
    put("dota", boards[0], None)                                 # never told of, but its apps were read earlier
    assert ll.stamps(["dota"])["dota"]["v"] == ver(boards[2]) and ll.STATS["late"] == late + 2
    monkeypatch.setattr(ll, "LATE_S", 0.0)                       # later than that it is what the server really shows
    put("dota", boards[0], None)
    assert ll.stamps(["dota"])["dota"]["v"] == ver(boards[0])


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_dotas_board_is_written_with_spaces_and_gets_its_steps_too(lines, tmp_path):
    rng = random.Random(21)
    doc = {"sport": "dota", "records": [dict(row(rng, i, "prizepicks"), sport="dota") for i in range(30)], "feeds": {}, "platforms": {}}
    a = json.dumps(doc).encode()                                 # workspace_dota: the default separators
    put("dota", a)
    doc["records"][4]["offer"]["line"] += 1
    b = json.dumps(doc).encode()
    odd = ll.STATS["odd"]
    put("dota", b)
    ans = json.loads(ll.delta("dota", ver(a), "")[0])
    assert ll.STATS["odd"] == odd and len(ans["steps"][0]["lists"]["records"]["put"]) == 1
    assert node(tmp_path, [{"v": ver(a), "base": a.decode(), "answer": json.dumps(ans), "to": ver(b), "want": b.decode()}]) == ["1", "0"]


def test_no_style_rule_names_anything_that_has_something():
    """'.h-toolbar>:has(>#hub-q)' says "whatever holds the search field": every node that came or went, even the text of a count, then made
    the browser work out the style of the whole page again (0.4 s on a phone). The holder is named instead."""
    import re
    root = Path(ll.__file__).parent / "web"
    bad = []
    for p in root.rglob("*.css"):
        css = re.sub(r"/\*.*?\*/", "", p.read_text(encoding="utf-8"), flags=re.S)
        for sel in re.findall(r"[^{};]*:has\([^{};]*(?=\{)", css):
            if re.search(r"(?:[>+~\s]|^)(?:\*|:not\([^()]*\))?:has\(", re.sub(r"\s+", " ", sel.strip())):
                bad.append(p.name + ": " + sel.strip()[:160])
    assert not bad


def test_every_boards_writer_uses_a_form_the_journal_reads():
    """Dota's was not read: every version was refused and its pages kept waiting for the timed read."""
    import ast
    seen = {}
    for p in sorted(ROOT.glob("workspace_*.py")):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "dumps" and n.args and isinstance(n.args[0], ast.Dict)
                    and "records" in {getattr(k, "value", None) for k in n.args[0].keys}):
                form = [ast.literal_eval(k.value) for k in n.keywords if k.arg == "separators"]
                first = [getattr(k, "value", None) for k in n.args[0].keys][:2] == ["sport", "records"]
                seen.setdefault(p.name, []).append(form == [(",", ":")] or not form and first)      # (plain() looks at the first bytes)
    assert {"workspace_api.py", "workspace_dota.py", "workspace_expansion.py", "workspace_lol.py", "workspace_newsports.py"} <= set(seen)
    assert all(all(v) for v in seen.values()), seen


def test_the_journal_stays_inside_its_bytes(lines, monkeypatch):
    monkeypatch.setenv("SCOUT_LIVE_LINES_KB", "20")
    monkeypatch.setenv("SCOUT_LIVE_LINES_TOTAL_KB", "30")
    rng = random.Random(9)
    for t in range(25):
        for key in ("nba", "nfl"):
            put(key, dump(dict(HEAD, records=[row(rng, rng.randrange(10**6), clock=t) for _ in range(40)])))
    assert all(b.bytes <= 20 * 1024 for b in ll._B.values()) and sum(b.bytes for b in ll._B.values()) <= 30 * 1024
    assert all(b.bytes == sum(len(s[2]) for s in b.steps) for b in ll._B.values()) and ll._B["nba"].steps
    kept = [v for b in ll._B.values() for r in b.rows.values() for v in (r.ids, r.marks)]
    assert all(type(x).__name__ == "array" for x in kept)        # marks, never rows


def test_700_pages_get_one_made_answer(lines, monkeypatch):
    rng = random.Random(4)
    doc = dict(HEAD, records=[row(rng, i) for i in range(400)])
    a = dump(doc)
    put("nba", a)
    doc["records"] = [row(rng, 1000 + i) if i % 9 == 0 else r for i, r in enumerate(doc["records"])]
    b = dump(doc)
    put("nba", b)
    made, pack = [], ll._pack
    monkeypatch.setattr(ll, "_pack", lambda raw, coding: made.append(1) or pack(raw, coding))
    got, gate = [], threading.Event()

    def page():
        gate.wait()
        got.append(ll.delta("nba", ver(a), "br")[0])
    ts = [threading.Thread(target=page) for _ in range(200)]
    [t.start() for t in ts]
    gate.set()
    [t.join() for t in ts]
    assert len(got) == 200 and len(set(got)) == 1 and len(made) == 1


# ---- the route
def _get(env, name, **q):
    return get(env, name + "?" + "&".join(f"{k}={v}" for k, v in q.items()))


def test_the_route_answers_from_memory_and_keeps_the_board_made(env, lines, monkeypatch):
    asked = []
    monkeypatch.setattr(ll, "PUMP_S", .05)
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    body = {"b": dump(dict(HEAD, sport="cs2", records=[]))}

    def board(h, srv, key):
        asked.append(key)
        h.send_shared(("ws_board",), 200, body["b"], keep=60)
    monkeypatch.setattr(workspace_api, "_live_board", board)
    st, first = _get(env, "live", on="cs2,nope,cs2:nope")
    assert st == 200 and first["b"] == {}
    t0 = time.time()
    while not ll.stamps(["cs2"]) and time.time() - t0 < 5:
        time.sleep(.01)
    got = _get(env, "live", on="cs2")[1]
    assert got["b"]["cs2"]["v"] == ver(body["b"]) and got["every"] >= 5 and set(asked) == {"cs2"}
    old, body["b"] = body["b"], dump(dict(HEAD, sport="cs2", records=[dict(row(random.Random(1), 1), sport="cs2")]))
    t0 = time.time()
    while _get(env, "live", on="cs2")[1]["b"]["cs2"]["v"] == ver(old) and time.time() - t0 < 5:
        time.sleep(.01)
    out = _get(env, "live", board="cs2", since=ver(old))[1]
    assert out["to"] == ver(body["b"]) and out["steps"][0]["from"] == ver(old)
    assert _get(env, "live", board="nope", since=ver(old))[0] == 404
    assert _get(env, "live", board="cs2", since="../x")[1] == {"v": 1, "full": True}


@pytest.mark.parametrize("kept", ["1", "0"])
def test_every_way_a_board_goes_out_is_stamped(env, lines, monkeypatch, kept):
    """Boards reach the page by three roads (workspace_ready, league_ready, send_shared): a new road without a stamp fails here."""
    import league_ready
    monkeypatch.setattr(league_ready, "on", lambda: kept == "1")
    monkeypatch.setattr("server.Handler._v3_on", lambda self: True)
    league_ready.reset()
    texts, real, errors = [], league_ready._text, ll.STATS["errors"]
    monkeypatch.setattr(league_ready, "_text", lambda srv, e: texts.append(e["etag"]) or real(srv, e))
    sent = []
    for sport in workspace_api.read_sports():
        st, doc = _get(env, "board", sport=sport)
        if st == 200 and doc.get("records"):
            sent.append(sport)
    assert "cs2" in sent
    settle()
    assert set(ll.stamps(sent)) == set(sent), (sent, ll.state())
    n = len(texts)
    ll.reset()                                              # and the same from the page's own question alone, with nobody reading a board
    monkeypatch.setattr(ll, "PUMP_S", .05)
    t0 = time.time()
    while set(_get(env, "live", on=",".join(sent))[1]["b"]) != set(sent) and time.time() - t0 < 20:
        time.sleep(.05)
    assert set(ll.stamps(sent)) == set(sent), ll.state()
    time.sleep(1)
    assert len(texts) - n <= 2 * len(sent)                  # a kept board is unpacked once a version, not at every look
    assert ll.STATS["errors"] == errors, ll.state()


def test_a_kept_boards_next_version_reaches_the_pages(env, lines, monkeypatch):
    """CS2, LoL and the other leagues are sent from a kept answer that a worker makes again (league_ready): its next version is a step."""
    import league_ready
    import server
    monkeypatch.setenv("SCOUT_LEAGUES_READY", "1")
    monkeypatch.setattr("server.Handler._v3_on", lambda self: True)
    monkeypatch.setattr(league_ready, "_feeds_due", lambda srv: False)
    league_ready.reset()
    before = _get(env, "board", sport="cs2")[1]
    settle()
    old = ll.stamps(["cs2"])["cs2"]["v"]
    snap = dict(workspace_api.snapshot(server))
    doc = json.loads(snap["body"])
    doc["records"][0]["offer"]["line"] += 1
    snap.update(body=dump(doc), gen=snap["gen"] + 1, at=time.time())
    monkeypatch.setattr(workspace_api, "_SNAP", snap)
    monkeypatch.setattr(workspace_api, "snapshot", lambda srv: snap)
    assert league_ready.refresh(server, "cs2", workspace_api._ready_board, lambda srv, sport: snap), league_ready.STATS
    after = _get(env, "board", sport="cs2")[1]
    settle()
    assert after["records"][0]["offer"]["line"] == before["records"][0]["offer"]["line"] + 1
    now = ll.stamps(["cs2"])["cs2"]["v"]
    assert now != old
    out = _get(env, "live", board="cs2", since=old)[1]
    assert out["to"] == now and out["steps"][0]["lists"]["records"]["put"][0] == [0, after["records"][0]]
    league_ready.reset()


def test_an_apps_own_tab_goes_the_same_way(env, lines, monkeypatch):
    import book_providers
    import workspace_books
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    monkeypatch.setattr("server.Handler._v3_on", lambda self: True)
    monkeypatch.setattr(book_providers, "providers", lambda: {"dabble": {"sports": ["cs2"], "source": "direct"}})
    monkeypatch.setattr(book_providers, "enabled", lambda pid: True)
    monkeypatch.setattr(book_providers, "start", lambda d: None)
    monkeypatch.setattr(workspace_api, "_member_tab", lambda sport, book, st, body: body)
    rng = random.Random(6)
    doc = dict(HEAD, sport="cs2", records=[dict(row(rng, i, "dabble"), sport="cs2") for i in range(20)])
    body = [dump(doc)]
    monkeypatch.setattr(workspace_books, "board", lambda srv, sport, pid: (200, body[0]))
    st, got = _get(env, "book-board", sport="cs2", book="dabble")
    assert st == 200 and len(got["records"]) == 20
    settle()
    assert ll.stamps(["cs2:dabble"])["cs2:dabble"]["v"] == ver(body[0])
    old = body[0]
    doc["records"][3]["offer"]["line"] += 1
    body[0] = dump(doc)
    _get(env, "book-board", sport="cs2", book="dabble")
    settle()
    out = _get(env, "live", board="cs2:dabble", since=ver(old))[1]
    assert out["steps"][0]["lists"]["records"]["put"][0][1] == doc["records"][3]
    assert _get(env, "live", board="cs2:other", since=ver(old))[0] == 404


def test_switched_off_the_route_and_the_script_are_not_there(env, monkeypatch):
    import ui_v3
    monkeypatch.setattr(workspace_api, "_v3_request", lambda h: True)
    assert b"root.ScoutLiveSteps" in ui_v3.bundle("member.js")
    monkeypatch.setenv("SCOUT_LIVE_LINES", "0")
    assert _get(env, "live", on="cs2")[0] == 404 and b"root.ScoutLiveSteps" not in ui_v3.bundle("member.js")
    ll.reset()
    ll.note("nba", b"{}", '"%s"' % ver(b"{}"))
    assert not ll._B and not ll._QUEUE


def test_a_reader_that_fails_never_reaches_the_member(env, lines, monkeypatch):
    monkeypatch.setattr(ll, "note", lambda *a: 1 / 0)
    h = SimpleNamespace(_v3_on=lambda: True)
    before = ll.STATS["errors"]
    ll.sent(h, ("ws_board",), b"{}", '"x"')
    assert ll.STATS["errors"] == before + 1
