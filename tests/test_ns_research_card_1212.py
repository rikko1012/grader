from datetime import datetime, timezone
import hashlib
import workspace_newsports as web


def test_exact_research_card_with_no_estimate(monkeypatch):
    # Web boundary: saved public fields only; the sports worker is tested in its own suite.
    now = datetime(2026, 8, 31, 12, tzinfo=timezone.utc)
    stamp = now.isoformat()
    rid = "n-" + hashlib.sha256(b"wnba|prizepicks|o1").hexdigest()[:24]
    row = {"row_id": rid, "no_forecast": "no_forecast",
           "offer": dict(sport="wnba", platform="prizepicks", event_id="wnba:prizepicks:g1",
                         player_id="wnba:prizepicks:p1", offer_id="o1", variant="standard",
                         revision="rev1", observed_at=stamp, start="2026-09-01T23:00:00Z",
                         stat="points", scope="full_game", line=16, sides={"over": {}, "under": {}}),
           "quote": {"expires_at": "2026-08-31T12:04:00Z", "observed_at": stamp, "evaluated_at": stamp},
           "research_log": {"player_id": "wnba:espn:p1", "event_id": "wnba:espn:E1",
                            "scope": "full_game", "stat": "points",
                            "games": [[f"wnba:espn:h{i}", f"2026-08-{30-i}T12:00:00Z", "BBB", 16]
                                      for i in range(10)]}}
    r = web._record(row, "wnba")
    assert r["history"]["l10"] == {"n": 10, "over": 0, "under": 0, "push": 10}
    assert r["scout"]["grade"] is None and r["scout"]["p_side"] is None and not r["slip_ok"]
    rid = row["row_id"]
    monkeypatch.setitem(web._SNAP, "wnba", {"index": {("prizepicks", rid): {"row": row, "rec": r}}})
    monkeypatch.setattr(web.time, "time", lambda: now.timestamp())
    code, card = web.line_doc(None, "wnba", "prizepicks", rid)
    assert code == 200 and card["forecast"] is None
    assert card["history"]["avg"] == 16 and len(card["history"]["series"]) == 10
    assert card["history"]["series"][0]["opponent"] == "BBB"
    for bad in ({"scope": "map1"}, {"stat": "assists"}, {"player_id": "nhl:123"}):
        changed = dict(row, research_log=dict(row["research_log"], **bad))
        assert web._record(changed, "wnba")["history"]["l10"] is None
