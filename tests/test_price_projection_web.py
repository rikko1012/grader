from datetime import datetime, timedelta, timezone
import json

import pytest

from tests.test_expansion_main_board import adapter, source, forecast_key, forecast_fixture


def refresh(monkeypatch, sport):
    doc = source(sport)
    o = doc["offers"][0]
    facts = doc["research"][adapter._key(o)]
    o.update(
        platform="underdog", variant="balanced", sides={"over": {"multiplier": 1.02}}, revision="reprice"
    )
    at = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    f = forecast_fixture(o, facts)
    p = {
        k: f[k]
        for k in (
            "offer_revision",
            "identity",
            "projection",
            "model_version",
            "start",
            "line",
            "stat",
            "scope",
        )
    }
    p.update(published_at=at, made_at=(datetime.now(timezone.utc) - timedelta(hours=2)).isoformat())
    facts["point"] = {"model": "history-p1", "projection": 2.1, "n": 9}
    doc.update(
        offers=[o],
        research={adapter._key(o): facts},
        forecasts={},
        forecasts_at=at,
        model_points={forecast_key(o): p},
        sources={"underdog": {"ok": True}},
    )
    monkeypatch.setattr(adapter.remote, "call", lambda *a, **kw: (doc, None))
    monkeypatch.delenv("SCOUT_PRICE_REFRESH_PROJECTION", raising=False)
    adapter.reset()
    return o, f, doc, p


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_member_point_keeps_new_offer_but_no_pick_or_eligibility(monkeypatch, sport):
    o, f, doc, p = refresh(monkeypatch, sport)
    try:
        (r,) = json.loads(adapter._build(None, sport)[1])["records"]
        s = r["scout"]
        assert s["projection"] == 3.7 and s["hold"]["short"] == "Model estimate"
        assert s["units"] == 0 and r["slip_ok"] is False
        assert all(
            s.get(k) is None for k in ["side", "grade", "p_side", "p_over", "p_under", "p_push", "range80"]
        )
        assert not r.get("point_estimate")
        assert r["offer"]["over"]["payout"] == 1.02
        assert not r["offer"]["under"]["offered"]
        code, card = adapter.line_doc(None, sport, "underdog", r["offer"]["offer_id"])
        assert code == 200 and card["record"]["scout"] == s
        assert not card.get("forecast")
        assert adapter._SNAP[sport]["index"]["underdog", r["offer"]["offer_id"]]["forecast"] is None
        # Simulate a genuine worker pass. Clock resolution can otherwise put
        # the mock publication a fraction of a microsecond in the future.
        doc["forecasts_at"] = (datetime.now(timezone.utc) - timedelta(milliseconds=500)).isoformat()
        doc["forecasts"][forecast_key(o)] = f
        (restored,) = json.loads(adapter._build(None, sport)[1])["records"]
        assert not restored.get("price_pending") and restored["scout"]["side"] == "over"
        assert restored["scout"]["grade"] == "A" and restored["scout"]["p_side"] == 0.7
    finally:
        adapter.reset()


@pytest.mark.parametrize(
    "bad",
    ["identity", "revision", "start", "line", "version", "float", "future", "fresh", "doc", "off", "index"],
)
def test_mismatch_preserves_history_and_never_loses_a_line(monkeypatch, bad):
    o, f, doc, p = refresh(monkeypatch, "soccer")
    if bad == "identity":
        p["identity"] = {}
    elif bad == "revision":
        p["offer_revision"] = "old"
    elif bad == "start":
        p["start"] = "bad"
    elif bad == "line":
        p["line"] = 1.5
    elif bad == "version":
        p["model_version"] = ""
    elif bad == "float":
        p["projection"] = float("nan")
    elif bad == "future":
        p["made_at"] = o["start"]
    elif bad == "fresh":
        doc["forecasts_at"] = p["published_at"] = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat()
    elif bad == "doc":
        doc["forecasts_at"] = "replacement"
    elif bad == "off":
        monkeypatch.setenv("SCOUT_PRICE_REFRESH_PROJECTION", "0")
    elif bad == "index":
        doc["model_points"] = ["broken"]
    try:
        (r,) = json.loads(adapter._build(None, "soccer")[1])["records"]
        assert not r.get("price_pending") and r["scout"]["projection"] is None
        assert r["point_estimate"]["projection"] == 2.1
    finally:
        adapter.reset()


def test_first_half_point_uses_model_inputs_but_does_not_claim_regulation_goals(monkeypatch):
    o, f, doc, p = refresh(monkeypatch, "soccer")
    research = doc["research"][adapter._key(o)]
    research["model_games"], research["games"] = research["games"], []
    o.update(stat="goals", scope="first_half", label="Goals")
    doc["research"] = {adapter._key(o): research}
    p.update(stat="goals", scope="first_half", component_model="first_half_goals", sample=20)
    try:
        for _ in range(2):
            (r,) = json.loads(adapter._build(None, "soccer")[1])["records"]
            assert r["scout"]["projection"] == 3.7 and r["scout"]["grade"] is None
            assert r["history"]["l10"] is None and not r["slip_ok"]
        research["model_games"] = []
        (r,) = json.loads(adapter._build(None, "soccer")[1])["records"]
        assert r["scout"]["projection"] is None
    finally:
        adapter.reset()
