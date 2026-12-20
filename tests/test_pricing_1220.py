"""Advanced price research on synthetic board records. No remote prices or wagers."""

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

import workspace_books as wb
import workspace_ev as we
import workspace_markets as wm
from gradecore import devig, market_tools
from workspace_price_slips import split_stakes

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
NOW = 1_800_000_000


def js(statement, payload=None):
    if not NODE:
        pytest.skip("Node not installed")
    script = ("const p=require('./web/v3/pricing.js');"
              "const input=JSON.parse(require('fs').readFileSync(0,'utf8'));"
              "const answer=(()=>{" + statement + "})();process.stdout.write(JSON.stringify(answer))")
    run = subprocess.run([NODE, "-e", script], cwd=ROOT, text=True, encoding="utf-8",
                         input=json.dumps(payload), capture_output=True, check=True, timeout=30)
    return json.loads(run.stdout)


def market(line, prices, *, now=NOW, event="g1", player="a", period="full_game", stat="points", p=None,
           push=0, age=20, variant="main", name="Casey Example"):
    rec = {"event": {"id": event, "label": "Away at Home", "start_utc": wb._iso(now + 3600)},
           "player": {"key": player, "name": name, "team": "Away"},
           "market": {"stat": stat, "stat_label": stat.title(), "period": period, "period_label": period.replace("_", " ").capitalize()},
           "offer": {"platform": "underdog", "line": line}, "scout": {}}
    if p is not None:
        rec["scout"] = {"p_over": p, "p_under": 1 - p - push, "p_push": push,
                        "side": "over", "model_version": "fixture", "forecast_at": wb._iso(now - 90)}
    return {"recs": [rec], "line": line,
            "quotes": [wm._quote(b, a, u, now - age, "fixture", variant=variant) for b, a, u in prices]}


def pricing_doc(monkeypatch, groups, *, sport="nba", now=NOW, released=True):
    monkeypatch.setattr(wm, "groups", lambda *a: dict(enumerate(groups)))
    monkeypatch.setattr(wm, "model_released", lambda *a: released)
    sheet = wm.sheet(None, sport, now)
    return {"as_of": wb._iso(now), "sports": {sport: sheet},
            "method": dict(wm.METHOD, wide_overround=.08, ev_stale_s=1800, arb_max_age_s=300)}


def sample(now=NOW):
    return [market(20.5, [("fanduel", 2.20, 1.77), ("betrivers", 1.95, 1.90),
                          ("hardrockbet", 1.80, 2.08)], p=.56, now=now),
            market(23.5, [("betrivers", 1.72, 2.21)], p=.31, now=now)]


def scan(doc, pane, *, now=NOW, settings=None, filters=None):
    return js("const prefs=Object.assign(p.defaults(),input.settings);"
              "return p.evaluate({doc:input.doc,filters:input.filters},input.pane,prefs,input.now*1000);",
              {"doc": doc, "filters": filters or {}, "pane": pane, "settings": settings or {}, "now": now})


def test_devig_parity_and_push_adjusted_kelly():
    fixtures = [[1.91, 1.91], [2.25, 1.68], [1.16, 5.4], [3.2, 1.45], [2, 2], [2.1, 2.2]]
    got = js("""
      return input.map(([o,u]) => ({
          methods:Object.fromEntries(['multiplicative','additive','power','shin','worst'].map(k=>[k,p.noVig(o,u,k)])),
          width:p.marketWidth(o,u)
      }));
    """, fixtures)
    for answer, odds in zip(got, fixtures):
        for name, fn in devig.METHODS.items():
            ref = fn(odds)
            if ref is None:
                assert answer["methods"][name] is None
            else:
                assert answer["methods"][name] == pytest.approx(ref, abs=1e-10)
        assert answer["methods"]["worst"] == pytest.approx([devig.worst_case(odds, i)[0] for i in (0, 1)])
        comparison = market_tools.market_width(*odds)
        assert answer["width"]["vig"] == pytest.approx(comparison["overround"])
        assert answer["width"]["width"] == comparison["width_cents"]
    test = js("""return {value:p.valueAt(.6,2.25,.1,.25),bad:[p.noVig(null,1.91,'power'),
        p.noVig(2.1,1,'worst'),p.noVig(2.2,1.65,'bad'),p.valueAt(.5,1.91,1,.25)]}""")
    assert test["bad"] == [None] * 4
    assert test["value"]["ev"] == pytest.approx(market_tools.ev_push_adjusted(.54, 2.25, .1))
    assert test["value"]["kelly"] == pytest.approx(.25 * (.6 * 2.25 - 1) / 1.25)


def test_cent_stakes_caps_and_outcomes():
    requests = [[n, a, b] for n in [2, 7, 99, 1251, 10000, 43567, 10_000_000]
                for a, b in [(2.2, 1.95), (2.35, 1.78), (2.11199, 2.03), (2, 2)]]
    for args, result in zip(requests, js("return input.map(q=>p.split(...q));", requests)):
        amount, a, b = args
        reference = split_stakes(amount / 100, a, b)
        if reference is None:
            assert result is None or result["floor"] <= 0
        else:
            assert (result["a"], result["b"]) == tuple(int(v * 100) for v in reference[0])
            assert result["floor"] == int(reference[1] * 100) - amount
    caps = [[10000, 2.25, 1.95, 1400, 5000], [10000, 2.25, 1.95, 1800, 200], [100, 2.7, 1.68, 1, 1]]
    for args, out in zip(caps, js("return input.map(q=>p.split(...q));", caps)):
        assert out["a"] <= args[3] and out["b"] <= args[4]
        assert out["a"] + out["b"] == out["used"] == args[0] - out["spare"]
        assert out["both"] == out["ra"] + out["rb"] - out["used"]
        assert out["lowPush"] == out["rb"] - out["b"]
        assert out["highPush"] == out["ra"] - out["a"]
        assert abs(out["ra"] - out["rb"]) <= math.ceil(max(args[1:3]))
    assert js("""return [p.split(10000,2,2,0),p.split(1,2,2),p.split(10,1,2),p.cents('1.999'),
        p.cents('1e3'),p.cents('-1'),p.cents('£5'),p.cents('100000.01'),p.cents(''),p.cents('.40')];""") == [None]*9 + [40]


def test_stake_increments_floor_both_limits_and_keep_money_unspent():
    cases = [[budget, a, b, low, high, step]
             for budget in (100, 574, 1001, 2851, 10253)
             for a, b in ((2.2, 2.08), (1.83199, 2.31372), (1.04, 29.0), (2, 2))
             for low, high in ((1234, 1234), (2999, 354), (100000, 100000))
             for step in (1, 50, 100, 500)]
    for case, amount in zip(cases, js("return input.map(args=>p.split(...args))", cases)):
        budget, a, b, low, high, step = case
        if min(low, high) < step or budget < 2 * step:
            assert amount is None
            continue
        assert 0 < amount["a"] <= low and 0 < amount["b"] <= high
        assert amount["a"] % step == amount["b"] % step == 0
        assert amount["used"] == amount["a"] + amount["b"] <= budget
        assert amount["spare"] + amount["used"] == budget
        assert amount["remainder"] == budget % step
        assert amount["capReduced"] == (amount["used"] < budget // step * step)
        assert amount["floor"] == min(amount["ra"], amount["rb"]) - amount["used"]
    assert js("return p.split(10000,2.25,1.96,50000,50000,17)") is None


def test_pricing_cuts_and_strict_matching(monkeypatch):
    groups = sample()
    extras = [("kalshi", 2.6, 1.75), ("unibet_au", 2.12, 1.8), ("oddsapi:pointsbet_au", 2.0, 1.9),
              ("prizepicks", 2, 2), ("bovada", 2, 2), ("sleeper", 2, 2), ("draftkings", 2, 2)]
    groups[0]["quotes"].extend(market(20.5, extras)["quotes"])
    groups += [market(21.5, [("betrivers", 1.7, 2.2)], **kw) for kw in
               ({"event": "other"}, {"player": "other"}, {"period": "half"}, {"stat": "rebounds"})]
    groups += [market(22.5, [("fanduel", 1.98, 2)], age=1801),
               market(22.5, [("fanduel", 1.98, 2)], age=-3),
               market(22.5, [("fanduel", 1.98, None)]),
               market(22, [("fanduel", 1.98, 2)]),  # unverified NBA push
               market(21.25, [("fanduel", 1.98, 2)])]
    doc = pricing_doc(monkeypatch, groups)
    payload = doc["sports"]["nba"]["pricing"]
    assert set(payload["books"]) == {"fanduel", "betrivers", "hardrockbet"}
    assert len(payload["markets"]) == 1 and len(payload["markets"][0]["quotes"]) == 4
    assert not wm.for_member(json.dumps(doc), {"nfl": True})["sports"]
    assert wm.for_member(json.dumps(doc), {"nba": True})["sports"]["nba"]["pricing"] == payload
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert "pricing" not in wm.sheet(None, "nba", NOW)


def test_exact_weighted_multiple_books_and_required(monkeypatch):
    doc = pricing_doc(monkeypatch, sample())
    config = {"method": "multiplicative", "books": {
        "betrivers": {"use": True, "weight": 3, "role": "required"},
        "hardrockbet": {"use": True, "weight": 1, "role": "optional"}}}
    got = scan(doc, "ev", settings=config, filters={"side": "over", "book": "fanduel"})["rows"]
    assert len(got) == 1 and got[0]["agrees"] is True
    expected = (3 * devig.multiplicative([1.95, 1.90])[0] + devig.multiplicative([1.80, 2.08])[0]) / 4
    assert got[0]["value"]["fair"] == pytest.approx(expected)
    assert got[0]["value"]["ev"] == pytest.approx(expected * 2.2 - 1)
    assert {q["book"] for q in got[0]["blend"]["sources"]} == {"betrivers", "hardrockbet"}
    assert not scan(doc, "ev", settings=config, filters={"book": "betrivers"})["rows"]
    assert not scan(doc, "ev", settings={**config, "maxWidth": 1})["rows"]
    assert not scan(doc, "ev", settings={**config, "maxVig": 0})["rows"]
    assert not scan(doc, "ev", now=NOW + 590)["rows"]  # Price still visible but expired as a fair source.
    assert not scan(doc, "ev", filters={"q": "different player"})["rows"]
    # A relay cannot provide a third independent family.
    doc["sports"]["nba"]["pricing"]["books"]["hardrockbet"]["family"] = "kambi"
    assert not scan(doc, "ev")["rows"]
    assert scan(doc, "ev", settings={"minSources": 1})["rows"]


def test_shared_feed_proportions_zero_weight_and_exact_relay_origin(monkeypatch):
    rows = sample()
    replacement = wm._quote("oddsapi:fanduel", 2.18, 1.79, NOW - 1, "fixture", variant="main")
    replacement.update(recent_read=True, new_price=True)
    rows[0]["quotes"].append(replacement)
    base = pricing_doc(monkeypatch, rows)
    advanced = scan(base, "ev", filters={"side": "over", "book": "oddsapi:fanduel"})["rows"][0]
    assert advanced["target"]["via"] == "The Odds API"
    assert advanced["target"]["price_read"] == "changed" and "model" not in advanced["target"]
    assert advanced["target"]["line_type"] == "standard" and advanced["agrees"] is False
    quote = lambda name, family, weight, over: {
        "base": name, "family": family, "weight": weight, "line": 1.5, "fair": [over, 1 - over]}
    data = [quote("first", "feed", 3, .6), quote("second", "feed", 1, .5),
            quote("third", "different", 2, .4), quote("fourth", "excluded", 0, .9)]
    got = js("return p.blend({base:'target',family:'own',line:1.5},input,[],2)", data)
    assert got["n"] == 2 and len(got["sources"]) == 3
    assert [s["share"] for s in got["sources"]] == pytest.approx([.45, .15, .4])
    assert [s["shared"] for s in got["sources"]] == [True, True, False]
    assert got["over"] == pytest.approx(.45 * .6 + .15 * .5 + .4 * .4)
    assert got["over"] + got["under"] == pytest.approx(1)
    assert js("return p.blend({base:'target',family:'own',line:1.5},input,['fourth'],2)", data) == {"missing": ["fourth"]}


def test_arbitrage_uses_original_price_before_rounding_cent_stakes(monkeypatch):
    rows = [market(20.5, [("fanduel", 2.20991, 1.77), ("hardrockbet", 1.80, 2.08979)])]
    rows[0]["quotes"][0]["source"] = "sports service · FanDuel"
    doc = pricing_doc(monkeypatch, rows)
    row = scan(doc, "arb")["rows"][0]
    assert row["a"]["odds"] == 2.20991 and row["a"]["via"] == "Sports feed"
    assert row["b"]["odds"] == 2.08979
    amount = js("return p.split(100000, input.a.odds, input.b.odds)", row)
    official = split_stakes(1000, 2.20991, 2.08979)
    assert amount["floor"] == int(official[1] * 100) - 100000
    assert amount["ra"] == amount["a"] * 2209 // 1000
    assert amount["rb"] == amount["b"] * 2089 // 1000
    doc["sports"]["nba"]["arbitrage"][0]["legs"][0]["quote_odds"] = 2.17
    assert not scan(doc, "arb")["rows"]
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    classic = pricing_doc(monkeypatch, rows)["sports"]["nba"]["arbitrage"][0]
    assert all("quote_odds" not in leg for leg in classic["legs"])


def test_newer_relay_replaces_both_sides_and_stale_models_are_not_borrowed(monkeypatch):
    rows = sample()
    replacement = wm._quote("oddsapi:fanduel", 1.98, None, NOW - 1, "fixture")
    rows[0]["quotes"].append(replacement)
    prices = pricing_doc(monkeypatch, rows)["sports"]["nba"]["pricing"]
    assert [x for x in prices["markets"][0]["quotes"] if "fanduel" in x["book"]] == []
    replacement.update(under=2.02, new_price=True)
    prices = pricing_doc(monkeypatch, rows)["sports"]["nba"]["pricing"]
    fd = [x for x in prices["markets"][0]["quotes"] if "fanduel" in x["book"]]
    assert len(fd) == 1 and fd[0]["book"] == "oddsapi:fanduel" and "model" not in fd[0]
    replacement.pop("new_price")
    rows[0]["recs"].append({"offer": {"line": 20.5, "platform": "fanduel"}, "scout": {"chance_withheld": True}})
    prices = pricing_doc(monkeypatch, rows)["sports"]["nba"]["pricing"]
    assert not any("model" in q for q in prices["markets"][0]["quotes"] if "fanduel" in q["book"])
    assert any("model" in q for q in prices["markets"][0]["quotes"] if q["book"] == "betrivers")


def test_integer_refund_and_locked_markets(monkeypatch):
    low = market(5, [("fanduel", 2.2, 1.77), ("betrivers", 1.95, 1.90), ("hardrockbet", 1.8, 2.08)],
                 stat="rec", p=.55, push=.10)
    high = market(8, [("betrivers", 1.72, 2.21)], stat="rec", p=.2, push=.08)
    doc = pricing_doc(monkeypatch, [low, high], sport="nfl")
    pairs = scan(doc, "middles")["rows"]
    assert len(pairs) == 2 and all(r["window"] == {"first": 6, "last": 7} for r in pairs)
    assert all(r["chance"] == pytest.approx(.27) for r in pairs)
    ev = scan(doc, "ev", filters={"book": "fanduel", "side": "over"})["rows"][0]
    assert ev["push"] == .10 and ev["value"]["ev"] == pytest.approx((ev["value"]["fair"] * 2.2 - 1) * .9)
    assert not scan(pricing_doc(monkeypatch, [low, high], sport="nfl", released=False), "ev")["rows"]
    assert not js("return p.evaluate({doc:input},'middles',p.defaults(),NaN).rows", doc)
    for group in (low, high):
        group["recs"][0]["event"]["start_utc"] = wb._iso(NOW)
    assert not pricing_doc(monkeypatch, [low, high], sport="nfl")["sports"]["nfl"]["pricing"]["markets"]


def test_pricing_payload_cap_preserves_independent_sources(monkeypatch):
    rows = [market(i + .5, [("fanduel", 1.89, 1.96)], variant="alternate") for i in range(40)]
    rows.extend([market(44.5, [("betrivers", 1.98, 1.85)], variant="alternate"),
                 market(47.5, [("hardrockbet", 1.98, 1.85)], variant="alternate")])
    prices = pricing_doc(monkeypatch, rows)["sports"]["nba"]["pricing"]
    assert prices["trimmed"] and set(prices["books"]) == {"fanduel", "hardrockbet", "betrivers"}
    assert len(prices["markets"][0]["quotes"]) == wm.PRICING_PER_MARKET


def test_strict_middle_window_and_probability(monkeypatch):
    groups = sample()
    doc = pricing_doc(monkeypatch, groups)
    rows = scan(doc, "middles")["rows"]
    assert len(rows) == 2
    assert {r["a"]["book"] for r in rows} == {"fanduel", "hardrockbet"}
    assert all(r["window"] == {"first": 21, "last": 23} and r["chance"] == pytest.approx(.25) for r in rows)
    assert all((r["a"]["side"], r["b"]["side"]) == ("over", "under") for r in rows)
    assert not scan(doc, "middles", now=NOW + 281)["rows"]
    assert not scan(doc, "middles", filters={"league": "nfl"})["rows"]
    assert not scan(doc, "middles", now=NOW - 24)["rows"]
    for mutation in [{"chance_withheld": True}, {"hold": {"reason": "stale"}}, {"projection": 22.5},
                     {"model_version": "other"}, {"forecast_at": wb._iso(NOW - 99)},
                     {"p_push": None}, {"p_over": .92, "p_under": .08}]:
        changed = sample()
        changed[1]["recs"][0]["scout"].update(mutation)
        assert scan(pricing_doc(monkeypatch, changed), "middles")["rows"][0]["chance"] is None
    assert scan(pricing_doc(monkeypatch, groups, released=False), "middles")["rows"][0]["chance"] is None
    groups[1]["quotes"][0]["line_type"] = "alternate"
    doc = pricing_doc(monkeypatch, groups)
    assert not scan(doc, "middles")["rows"] and scan(doc, "middles", filters={"alt": True})["rows"]
    assert js("return [p.windowOf(1,2),p.windowOf(1,1.5),p.windowOf(1,2.5),p.windowOf(10.5,11.5)];") == [
        None, None, {"first": 2, "last": 2}, {"first": 11, "last": 11}]


def test_arb_only_eligible_pairs_and_no_research_drafts(monkeypatch):
    doc = pricing_doc(monkeypatch, sample())
    rows = scan(doc, "arb")["rows"]
    assert rows and rows[0]["a"]["book"] == "fanduel"
    assert not scan(doc, "arb", now=NOW + 282)["rows"]
    assert not scan(doc, "arb", settings={"books": {"fanduel": {"use": False}}})["rows"]
    original = doc["sports"]["nba"]["arbitrage"][0]
    original["legs"][0]["flags"] = ["Stale leg"]
    assert not scan(doc, "arb")["rows"]
    assert "leg_id" not in json.dumps(doc["sports"]["nba"]["pricing"])


def test_disabled_source_cannot_fulfil_required_or_reduce_its_family(monkeypatch):
    prices = [dict(platform=b, kind="devig", line=20.5, seen_at=wb._iso(NOW - 30), over=1.9, under=1.95)
              for b in ("fanduel", "betrivers")]
    leg = dict(sport="nba", key="fixture", side="over", line=20.5, book_rows=prices)
    monkeypatch.setattr(we, "_legs", lambda _: ("fixture", [leg]))
    monkeypatch.setattr(we, "_FAIR", {})
    def result(required, weights):
        config = ("underdog", "standard", 2, "custom", "worst", 1, required, weights, 0, .08)
        return we._priced(None, config, NOW)[1]["fixture", "over"]
    assert result(("fanduel",), (("fanduel", 0),))[1] == "required"
    assert result((), (("fanduel", 0), ("betrivers", 0)))[1] == "weight"
    assert len(result((), ())[0]["sources"]) == 2
