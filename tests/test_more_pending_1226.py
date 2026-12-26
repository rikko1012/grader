"""Only an actual pending producer may turn a refused or timed-out extra read into 202."""
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

import background_turn as bt
import book_tabs
import card_books
import grade_every
import server
import smoke_ns
import workspace_books as wb
from tests.test_more_props_warm_1226 import Handler, route  # noqa: F401

MORE = ("ws_more_props", "nba")
CARD = ("ws_card_books", "nba")


@pytest.fixture
def full(route, monkeypatch):
    slots = threading.BoundedSemaphore(3)
    for _ in range(3):
        assert slots.acquire(blocking=False)
    monkeypatch.setattr(card_books, "_MAKING", set())
    monkeypatch.setattr(bt, "_HEAVY", slots)
    monkeypatch.setattr(bt, "COLD_WAIT_S", .003)
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    return slots


def ask():
    return book_tabs.send_more(Handler(), server, "nba")


PENDING = (202, {"sport": "nba", "warming": True, "retry_s": 4}, {"headers": {"Retry-After": "4"}})
DOWN = (503, {"error": "more_props_unavailable"}, {})


@pytest.mark.parametrize("producer", ["queue", "card", "aged"])
def test_full_slots_while_index_is_actually_starting_do_not_grade_or_warm_again(full, route, monkeypatch, producer):
    if producer == "queue":
        card_books._MAKING.add("nba")
    else:
        server._INFLIGHT[CARD] = threading.Event()
    if producer == "aged":
        card_books._IDX["nba"] = ({}, time.time() - card_books.READY_S - 1)
    assert ask() == PENDING
    assert ask() == PENDING
    assert server._RESULTS[("!fail", MORE)][1] is server._ADMISSION_BUSY and MORE not in server._RESULTS
    assert not route
    assert bt.report()["by_class"]["cold"]["prices"]["admission_503"] == 2
    # The same failure token is not proof this producer is still working.
    card_books._MAKING.clear()
    server._INFLIGHT.clear()
    assert ask() == DOWN
    full.release()
    server._RESULTS.pop(("!fail", MORE))
    monkeypatch.setattr(card_books, "peek_ready", lambda *_: ({}, time.time()))
    monkeypatch.setattr(wb, "records", lambda *_: ([], {}))
    monkeypatch.setattr(book_tabs, "_rows", lambda *_: [])
    monkeypatch.setattr(grade_every, "board_body", lambda sport, body, cut: body)
    assert ask()[:2] == (200, {"sport": "nba", "records": []})


@pytest.mark.parametrize("reason", ["nothing", "other", "private", "done", "ready", "disabled", "copied", "failed"])
def test_capacity_alone_and_real_source_errors_stay_503(full, route, monkeypatch, reason):
    if reason == "other":
        card_books._MAKING.add("nfl")
        server._INFLIGHT[("ws_more_props", "nfl")] = threading.Event()
    elif reason == "private":
        server._INFLIGHT[("test_ns",) + CARD] = threading.Event()
    elif reason != "nothing":
        server._INFLIGHT[CARD] = threading.Event()
        if reason == "done":
            server._INFLIGHT[CARD].set()
        elif reason == "ready":
            card_books._IDX["nba"] = ({}, time.time())
        elif reason == "disabled":
            monkeypatch.setenv("SCOUT_CARD_LINES_READY", "0")
        else:
            # Matching public bytes or a real provider failure are not server admission evidence.
            impostor = tuple(list(server._ADMISSION_BUSY)) if reason == "copied" else (503, b'{"error":"prices_unavailable"}')
            assert impostor is not server._ADMISSION_BUSY
            monkeypatch.setattr(server, "shared", lambda *a, **k: impostor)
    assert ask() == DOWN
    assert not route


def test_local_namespace_mapping_is_respected_even_if_logged_keys_expand(full, monkeypatch):
    monkeypatch.setattr(smoke_ns, "LOGGED_KEYS", smoke_ns.LOGGED_KEYS | {CARD[0], MORE[0]})
    server._INFLIGHT[CARD] = threading.Event()
    card_books._MAKING.add("nba")
    with smoke_ns.scope("testing"):
        assert ask() == DOWN
        server._INFLIGHT[("test_ns",) + CARD] = threading.Event()
        assert ask() == PENDING
    assert not smoke_ns.active()


def test_only_a_still_working_more_props_leader_survives_the_ten_second_wait(full, route, monkeypatch):
    event = server._INFLIGHT[MORE] = threading.Event()
    observed = []
    monkeypatch.setattr(event, "wait", lambda seconds: observed.append(seconds) or False)
    assert ask() == PENDING
    assert observed == [10] and not route and MORE not in server._RESULTS
    event.set()
    assert ask() == DOWN
    for key in [CARD, ("ws_more_props", "nfl"), ("test_ns",) + MORE]:
        def nested(*a, **k):
            raise server.SharedWaitTimeout(key)
        monkeypatch.setattr(server, "shared", nested)
        event.clear()
        assert ask() == DOWN
    assert book_tabs.send_more(Handler(), server, None)[0] == 404


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_mounted_page_preserves_rows_past_ten_seconds_until_a_confirmed_answer():
    source = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text("utf8")
    block = source[source.index("  const moreAt="):source.index("  async function loadExtra()")]
    script = r"""
const assert=require('node:assert/strict'), document={hidden:false}, R={me:{member:'one',features:{more_props:['nba']}}},
      H={sport:'nba',book:'all',section:'board',extraRecs:[{id:'prior'}]};
let opened=true, calls=0, paints=0, waits=[], wake, answer;
const isOpen=()=>opened, isMore=()=>true, paintBoard=()=>paints++,
      api=async()=>{calls++;return answer()}, settle=()=>new Promise(done=>setImmediate(done)),
      pending=()=>({sport:'nba',warming:true,retry_s:4}),
      setTimeout=(fn,ms)=>{wake=fn;waits.push(ms)};
""" + block + r"""
(async()=>{
  answer=()=>{throw {status:503}};
  const one=loadMore();await settle();answer=pending;
  for(let i=0;i<2;i++){wake();await settle();await loadMore();}
  assert.equal(calls,3);assert.equal(paints,0);
  assert.ok(waits[0]>=4000&&waits[1]>=10000&&waits[2]>=20000);
  assert.deepEqual(H.extraRecs,[{id:'prior'}]);assert.equal(moreAt.nba,undefined);
  answer=()=>({sport:'nba',records:[]});wake();await one;
  assert.equal(calls,4);assert.equal(paints,1);assert.deepEqual(H.extraRecs,[]);
  for(const leave of [()=>{opened=false},()=>{document.hidden=true},()=>{H.sport='nfl'},
                      ()=>{H.book='other'},()=>{H.section='account'},()=>{R.me.member='two'},
                      ()=>{R.me.features.more_props=[]}]){
    opened=true;document.hidden=false;H.sport='nba';H.book='all';H.section='board';
    R.me.member='one';R.me.features.more_props=['nba'];answer=pending;
    const before=calls, delayed=loadMore();await settle();leave();wake();await delayed;
    assert.equal(calls,before+1);assert.equal(paints,1);assert.equal(moreLoading.size,0);
  }
  console.log('ok');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=8)
    assert proc.returncode == 0 and "ok" in proc.stdout, proc.stderr
