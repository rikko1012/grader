"""Keep secondary book reads off cold index builds. No fake empty answer or second grade."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import book_tabs
import card_books
import grade_every
import membudget
import server
import workspace_books as wb


@pytest.fixture
def route(monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_LINES_READY", "1")
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(membudget, "process_memory", lambda: {})
    monkeypatch.setattr(book_tabs, "more_sports", lambda: ["nba"])
    monkeypatch.setattr(card_books, "_IDX", {})
    monkeypatch.setattr(card_books, "ready", lambda *_: pytest.fail("nested card wait"))
    monkeypatch.setattr(wb, "records", lambda *_: pytest.fail("read giant board before index"))
    monkeypatch.setattr(grade_every, "board_body", lambda *_: pytest.fail("graded a pending answer"))
    warms = []
    monkeypatch.setattr(card_books, "prepare", lambda srv, sport: warms.append(sport))
    return warms


class Handler:
    def send(self, code, doc, **kw):
        return code, doc, kw

    def send_shared(self, key, code, body, **kw):
        return self.send(code, json.loads(body), **kw)


def test_pending_index_skips_card_wait_and_is_not_cached_as_an_empty_slate(route, monkeypatch):
    key = ("ws_more_props", "nba")
    for _ in range(15):
        code, doc, kw = book_tabs.send_more(Handler(), server, "nba")
        assert code == 202 and doc["warming"] is True and doc["sport"] == "nba"
        assert "records" not in doc and kw["headers"]["Retry-After"] == "4"
    assert route == ["nba"] and key not in server._RESULTS
    # Existing two-second shared failure throttle elapsed. A confirmed empty index may answer.
    server._RESULTS.pop(("!fail", key))
    monkeypatch.setattr(card_books, "peek_ready", lambda *_: ({}, 1))
    monkeypatch.setattr(wb, "records", lambda *_: ([], {}))
    monkeypatch.setattr(book_tabs, "_rows", lambda *_: [])
    monkeypatch.setattr(grade_every, "board_body", lambda sp, body, cut: body)
    assert book_tabs.send_more(Handler(), server, "nba")[:2] == (200, {"sport": "nba", "records": []})


def test_missing_board_and_unknown_provider_do_not_become_an_empty_success(route, monkeypatch):
    monkeypatch.setattr(card_books, "peek_ready", lambda *_: ({}, 1))
    monkeypatch.setattr(wb, "records", lambda *_: (None, None))
    assert book_tabs.more_props(server, "nba")[0] == 503
    monkeypatch.setattr(wb, "records", lambda *_: ([], {}))
    monkeypatch.setattr(book_tabs, "bp_enabled", lambda p: True)
    monkeypatch.setattr(book_tabs, "_rows", lambda *_: None)
    assert book_tabs.more_props(server, "nba")[0] == 503


def test_synchronous_missing_index_cannot_advertise_a_warm_job(route, monkeypatch):
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    monkeypatch.setattr(card_books, "ready", lambda *_: (None, 0))
    monkeypatch.setattr(wb, "records", lambda *_: ([], {}))
    assert book_tabs.more_props(server, "nba")[0] == 503


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_member_rechecks_warming_only_while_still_here():
    text = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text("utf8")
    block = text[text.index("  const moreAt="):text.index("  async function loadExtra()")]
    script = r"""
const assert=require("node:assert/strict"), H={sport:"nba",book:"all",section:"board",extraRecs:[{id:"prior"}]},
      R={me:{features:{more_props:["nba","nfl"]}}}, document={hidden:false};
let calls=0, paints=0, waits=[], source, wake;
const isOpen=()=>true, isMore=x=>true, paintBoard=()=>paints++;
const api=async()=>{calls++;return source()};
const setTimeout=(done,ms)=>{waits.push(ms); wake=done};
const settle=()=>new Promise(done=>setImmediate(done));
""" + block + r"""
(async()=>{
  source=()=>({sport:"nba",warming:true,retry_s:4});
  const first=loadMore(); await settle(); await loadMore(); await settle();
  assert.equal(calls,1); assert.equal(paints,0); assert.deepEqual(H.extraRecs,[{id:"prior"}]);
  assert.ok(waits[0]>=4000 && waits[0]<5000);
  source=()=>({sport:"nba",records:[{id:"fresh"}]}); wake(); await first;
  assert.equal(calls,2); assert.equal(paints,1); assert.deepEqual(H.extraRecs,[{id:"fresh"}]);
  H.sport="nfl"; source=()=>({sport:"nfl",warming:true});
  const gone=loadMore(); await settle(); H.sport="nba"; wake(); await gone;
  assert.equal(calls,3);
  H.sport="nfl"; const giveup=loadMore(); await settle();
  for(let i=0;i<3;i++){wake();await settle();}
  await giveup; assert.equal(calls,7);assert.equal(waits.length,5);
  assert.equal(paints,1); console.log("done")
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    run = subprocess.run(["node", "-e", script], capture_output=True, timeout=8, text=True)
    assert run.returncode == 0 and "done" in run.stdout, run.stderr
