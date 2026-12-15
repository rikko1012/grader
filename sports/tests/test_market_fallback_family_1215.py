"""The Market cell may use older prices only from independent books at this line."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from sports import board_view, market_view
from sports.tests import helpers as h
from sports.tests.test_market_view import EV, NOW, book, devig, items

OLDER = "2026-10-23T19:45:00Z"
STALE = "2026-10-23T19:48:00Z"


def snapshot(*quotes, enabled=True):
    rows = items(*quotes)
    view = market_view.row_view([x[:2] for x in rows], rows, EV, NOW, "nba", 0, fallback=enabled)
    return view, [x[0] for x in rows]


def test_same_line_without_an_independent_source_requires_explicit_null():
    # Unibet is fresh and visible but display-only. BetRivers is outside the 15-minute rule.
    quotes = (h.offer(), book("unibet_au", "u"), book("betrivers", "b", observed_at=OLDER))
    view, (pp, au, br) = snapshot(*quotes)
    assert view["hp"] == "prizepicks" and view["fb"]["books"] == ["betrivers", "unibet_au"]
    assert view["fb_at"] == {au: None, br: None}
    assert all(board_view.market_at(view, rid, 20.5) is None for rid in (pp, au, br))
    off, _ = snapshot(*quotes, enabled=False)
    assert {k: v for k, v in view.items() if k not in {"fb", "fb_at"}} == off


@pytest.mark.parametrize("target,relay", [("unibet_au", "oddsapi:betrivers"), ("fanduel", "oddsapi:fanduel")])
def test_retains_the_independent_book_price_and_its_own_age(target, relay):
    view, (pp, a, b, other, moved) = snapshot(
        h.offer(),
        book(target, "a", observed_at=OLDER),
        book(relay, "b", observed_at=OLDER),
        book("bovada", "other", over=2.50, under=1.50, observed_at=STALE),
        book("betrivers", "moved", line=21.5, observed_at=OLDER),
    )
    assert view["fb"]["age"] == 1200 and view["fb"]["n"] == 3
    assert view["fb_at"][a] == view["fb_at"][b]
    price = view["fb_at"][a]
    assert price["books"] == ["bovada"] and price["n"] == 1 and price["age"] == 1020
    assert price["po"] == pytest.approx(devig(2.50, 1.50))
    assert set(view["fb_at"][other]["books"]) == {target, relay}
    assert pp not in view["fb_at"] and moved not in view["fb_at"]


def test_non_pickem_headline_retains_the_other_book_and_current_consensus_is_unchanged():
    first = book("fanduel", "a", observed_at=OLDER)
    second = book("betrivers", "b", observed_at=OLDER)
    view, (a, b) = snapshot(first, second)
    assert view["fb"]["books"] == ["betrivers"]
    assert a not in view["fb_at"] and view["fb_at"][b]["books"] == ["fanduel"]
    fresh = (h.offer(), first, book("betrivers", "c"))
    assert snapshot(*fresh) == snapshot(*fresh, enabled=False)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_client_renders_the_serialized_override_without_changing_the_signal():
    quotes = (h.offer(), book("unibet_au", "u"), book("betrivers", "b", observed_at=OLDER))
    own, (pp, au, _) = snapshot(*quotes)
    mixed, _ = snapshot(*quotes, book("bovada", "other", over=2.50, under=1.50, observed_at=STALE))
    payload = json.dumps({"own": own, "mixed": mixed, "pp": pp, "au": au, "now": NOW})
    subprocess.run(
        ["node", "-e", CLIENT],
        input=payload,
        text=True,
        check=True,
        timeout=15,
        cwd=Path(__file__).resolve().parents[2],
    )


CLIENT = """
const R = require('./web/sports/table.js');
const S = require('./web/sports/stats.js');
const assert = require('assert');
const {own, mixed, pp, au, now} = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const q = {r: au, p: 'unibet_au', l: 20.5, d: [1.80, 2.05], t: now, f: 'f'};
const ctx = {now: Date.parse(now), fc: {f: {m: 'sm-1', po: 0.60, pu: 0.4, mu: 21.5, at: now}}};
const row = (mk, changes) => R.propRow({mk, k: 'k', e: 'nba:event:1'}, {...q, ...changes}, ctx);
assert(S.quoteShown(q, ctx.now));
assert.deepStrictEqual(row(own, {p:'prizepicks', r: pp}).marketFallback, own.fb);
assert.strictEqual(row(own).marketFallback, null);
assert.deepStrictEqual(row(mixed).marketFallback, mixed.fb_at[au]);
assert.strictEqual(row(mixed, {l:21.5}).marketFallback, null);
const legacy = {...own, fb_at:undefined, fb:{...own.fb, n:1, books:['oddsapi:betrivers']}};
assert.strictEqual(row(legacy).marketFallback, null);
assert.deepStrictEqual(row(legacy, {p:'bovada'}).marketFallback, legacy.fb);
assert.strictEqual(row({...own, fb_at:{[au]:legacy.fb}}).marketFallback, null);
assert.strictEqual(row({...own, fb_at:{[au]:{...legacy.fb, books:{}}}}).marketFallback, null);
assert.strictEqual(row({...mixed, fb_at:{[au]:{...mixed.fb_at[au], age:1801}}}).marketFallback, null);
assert.strictEqual(row({...mixed, at:{[au]:{po:.5,pu:.5,n:1}}}).marketFallback, null);
const before = row({...mixed, fb_at:undefined, fb:undefined});
const after = row(mixed);
delete before.marketFallback;
delete after.marketFallback;
assert.deepStrictEqual(after, before);
"""
