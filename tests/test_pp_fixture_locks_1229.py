"""A revised PP tip is never an invitation to reopen a locked member card."""
import json
from copy import deepcopy

import pytest

import workspace_listings as web
from tests.test_market_ladders_1226 import NOW, PP, slate


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("standard", [True, False])
def test_earlier_lock_governs_all_cards_even_when_listing_is_cached(monkeypatch, sport, standard):
    src = slate(sport, standard)
    book = src["books"][0]
    before = web.build(sport, None, src, NOW)
    assert len(before["ladders"]) == (4 if standard else 3)
    first, current = int(NOW // 60 * 60 + 60), int(NOW // 60 * 60 + 840)
    gid = book["ladders"][0][0][1]
    book["prior_locks"] = {gid: [first, current]}
    for r in book["rows"]:
        r[1] = current
        r.append(first)
    for ident, _ in book["ladders"]:
        ident[0] = current
        ident.append(first)
    monkeypatch.setattr(web.time, "time", lambda: first - 1)
    view = web.build(sport, None, src, first - 1)
    assert view["stop"] == first and len(view["ladders"]) == len(before["ladders"])
    for rid in view["ladders"]:
        status, raw = web.line(view, PP, rid)
        doc = json.loads(raw)
        rec = doc["record"]
        assert status == 200 and rec["view_only"] and not rec["slip_ok"] and not rec["scout"]["grade"]
        assert rec["event"]["start_utc"] == web._iso(current)
        assert rec["event"]["lock_utc"] == web._iso(first)
        assert {x["expires_at"] for x in doc["price_ladder"]} == {web._iso(first)}
    monkeypatch.setattr(web.time, "time", lambda: first)
    assert not any(web.line(view, PP, rid) for rid in view["ladders"])
    assert not web.build(sport, None, src, first)
    for mode in ("missing", "other_game", "wrong_expiry", "large_shift"):
        bad = deepcopy(book)
        if mode == "missing":
            bad.pop("prior_locks")
        if mode == "other_game":
            bad["prior_locks"]["other_game"] = bad["prior_locks"].pop(gid)
        if mode == "wrong_expiry":
            bad["prior_locks"][gid][0] -= 60
        if mode == "large_shift":
            bad["prior_locks"][gid][1] += 3600
        assert not web.build(sport, None, dict(books=[bad]), NOW)
