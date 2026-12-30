"""swl-1204 pinned hub surfaces (root modules, so they live in tests/, not sports/tests - sports import isolation):
hub Auto-build never takes a withheld record; background alerts never print a chance."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_hub_autobuild_pool_never_takes_a_withheld_record():
    """Hub Auto-build (workspace_api._slip_pool -> slip_quality.pool): a record the hub withheld (workspace_sports.withhold_record:
    hold set, chances cleared) is never a leg, so no generated slip / all-hit chance / EV slip carries its chance."""
    import slip_quality as sq
    import workspace_sports as ws
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc)
    start = (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def rec(oid, withheld):
        r = {"sport": "nfl", "state": {"kind": "ok"},
             "offer": {"platform": "prizepicks", "offer_id": oid, "line": 202.5, "revision": "r1",
                       "over": {"offered": True}, "under": {"offered": True}},
             "event": {"id": "e" + oid, "start_utc": start, "label": "A @ B"},
             "player": {"name": "P" + oid, "key": "p" + oid, "team": "T" + oid},
             "market": {"stat": "pass_yds", "stat_label": "Pass Yards", "period": "full_game"},
             "scout": {"side": "under", "p_over": 0.13, "p_under": 0.87, "p_push": 0.0, "grade": "A", "projection": 180.0,
                       "model_version": "m"}}
        if withheld:
            r["scout"]["hold"] = {"label": "Held", "reason": "Priced far from even", "short": "Priced far from even"}
            ws.withhold_record(r)
        return r
    legs, why = sq.pool([rec("1", True), rec("2", False)], now=now, research_ok=True)
    assert [l["row_id"] for l in legs] == ["2"] and sum(why.values()) == 1


def test_alert_message_names_no_chance():
    """Background alerts (workspace_alerts.message) and the hub's Live highlight notices name player, line, stat and app only -
    no chance is ever printed, held or not (pinned; no code change was needed)."""
    import workspace_alerts as wa
    r = {"sport": "nfl", "player": {"name": "Backup Qb"}, "offer": {"line": 202.5, "platform": "prizepicks", "offer_id": "1"},
         "market": {"stat_label": "Pass Yards"}, "scout": {"p_side": 0.873, "p_under": 0.873}}
    title, content, _ = wa.message("m1", "My filter", r, 0, base="https://example.invalid")
    assert "%" not in title + content and "87" not in content and "202.5" in content
    hub = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    notice = hub[hub.index("fresh.push({id,rev,"):hub.index("H.seen.set(alert.id,now)")]
    assert "pct(" not in notice and "p_side" not in notice and "chance" not in notice
