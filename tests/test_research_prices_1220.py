"""Expired, moved, held and differently settled prices must not cross onto Form."""
import copy
import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import workspace_books as wb
import workspace_ev as we
import workspace_live_prices as live
import workspace_market_edge as me
from gradecore import fair, parity

NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parents[1]
NOW = int(time.time())


def evaluate(examples):
    if not NODE:
        pytest.skip("Node not installed")
    src = """
        const p=require('./web/v3/research-prices.js');
        const inputs=JSON.parse(require('fs').readFileSync(0,'utf8'));
        process.stdout.write(JSON.stringify(inputs.map(([r,mx,at,side]) =>
            [p.chance(r,side,at),p.book(r,side,mx,at),p.entry(r,side,at)])));
    """
    answer = subprocess.run([NODE, "-e", src], cwd=ROOT, input=json.dumps(examples), capture_output=True,
                            text=True, encoding="utf-8", check=True, timeout=20)
    return json.loads(answer.stdout)


def offer(sport="nba", app="prizepicks"):
    stat = {"nba": "points", "nfl": "rec", "cs2": "kills"}.get(sport, "fixture")
    row = {"sport": sport, "event": {"id": "fixture-match", "start_utc": wb._iso(NOW + 1800), "status": "scheduled"},
           "player": {"key": "fixture-player", "name": "Example"},
           "market": {"stat": stat, "period": "full_game", "line_type": "standard"},
           "offer": {"line": 5, "offer_id": "row", "revision": "rev-1", "platform": app, "seen_at": wb._iso(NOW - 45),
                     **{k: {"offered": True, "price": 1.90, "payout": 1 if app == "underdog" else None}
                        for k in ("over", "under")}},
           "scout": {"side": "over", "p_side": .54, "p_over": .54, "p_under": .36, "p_push": .10, "grade": "B"},
           "state": {"kind": "ok"}}
    row["parity"] = parity.of_record(row)
    return row


def snapshot(r, old=80):
    o = r["offer"]
    prices = [dict(platform=book, line=o["line"], kind="devig", seen_at=wb._iso(NOW - age), over=1.8, under=2.0)
              for book, age in [("fanduel", old), ("betrivers", 60)]]
    x = dict(p=o["platform"], rid=o["offer_id"], rev=o["revision"], l=o["line"], e=r["event"]["id"],
             pkey=r["player"]["key"], st=r["market"]["stat"], scope=r["market"]["period"], books=(prices, []))
    return {"body": json.dumps({"records": [r]}).encode(), "index": {(x["p"], x["rid"]): x}, "feeds": {}}


def market(monkeypatch, r, body):
    monkeypatch.setattr(we, "_FAIR", {})
    monkeypatch.setattr(we, "_LEGS", {})
    monkeypatch.setattr(live, "active", lambda *args: {})
    monkeypatch.setattr(wb, "records", lambda _, sp: ([r], body) if sp == r["sport"] else (None, None))
    return me.edges(None, r["sport"], [r], NOW)[r["offer"]["platform"] + "|row"]


@pytest.mark.parametrize("sport, app", [("nba", "prizepicks"), ("nfl", "underdog")])
def test_evidence_must_match_every_identity_and_source_clock(monkeypatch, sport, app):
    r = offer(sport, app)
    old = fair.FRESHNESS_S["sportsbook"] - 68
    d = market(monkeypatch, r, snapshot(r, old=old))
    proof = d["evidence"]
    assert proof["until"] == (NOW + 68) * 1000
    assert proof["n"] == 2 and proof["over"] == d["fav"]["p"]
    assert proof["under"] != pytest.approx(1 - proof["over"])
    # A hit in the fair-price memo must never reset the apparent source clock.
    refreshed = me.edges(None, sport, [r], NOW + we.TTL - 2)[app + "|row"]
    assert refreshed["evidence"] == proof
    cases = [[r, d, NOW * 1000, side] for side in ("over", "under")]
    for parent, key in [("event", "id"), ("player", "key"), ("market", "stat"), ("market", "period"),
                        ("offer", "platform"), ("offer", "offer_id"), ("offer", "revision"), ("offer", "line")]:
        changed = copy.deepcopy(r)
        changed[parent][key] = 5.5 if key == "line" else "changed"
        cases.append([changed, d, NOW * 1000, "over"])
    for change in [{"n": 1}, {"until": NOW * 1000}, {"at": (NOW + 2) * 1000}, {"under": None}]:
        cases.append([r, {**d, "evidence": {**proof, **change}}, NOW * 1000, "over"])
    # A board-only model-market hint or old market edge lacks a quote identity and expiry.
    cases.append([{**r, "market_chance": {"p_over": .62, "p_under": .38, "sources": 4}},
                  {"fav": d["fav"]}, NOW * 1000, "over"])
    a, b, *invalid = evaluate(cases)
    assert a[0] == pytest.approx(.6) and a[1] == proof["over"] and a[2]["be"] == r["parity"]["be"]
    assert b[0] == pytest.approx(.4) and b[1] == proof["under"] and b[2] is None
    assert all(x[1] is None for x in invalid)


def test_stale_feed_and_cached_price_cannot_transfer(monkeypatch):
    r = offer()
    for field in ("e", "pkey", "st", "rev"):
        s = snapshot(r)
        s["index"]["prizepicks", "row"][field] = "other"
        assert "evidence" not in market(monkeypatch, r, s)
    s = snapshot(r)
    s["feeds"]["prizepicks"] = {"state": "stale"}
    assert "evidence" not in market(monkeypatch, r, s)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert "evidence" not in market(monkeypatch, r, snapshot(r))


def test_no_assumed_payout_or_held_chance(monkeypatch):
    r = offer("nfl", "underdog")
    d = market(monkeypatch, r, snapshot(r))
    cases = []
    for part, changes in [("scout", {"hold": {"short": "held"}}), ("scout", {"chance_withheld": True}),
                          ("scout", {"letter_held": True}), ("scout", {"offer_fact": {"actionable": False}}),
                          ("state", {"kind": "stale"}), ("event", {"status": "started"}),
                          ("event", {"lock_utc": wb._iso(NOW - 1)}), ("offer", {"over": {"offered": False}})]:
        c = copy.deepcopy(r)
        c[part].update(changes)
        cases.append([c, d, NOW * 1000, "over"])
    assert all(row == [None] * 3 for row in evaluate(cases))
    changes = []
    for side in [dict(offered=True, payout=None, price=1.96), dict(offered=True, payout=1.01)]:
        changes.append([{**r, "offer": {**r["offer"], "over": side}}, d, NOW * 1000, "over"])
    changes.append([{**r, "market": {**r["market"], "line_type": "goblin"}}, d, NOW * 1000, "over"])
    changes.append([{**r, "parity": {"be": .4, "entry": "Other"}}, d, NOW * 1000, "over"])
    assert all(row[2] is None for row in evaluate(changes))


def test_conditional_probabilities_depend_on_the_sport_adapter():
    cases = []
    for sp in ("cs2", "lol", "nba", "nfl", "dota", "soccer", "tennis", "cbb", "cfb", "mlb", "wnba", "nhl", "valorant", "cod"):
        r = offer(sp)
        if sp == "nba":
            r["scout"]["shown"] = dict(basis="excl_push", p_side=.6, p_over=.6, p_under=.4, p_push=.1)
        elif sp not in ("cs2", "lol", "nfl"):
            r["scout"].update(p_side=.6, p_over=.6, p_under=.4)
        cases.append([r, None, NOW * 1000, "over"])
    assert all(x[0] == pytest.approx(.6) for x in evaluate(cases))
    cs = offer("cs2")
    cs["offer"]["line"] = 5.5
    cs["scout"].update(p_over=.62, p_side=.62, p_under=None, p_push=None)
    cs["parity"] = parity.of_record(cs, rated=True)
    under = copy.deepcopy(cs)
    under["offer"]["line"] = 6
    a, b, c = evaluate([[cs, None, NOW*1000, "over"], [cs, None, NOW*1000, "under"], [under, None, NOW*1000, "over"]])
    assert a == [.62, None, {"be": cs["parity"]["be"], "ev": cs["parity"]["ev"], "label": cs["parity"]["entry"]}]
    assert b == [None] * 3
    assert c[0] is None and c[2]["ev"] is None
