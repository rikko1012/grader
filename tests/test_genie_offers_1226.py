"""Offline checks for member questions about an exact card and its current options."""
from datetime import datetime
from pathlib import Path
import shutil
import subprocess

import pytest

import card_books
import genie_dialog
import v3_hltv
import workspace_genie_ask


@pytest.fixture
def doc(monkeypatch):
    now = datetime.fromisoformat("2026-12-26T05:50:00+00:00").timestamp()
    monkeypatch.setattr(genie_dialog.time, "time", lambda: now)
    offer = {"platform": "underdog", "platform_label": "Underdog", "offer_id": "a", "line": 14.5,
             "revision": "offer-a", "seen_at": "2026-12-26T05:48:29Z",
             "over": {"offered": True, "payout": .91, "price": 1.8},
             "under": {"offered": True, "payout": 1.05, "price": 2.03}}
    return {"record": {"sport": "cs2", "key": "test", "state": {"kind": "ok"}, "offer": offer,
                       "player": {"key": "athlete", "name": "Player"},
                       "market": {"stat": "hs", "stat_label": "Headshots", "period": "maps12", "period_label": "Maps 1-2"},
                       "event": {"id": "event", "status": "scheduled", "start_utc": "2026-12-26T06:50:00Z"},
                       "scout": {"side": "over", "read_rev": "read-a"}}}


def ask(doc, text, prev=None, side="over"):
    turn = genie_dialog.Turn(doc, text, side, (prev or {}).get("context"))
    assert turn.known is not None, text
    turn.resolve()
    out = turn.answer(doc)
    assert not out["removed_numbers"]
    return out


@pytest.mark.parametrize("surface", ["board", "build"])
@pytest.mark.parametrize("query", ["OmaR Underdog fantasy points", "OmaR fantasy points on Underdog",
                                   "OmaR Underdog fantasy score", "OmaR UD fantasy pts"])
def test_brand_does_not_consume_fantasy_market(surface, query):
    result = workspace_genie_ask.read(query, surface)
    assert result["command"]["stats"] == ["fantasy"]
    assert result["command"]["book"] == "underdog"
    assert [x["text"] for x in result["names"]] == ["omar"]
    assert workspace_genie_ask.read("Underdog Fantasy")["command"] == {"book": "underdog"}


def test_direction_movement_and_explanation(doc):
    over = ask(doc, "What does Over pay?")
    assert over["matched"] and "Over 14.5 pays 0.91x" in over["reply"][0] and "1.05" not in str(over["reply"])
    under = ask(doc, "And the other side?", over)
    assert "Under 14.5 pays 1.05x" in under["reply"][0]
    assert "Under pays more." in ask(doc, "Does the Under pay more?")["reply"]
    assert "full entry" in ask(doc, "What does 0.91x mean?")["reply"][-1]
    assert not ask(doc, "What does 0.91x mean?", side="under")["matched"]
    before = genie_dialog.Turn(doc, "What does Over pay?", "over")
    before.resolve()
    offer = doc["record"]["offer"]
    offer.update(line=15.5, revision="moved", offer_id="b")
    offer["over"]["payout"] = offer["under"]["payout"] = 1.
    assert not before.answer(doc)["matched"]
    assert not ask(doc, "What does Over 14.5 pay?")["matched"]
    assert not ask(doc, "What does 0.91x mean?")["matched"]
    current = ask(doc, "Which side pays more?", under)
    assert "Both sides pay the same." in current["reply"]
    assert current["reply"][0].count("15.5 pays 1.00x") == 2
    assert current["context"]["scope"] != under["context"]["scope"]


@pytest.mark.parametrize("selected", ["over", "under"])
def test_open_option_keeps_own_price_when_other_pauses(doc, selected):
    paused = "under" if selected == "over" else "over"
    offer = doc["record"]["offer"]
    offer[paused] = {"offered": False, "price": None, "payout": None}
    assert ask(doc, f"What does {selected} pay?")["matched"]
    for q in (f"What does {paused} pay?", "Which side pays more?"):
        out = ask(doc, q)
        assert not out["matched"] and selected.title() in out["reply"][0]
        assert "0.91x" not in str(out) and "1.05x" not in str(out)
    offer[paused]["price"] = 1.9
    assert not ask(doc, f"What does {selected} pay?")["matched"]


@pytest.mark.parametrize(("path", "value"), [
    ("offer.seen_at", "2026-12-26T05:35:00Z"), ("offer.seen_at", "2026-12-26T05:50:01Z"),
    ("event.start_utc", "2026-12-26T05:50:00Z"), ("event.lock_utc", "2026-12-26T05:49:00Z"),
    ("offer.expires_at", "invalid"), ("offer.status", "suspended"), ("offer.revision", ""),
    ("offer.over.payout", None), ("offer.over.payout", 0), ("offer.over.offered", False),
    ("offer.over.line", 13.5), ("offer.over.revision", "other"), ("offer.under.locked", True),
    ("offer.under.suspended", True), ("scout.chance_withheld", True), ("scout.hold", {"reason": "held"}),
    ("scout.offer_fact", {"actionable": False}), ("state.kind", "held"),
    ("payout", {"multiplier": {"over": .92, "under": 1.05}}), ("inventory_until", 1),
])
def test_bad_options_and_holds_never_quote_or_charge(doc, path, value):
    target = doc["record"]
    *pieces, last = path.split(".")
    for part in pieces:
        target = target[part]
    target[last] = value
    out = ask(doc, "What does Over pay?")
    assert not out["matched"] and not out["cards"] and "0.91x" not in str(out)


def test_hltv_only_current_counts_including_raw_card(doc):
    record = doc["record"]
    record["offer"]["line"] = 15.5
    tally = {"n": 10, "over": 2, "under": 8, "push": 0}
    record["history"] = {"l10": tally}
    doc["history"] = {"tally": tally, "hltv_series": [{"value": v} for v in (18, 22, 15, 13, 12, 17, 16, 9, 11, 9)]}
    for card in (doc, v3_hltv.scrub(doc)):
        reply = ask(card, "How often did he go over in his last 10?")
        assert "4 of the last 10" in reply["reply"][0]
        assert "2 of the last 5" in ask(card, "And his last five?", reply)["reply"][0]
    assert doc["record"]["history"]["l10"]["over"] == 2
    doc["history"]["hltv_series"] = []
    assert not ask(doc, "How often did he go over in his last 10?")["matched"]


def test_sleeper_listing_cannot_outlive_its_generation(doc, monkeypatch):
    row = doc["record"]
    row.update(sport="nfl", market={"stat": "rush_yds", "stat_label": "Rushing yards", "period": "full_game"})
    quote = {"stat": "rush_yds", "period": "full_game", "book": "sleeper", "book_label": "Sleeper",
             "line": 37.5, "line_type": "standard", "kind": "app", "main": True, "price_kind": "raw",
             "over": {"offered": True, "price": None}, "under": None, "_sleeper_listing": (("gen", 9),),
             "_end": genie_dialog.time.time() + 60}
    monkeypatch.setattr(card_books, "on", lambda: True)
    monkeypatch.setattr(card_books, "ready", lambda *_: ({card_books._key(row): [quote]}, None))
    monkeypatch.setattr(card_books, "_BOARD", {"nfl": (None, {"gen": 10})})
    stale = genie_dialog.with_card_lines(None, "nfl", doc, "over")
    assert stale["card_lines"] == stale["extra_books"] == []
    assert not ask(stale, "What line does Sleeper have?")["matched"]
    monkeypatch.setattr(card_books, "_still_listed", lambda *_: True)
    live = genie_dialog.with_card_lines(None, "nfl", doc, "over")
    assert "Sleeper lists 37.5" in ask(live, "What line does Sleeper have?")["reply"][0]


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for member card handlers")
def test_changed_forecast_drops_the_transcript_and_stops_a_pending_choice():
    script = r"""
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs');
const up=fs.readFileSync('web/upgrade.js','utf8').replace(/\r\n/g,'\n');
const hub=fs.readFileSync('web/upgrade-hub.js','utf8').replace(/\r\n/g,'\n');
const fn=(s,name)=>{
  const start=s.indexOf('function '+name+'('), end=s.indexOf('\n  }\n',start);
  assert(start>0&&end>start); return s.slice(s.slice(start-6,start)==='async '?start-6:start,end+4);
};
const rec={sport:'cs2',key:'x',offer:{platform:'underdog',offer_id:'a',revision:'line'},scout:{read_rev:'first'}};
const P={rec,side:'over'}, R={me:{features:{}}}, G={seq:0}, $=()=>null;
const esc=String,permLine=()=>'',lostLine=()=>'',paintDrawer=()=>{}, calls=[],loads=[];
class ApiError extends Error {status=409;}
const api=async (_,args)=>{calls.push(args);throw new ApiError()};
const loadBoard=async (...args)=>loads.push(args);
const {askHtml,genieAsk}=eval('(()=>{'+['clearChat','askHtml','genieAsk'].map(n=>fn(up,n)).join('\n')+
  '\nreturn {askHtml,genieAsk};})()');
(async()=>{
  askHtml(rec);
  G.context={scope:'old'};G.turns=[{q:'What?',reply:['Old read']}];
  rec.scout.read_rev='second';askHtml(rec);assert(!G.context);assert.equal(G.turns.length,0);
  G.context={scope:'second'};G.turns=[{q:'What?',reply:['Updated read']}];
  await genieAsk('What does Over pay?');
  assert.equal(calls.length,1);assert.equal(calls[0].read_rev,'second');assert.equal(calls[0].revision,'line');
  assert.equal(G.context,null);assert.equal(G.turns.length,0);assert.match(G.err,/forecast/);
  assert.deepEqual(loads,[['cs2',true]]);
  {
  const detail=hub.match(/^  const detailRev = .*;$/m)[0];
  const check=eval('(()=>{'+detail+'\n'+fn(hub,'askOnCard')+'\nreturn {askOnCard,detailRev};})()');
  function unavailableReason(){return null}
  function askOptions(){blocked++}
  const A={seq:0},H={detail:'a',cardTab:'ask'}, C={started:()=>false,say:()=>blocked++};
  let blocked=0,opened=0,sent=0;const active=P.rec;
  function rec(){return active}
  function paintBoard(){}function paintAsk(){}function cardOpen(){return true}
  function $(){return {}}
  function openCard(){opened++;active.scout.read_rev='third'}
  function genieAsk(){sent++}
  await check.askOnCard({id:'a',rev:'line|first',question:'Why?'});
  await check.askOnCard({id:'a',rev:check.detailRev(active),question:'Why?'});
  assert.equal(opened,1);assert.equal(sent,0);assert.equal(blocked,2);
  }
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node", "-e", script], cwd=Path(__file__).resolve().parents[1], check=True, timeout=20)
