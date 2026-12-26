"""A tab hint should not park a reader behind the first full board."""
import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import smoke_ns
import workspace_api as api
import workspace_listings as listings


class Handler:
    def send(self, status, body, **kw):
        return status, body


@pytest.fixture
def setup(monkeypatch):
    adapter = SimpleNamespace(_SNAP={}, snapshot=lambda *_: pytest.fail("waited on a full board"),
                              enabled=lambda: ("nhl",))
    monkeypatch.setattr(api, "_adapter", lambda _: adapter)
    monkeypatch.setattr(api, "_sport_q", lambda h, srv, q: q.get("sport"))
    monkeypatch.setattr(listings, "LIVE", {})
    monkeypatch.setattr(listings, "enabled", lambda: True)
    monkeypatch.setattr(listings, "view", lambda *_: pytest.fail("new listing read"))
    srv = SimpleNamespace(_RG=threading.Lock(), _INFLIGHT={})
    return srv, adapter


def read(srv, sport):
    return api.get_sport_lines(Handler(), srv, {"sport": sport}, None, None, None)


def waiting(sport):
    return {"sport": sport, "warming": True}


@pytest.mark.parametrize("name,sport", [("ws_sports", "nba"), ("ws_expansion", "soccer"),
                                         ("ws_newsports", "nhl")])
def test_cold_wait_only_for_same_active_primary_key(setup, name, sport):
    srv, adapter = setup
    key = (name, sport) if sport == "nhl" else (name, sport, api.units_all.key())
    ev = srv._INFLIGHT[smoke_ns.shared_key(key)] = threading.Event()
    assert read(srv, sport) == (202, waiting(sport))
    assert not ev.is_set() and len(srv._INFLIGHT) == 1
    # A real board already available still makes the decision under all of its ordinary checks.
    snap = adapter._SNAP[sport] = {"body": b"{}", "index": {}}
    adapter.snapshot = lambda *_: snap
    if sport == "nba":
        return
    assert read(srv, sport) == (200, {"sport": sport, "books": []})


def test_confirmed_period_listings_remain_available_while_full_game_builds(setup):
    srv, _ = setup
    now = time.time()
    lock = datetime.fromtimestamp(now + 1200, timezone.utc).isoformat()
    record = {"event": {"lock_utc": lock, "start_utc": lock, "status": "scheduled"}}
    srv._INFLIGHT[smoke_ns.shared_key(("ws_sports", "nfl", api.units_all.key()))] = threading.Event()
    listings.LIVE["nfl"] = {"gen": None, "at": now-1, "stop": now+30,
                            "cards": {("prizepicks","x"): (json.dumps(record), None)}}
    assert read(srv, "nfl") == (200, dict(waiting("nfl"), books=["prizepicks"]))
    cards = listings.LIVE["nfl"].pop("cards")
    listings.LIVE["nfl"]["cards"] = {}
    assert read(srv, "nfl") == (202, waiting("nfl"))
    listings.LIVE["nfl"]["cards"] = cards
    listings.LIVE["nfl"]["stop"] = now - 1
    assert read(srv, "nfl") == (202, waiting("nfl"))
    listings.LIVE["nfl"].update(stop=now + 30, gen=3)
    assert read(srv, "nfl") == (202, waiting("nfl"))


def test_wrong_key_denied_access_and_real_outage_are_not_warming(setup):
    srv, adapter = setup
    srv._INFLIGHT[("ws_newsports", "football")] = threading.Event()
    srv._INFLIGHT[("ws_expansion", "soccer", "other-policy")] = threading.Event()
    adapter.snapshot = lambda *_: None
    assert read(srv, None)[0] == 404
    assert read(srv, "soccer") == (503, {"error": "board_unavailable"})
    assert read(srv, "nhl")[0] == 503
    done = srv._INFLIGHT[("ws_newsports", "nhl")] = threading.Event()
    done.set()
    assert read(srv, "nhl")[0] == 503


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_hint_does_not_replace_a_good_tab_or_mark_an_unknown_slate_empty():
    js = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text(encoding="utf8")
    logic = js[js.index("  const warmingSports="):js.index("  function syncSportTabs()")]
    pending = js[js.index("    const pending=new Set(isExtra"):js.index("    const original=pending.size")]
    script = r"""
const assert=require('node:assert/strict'),R={boards:{nhl:{}}},H={section:'board',sport:'nba',book:'all'},
 document={hidden:false},slateHints=new Map(),hintBusy=new Set(),isOpen=()=>true,allowed=()=>['nhl'],
 visibleSports=()=>[],isExchange=()=>false,isExtra=()=>false,firstOf=()=>false,syncSportTabs=()=>{};
const timers=[], setTimeout=(f,n)=>{timers.push(f);return f},clearTimeout=()=>{};
let reply={sport:'nhl',warming:true},calls=0;
const api=async()=>{calls++;return reply},readHint=(s,f)=>f(),settle=()=>new Promise(r=>setImmediate(r));
""" + logic + "\nfunction pendingTab(){const sports=listedSports();\n" + pending + r"""
return pending.has('nhl')}
(async()=>{
  refreshHints();await settle();
  assert.equal(calls,1);assert.equal(slateHints.has('nhl'),false);
  assert.equal(pendingTab(),true);assert.deepEqual(listedSports(),[]);
  refreshHints(); await settle(); assert.equal(calls,1);
  const known={at:Date.now()-5000,books:['prizepicks']};
  slateHints.set('nhl',known);timers.shift()(); await settle();
  assert.deepEqual(listedSports(),['nhl']);assert.strictEqual(slateHints.get('nhl'),known);
  reply={sport:'nhl',books:[]};timers.shift()();await settle();
  assert.equal(calls,3);assert.deepEqual(listedSports(),[]);assert.equal(pendingTab(),false);
  assert.deepEqual(slateHints.get('nhl').books,[]);console.log('done')
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    run = subprocess.run(["node", "-e", script], capture_output=True, timeout=8, text=True)
    assert run.returncode == 0 and "done" in run.stdout, run.stderr
