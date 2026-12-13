"""A verified short-set event must not use standard historical or model counts."""

import json

from tests.test_price_projection_web import refresh, adapter, forecast_key


def test_atp_confirmed_short_sets_show_history_without_standard_market_advice(monkeypatch):
    o, f, doc, p = refresh(monkeypatch, "tennis")
    try:
        facts = doc["research"][adapter._key(o)]
        facts["identity"].update(competition="atp", event_id="atp:espn:atp:865-2026:187768")
        facts["event"] = dict(event_id=facts["identity"]["event_id"], start=o["start"], status="scheduled")
        for case in ("price", "forecast", "no_prediction"):
            doc["model_points"] = {forecast_key(o): p} if case == "price" else {}
            doc["forecasts"] = {forecast_key(o): f} if case == "forecast" else {}
            (r,) = json.loads(adapter._build(None, "tennis")[1])["records"]
            sc = r["scout"]
            assert sc["hold"]["short"] == "Short sets" and "four" in sc["hold"]["reason"]
            assert not any(
                sc.get(k) for k in ("p_side", "p_over", "p_under", "grade", "side", "units", "projection")
            )
            assert not r.get("point_estimate") and not r.get("price_pending") and not r.get("slip_ok")
            assert r["history"] and r["offer"]["line"] == o["line"]
            code, card = adapter.line_doc(None, "tennis", "underdog", r["offer"]["offer_id"])
            assert code == 200 and card["record"]["scout"] == sc and not card["forecast"]
    finally:
        adapter.reset()


def test_no_cross_event_or_name_matching():
    ok = "atp:espn:atp:865-2026:187768"
    assert adapter.short_sets("tennis", dict(competition="atp", event_id=ok))
    for sport, comp, event in [
        ("soccer", "atp", ok),
        ("tennis", "atp_challenger", ok),
        ("tennis", "atp", ok.replace("2026", "2027")),
        ("tennis", "atp", "Next Gen ATP Finals"),
        ("tennis", "atp", ok + "-doubles"),
        ("tennis", "atp", ok.replace("865-", "8650-")),
    ]:
        assert not adapter.short_sets(sport, dict(competition=comp, event_id=event))
