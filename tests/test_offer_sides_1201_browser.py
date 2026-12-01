"""os-3 in the page members see (v3 hub, real Handler, LABELLED TEST FIXTURES only).

A PrizePicks Over-only tennis line graded "Lean" on the Over at 11.8% (the model's own Under 88.2% is not offered) reads
"Model: Under 88.2%" with the definite fact "Only Over offered": no "Lean Over", no stake, no Add button (Info opens the card), the
card has no add for it, a click on the row never puts it on the slip, and Auto-build (the server's generate route) never uses it.
A soccer line whose Grader side is not offered reads "Under not offered". Desktop and phone widths."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

pw = pytest.importorskip("playwright.sync_api")
expect = pw.expect

import workspace_expansion as adapter
import workspace_sports
import slip_quality
from tests.test_expansion_main_board import source, forecast_fixture, forecast_key
from tests.test_upgrade_browser import browser, env, ctx, open_page, no_h_scroll, DESK, PHONE  # noqa: F401


@pytest.fixture
def expansion_v3(env, monkeypatch):
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
    monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    for k in ("SCOUT_SIDE_FACTS", "SCOUT_ONESIDED_STAKE_RULE", "SCOUT_UNITS_ALL"):
        monkeypatch.delenv(k, raising=False)
    original = workspace_sports.call
    docs = {s: source(s) for s in adapter.SPORTS}

    def call(srv, path, query=None, **kwargs):
        if path == "/api/sports/expansion/board":
            return docs[query["sport"]], None
        return original(srv, path, query, **kwargs)
    monkeypatch.setattr(workspace_sports, "call", call)
    return docs


def _lean_over_at_11_8(doc):
    offer = doc["offers"][0]
    offer["sides"] = {"over": {}}                                   # PrizePicks lists the More only
    facts = doc["research"][adapter._key(offer)]
    f = forecast_fixture(offer, facts)
    f.update(side="over", p_over=0.1183653, p_under=0.8816347, p_side=0.1183653, projection=1.3, grade="Lean",
             grade_reason=["no edge against break-even"])
    doc["forecasts"] = {forecast_key(offer): f}
    assert adapter._forecast(offer, facts, doc["forecasts"]) == f
    return offer


@pytest.mark.parametrize("size", [DESK, PHONE])
def test_v3_one_sided_low_chance_line_is_a_model_estimate_not_a_pick(ctx, env, expansion_v3, size):
    import server
    _lean_over_at_11_8(expansion_v3["tennis"])
    p = open_page(ctx, env, "/#scout/board?sport=tennis", size)
    rows = p.locator("#hub-rows")
    expect(rows).to_contain_text("Only Over offered", timeout=30000)
    row = p.locator("#hub-rows tr[data-record]", has_text="Verified Player").first
    t = row.inner_text()
    assert "Model:" in t and "Under" in t and "88.2%" in t, t
    assert "Lean Over" not in t and "11.8%" not in t and "Stake" not in t, t
    assert row.locator("button.h-add:not(.h-add-info)").count() == 0          # no add: Info only
    assert row.locator("button.h-add-info").count() == 1
    # a click on the add cell opens the research card; the slip stays empty
    row.locator("button.h-add-info").click()
    expect(p.locator("#hub-detail")).to_contain_text("only Over offered", timeout=20000)
    dec = p.locator("#hub-detail").inner_text()
    import os
    if os.environ.get("OS3_DUMP"):
        open(os.environ["OS3_DUMP"], "w", encoding="utf-8").write(dec + "\n=====\n" + p.locator("#hub-detail").inner_html())
    assert "Add Over" not in dec and "Lean Over" not in dec and "leans Over" not in dec and "11.8%" not in dec, dec
    assert not re.search(r"(?<![\w.])\d+(\.\d+)?U\b", dec), dec            # no units anywhere on the card ("Stake —" only)
    assert p.locator("#hub-detail [data-hub=detail-add]").count() == 0
    assert not p.evaluate("""() => Object.keys(localStorage).some(k => { try { const v = JSON.parse(localStorage.getItem(k));
                                   return !!v && Array.isArray(v.legs) && v.legs.length > 0; } catch (e) { return false; } })""")   # no leg saved
    no_h_scroll(p)
    # Auto-build: the server's own pool and the generate route never take this line
    snap = adapter.snapshot(server, "tennis")
    recs = json.loads(snap["body"])["records"]
    one = next(r for r in recs if r["player"]["name"] == "Verified Player" and r["market"]["period"] == "full_game")
    assert one["scout"]["offer_fact"]["kind"] == "model_side_not_offered" and one["scout"]["units"] is None
    assert slip_quality.exclusion(one, datetime.now(timezone.utc)) == "side"
    res = p.evaluate("""async () => { const r = await fetch('/api/upgrade/generate?platform=prizepicks&sports=tennis&picks=2&slips=3', {credentials: 'same-origin'});
                                      return {status: r.status, body: await r.text()}; }""")
    assert res["status"] in (200, 400, 404), res
    assert one["offer"]["offer_id"] not in res["body"], res["body"][:400]
    assert not getattr(p, "errors", [])


def test_v3_side_not_offered_reads_as_a_definite_fact(ctx, env, expansion_v3):
    doc = expansion_v3["soccer"]
    offer = doc["offers"][0]
    offer["sides"] = {"over": {}}
    facts = doc["research"][adapter._key(offer)]
    f = forecast_fixture(offer, facts)
    f.update(side="under", p_under=.7, p_over=.3, p_side=.7, projection=1.3, grade=None, grade_reason=["Model side not offered on this line."])
    doc["forecasts"] = {forecast_key(offer): f}
    p = open_page(ctx, env, "/#scout/board?sport=soccer", DESK)
    expect(p.locator("#hub-rows")).to_contain_text("Under not offered", timeout=30000)
    row = p.locator("#hub-rows tr[data-record]", has_text="Verified Player").first
    t = row.inner_text()
    assert "Stake" not in t and "0U" not in t, t
    assert row.locator("button.h-add:not(.h-add-info)").count() == 0
