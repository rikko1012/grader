"""NBA member adapter tests. The sports worker checks the matching wire fields independently."""
from tests.test_n4_split_push_hub_1203 import X_N4, _ws_doc


def test_nba_minutes_match_the_selected_forecast_and_keep_the_0u_hold(monkeypatch):
    import workspace_sports as ws

    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    doc, market, q = _ws_doc(dict(X_N4))
    fc = doc["fc"]["f1"]
    base, _ = ws.record_of("nba", doc, market, q, {})
    point = dict(minutes=32.3, games=17, out=1, role="recent", at=fc["at"],
                 model="nmr-1:92b96882d1b7c7a5", mean=23.2, control=fc["mu"])
    fc.update(rotation=point, mu=point["mean"])
    rec, x = ws.record_of("nba", doc, market, q, {})
    s = rec["scout"]
    assert s["projection"] == x["mu"] == point["mean"]
    assert s["projection_model"] == point["model"]
    assert s["rotation"] == dict(minutes=32.3, games=17, out=1, role="recent")
    assert s["read_rev"] != base["scout"]["read_rev"]
    assert s["grade"] == "Lean" and not s["units"] and not x.get("ab_profile")
    point["at"] = "2026-12-03T00:20:00Z"
    renewed, _ = ws.record_of("nba", doc, market, q, {})
    assert renewed["scout"]["read_rev"] == s["read_rev"]
    point["role"] = "starter"
    started, _ = ws.record_of("nba", doc, market, q, {})
    assert started["scout"]["read_rev"] != s["read_rev"]
    point["mean"] = 24.8
    mismatch, _ = ws.record_of("nba", doc, market, q, {})
    assert "rotation" not in mismatch["scout"]
