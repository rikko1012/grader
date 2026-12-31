"""Replay member-only receipts with service and clock changes, no network."""
import contextlib
import json
import shutil
import subprocess
import types

import pytest

import workspace_desk_prices as wire
from tests.test_desk_receipts_1231 import BASE, BOOK, EVENT, JS, RECEIPT, T, payload, row, settings


@pytest.fixture
def prices(monkeypatch):
    source = types.SimpleNamespace(clock=T, active=0, admitted=True)
    source.snap = {"gen": 1, "at": T, "index": {(BOOK, "1"): {**BASE, "lock_utc": T + 3}}}
    monkeypatch.setattr(wire.sports, "_SNAP", {"nba": source.snap})
    monkeypatch.setattr(wire, "_LAST", {})
    monkeypatch.setattr(wire, "time", types.SimpleNamespace(time=lambda: source.clock))
    monkeypatch.setattr(wire.live, "_enabled", lambda: True)

    def lookup(srv, sport, now):
        return {(BOOK, EVENT): (T, [RECEIPT[:4]+[srv, 1.62, "main"]])}

    def active(*args):
        source.active += 1
        return lookup(*args)

    monkeypatch.setattr(wire.live, "active", active)
    monkeypatch.setattr(wire.live, "cached", lookup)
    monkeypatch.setattr(wire.background_turn, "allocation", lambda *a, **kw: contextlib.nullcontext(source.admitted))
    return source


def test_rebuilt_service_cannot_reuse_another_services_prices(prices):
    for srv in (2.4, 2.1, 2.4):
        doc = json.loads(wire._read(srv, "nba"))
        assert doc["groups"][0]["rows"][0][5] == srv


def test_short_lived_receipt_not_served_after_lock(prices):
    first = wire._read(2.4, "nba")
    assert json.loads(first)["groups"][0]["rows"]
    prices.clock += 1
    prices.admitted = False
    assert wire._read(2.4, "nba") is first
    prices.clock += 2
    assert wire._read(2.4, "nba") is None
    assert prices.active == 1
    prices.admitted = True
    assert not json.loads(wire._read(2.4, "nba"))["groups"][0]["rows"]


def test_deadline_crossed_during_serialization(prices, monkeypatch):
    original = wire.compact

    def delay(*a, **kw):
        body = original(*a, **kw)
        prices.clock += 3
        return body

    monkeypatch.setattr(wire, "compact", delay)
    assert wire._read(2.4, "nba") is None
    assert not wire._LAST


def test_bookgame_withdrawal_after_price_expiry():
    assert payload(t=T-1800)["groups"][0]["rows"] == []


@pytest.mark.skipif(not shutil.which("node"), reason="Node missing")
@pytest.mark.parametrize("proof", ["new_game", "locked", "same_family"])
def test_receipt_application(proof):
    script = r"""
    const data=require('./web/v3/desk-data'), math=require('./web/v3/market-calc');
    const assert=require('node:assert/strict');
    const {proof,cfg,a,b,batch}=JSON.parse(require('fs').readFileSync(0,'utf8'));
    const run=(records,receipts=batch)=>data.build({records},{...cfg,receipts}).groups;
    if(proof==='new_game'){
      const newer={...a,offer:{...a.offer,line:21.5,seen_at:cfg.now/1000-1}};
      // A FanDuel game receipt has line A. A later board from that book
      // now carries line B. It cannot prove line A is still available.
      assert.equal(math.pairs(run([b])[0],cfg).length,1);
      for(const records of [[b,newer],[newer,b]]){
        const now=run(records),g=now.find(r=>r.line===20.5);
        assert.equal(math.pairs(g,cfg).length,0);
        assert.deepEqual(g.quotes.map(q=>q.book),['betrivers']);
        assert.equal(now.find(r=>r.line===21.5).quotes[0].book,'fanduel');
      }
      const other={...newer,event:{...newer.event,id:'nba:espn:201'}};
      assert.equal(math.pairs(run([b,other])[0],cfg).length,1);
    }else if(proof==='locked'){
      for(const r of [{...a,event:{...a.event,locked:true}}, {...a,offer:{...a.offer,locked:true}}]){
        assert.equal(run([r],null).length,0);
        assert.equal(run([r]).length,0);
      }
    }else{
      const relay={...a,offer:{...a.offer,platform:'oddsapi:fanduel'}};
      const g=run([relay,a,b])[0];
      assert.equal(g.quotes.filter(q=>q.book==='fanduel').length,1);
      assert.equal(math.pairs(g,cfg).length,1);
      cfg.books.betrivers.family=cfg.books.fanduel.family;
      assert.equal(math.pairs(g,cfg).length,0);
      assert.equal(math.consensus(g,cfg),null);
    }
    """
    b = row("betrivers", T-20)
    b["offer"]["over"]["price"] = 1.7
    b["offer"]["under"]["price"] = 2.2
    doc = dict(proof=proof, cfg=dict(settings("nba"), now=(T+2)*1000), a=row(), b=b, batch=payload())
    subprocess.run(["node", "-e", script], input=json.dumps(doc), text=True, cwd=JS, check=True, timeout=10)
