"""A shared board may outlive a renewed quote's original 1P research."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from offer_contracts import new_sports_prices as prices, nhl_period
from sports.new_sports import member_research
from sports.tests.test_pp_nhl_period_research_1226 import attach, offer, setup
from tests.test_new_sports_prices_1226_web import fixture
import server
import workspace_api as api
import workspace_newsports as web


@pytest.mark.parametrize("lag", [0, 1, 160])
def test_renewed_nhl_ladder_keeps_every_price_without_outliving_evidence(tmp_path, monkeypatch, lag):
    monkeypatch.setenv("SCOUT_PP_PERIOD_PRICES", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    for key, val in (("_RESULTS", {}), ("_RES_BYTES", [0., 0.]), ("_INFLIGHT", {}), ("_SWEPT", [0.])):
        monkeypatch.setattr(server, key, val)
    monkeypatch.setattr(web, "_SNAP", {})
    monkeypatch.setattr(api, "pools_due", lambda: None)
    doc, primary, full, now = fixture(monkeypatch)
    clock = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(web, "time", clock)
    block = doc["research_prices"][prices.PP]
    built = datetime.fromisoformat(doc["built_at"])
    checked = built - timedelta(seconds=lag)
    original = prices.iso(checked.timestamp() - 1)
    start = prices.iso(now + 3000)
    setup(tmp_path, monkeypatch)
    events, players = member_research.discover.load()
    events[0].update(observed_at=original, start=start)
    players[0]["observed_at"] = original
    offers = [offer(stat, start=start, observed_at=original) for stat in nhl_period.LABELS]
    prior = attach(tmp_path, offers, now=checked)
    # Price-only renewal via the same path as current_quotes.current. The
    # identity and split log are valid now but keep their original deadline.
    fresh = [dict(o, observed_at=block["seen"]) for o in offers]
    renewed = attach(None, fresh, now=built, previous=prior)
    extras = renewed["research_prices"][prices.PP]["other"]
    assert len(extras) == 4
    for entry in extras:
        row, _ = prices.extra("nhl", block["seen"], entry, now)
        assert row["period_until"] == checked.timestamp() + prices.ANALYSIS_LIFE > now
    block["other"].extend(extras)
    snap = web.snapshot(server, "nhl")
    index = snap["index"]
    public = {r["offer"]["offer_id"]: r for r in json.loads(snap["body"])["records"]}
    assert set(index) == {(prices.PP, rid) for rid in (primary, full, *map(prices.rid, fresh))}
    assert index[prices.PP, full]["rec"]["history"]["l10"]["n"] == 5
    assert not index[prices.PP, primary]["rec"].get("price_ladder_only")
    for o in fresh:
        rid = prices.rid(o)
        item = index[prices.PP, rid]
        rec = item["rec"]
        assert rec["market"]["period"] == "first_period" and rec["ladder_size"] == 2
        assert rec["view_only"] and rec["research_only"] and not rec["slip_ok"] and not rec["scout"]["units"]
        assert bool(rec["history"]["l10"]) == (lag == 0)
        assert public[rid]["history"]["l10"] == rec["history"]["l10"]
        assert rec["player"]["id"] == (o["player_id"] if lag else "nhl:nhl:4")
        assert rec["event"]["id"] == (o["event_id"] if lag else "nhl:nhl:900")
        times = (now, checked.timestamp() + prices.ANALYSIS_LIFE) if lag else (now,)
        for tick in times:
            clock.time = lambda tick=tick: tick
            assert web.snapshot(server, "nhl") is snap  # no rebuild to remove an expired count
            code, card = web.line_doc(server, "nhl", prices.PP, rid, snap=snap)
            assert code == 200 and not card["forecast"]
            assert bool(card["history"]["series"]) == (lag == 0)
            assert [(p["line_type"], p["line"], p["over"], p["under"]) for p in card["price_ladder"]] == [
                ("goblin", .5, True, False), ("demon", 1.5, True, False)]
            assert all(p["seen_at"] == block["seen"] for p in card["price_ladder"])
