"""An ungraded CFB market may show current form after a price move, never a stale decision."""
import copy
import hashlib
from datetime import datetime, timezone

import pytest

import workspace_newsports as ns


def _row():
    offer = dict(sport="cfb", platform="underdog", player="Player", team="ABC", opponent="DEF",
                 offer_id="12", player_id="cfb:underdog:p", event_id="cfb:underdog:e",
                 line=84.5, variant="standard", revision="new", stat="rec_yds", scope="full_game",
                 sides={"over": {"multiplier": 1.05}, "under": {"multiplier": .95}},
                 start="2026-12-15T03:00:00Z", observed_at="2026-12-14T01:59:00Z")
    games = [["cfb:espn:"+str(i), f"2026-12-{i:02d}T18:00:00Z", "XYZ", 93] for i in (10, 7, 1)]
    link = dict(event_id="cfb:espn:57", player_id="cfb:espn:2")
    log = dict(**link, scope="full_game", stat="rec_yds", games=games,
               point=dict(model="history-p1", n=3, projection=93., through="2026-12-10"))
    return dict(row_id="n-" + hashlib.sha256(b"cfb|underdog|12").hexdigest()[:24],
                no_forecast="stat_not_graded", offer=offer, research_log=log, link=link,
                quote=dict(evaluated_at="2026-12-14T02:00:00Z", expires_at="2026-12-14T02:04:00Z",
                           observed_at=offer["observed_at"], missing_reason="quote_differs", fresh=True))


def _seal(row):
    from history_point.cfb_form import bind
    proof = dict(resolved=True, event_id="cfb:espn:57", player_id="cfb:espn:2")
    bind(row, row["research_log"], "2026-12-14T02:00:00Z", proof)
    return row


def test_repriced_form_is_current_history_without_a_pick(monkeypatch):
    row = _seal(_row())
    before = copy.deepcopy(row)
    now = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc).timestamp()
    assert ns._row_problem(row, "cfb", now) is None
    rec = ns._record(row, "cfb")
    assert rec["point_estimate"] == row["research_log"]["point"]
    assert not rec["slip_ok"] and rec["research_only"]
    assert all(rec["scout"][k] is None for k in ("grade","side","projection","p_side","p_over","p_under","units"))
    assert rec["offer"]["revision"] == "new" and rec["offer"]["line"] == 84.5
    assert row == before
    monkeypatch.setenv("SCOUT_CFB_PRICE_FORM", "0")
    assert "point_estimate" not in ns._record(row, "cfb")


def test_unbound_repriced_form_still_withheld():
    assert "point_estimate" not in ns._record(_row(),"cfb")


@pytest.mark.parametrize("key,value", [
    ("revision","different"), ("event_id","cfb:underdog:else"), ("offer_id","25"),
    ("line",84.), ("sides", {"under": {}}), ("start","2026-12-16T03:00:00Z"),
    ("player_id","cfb:underdog:other"), ("team","OTHER"), ("platform","prizepicks"),
    ("stat","rush_yds"), ("scope","first_half"), ("variant","alternate"),
])
def test_history_proof_binds_exact_offer(key, value):
    row = _seal(_row())
    row["offer"][key] = value
    assert "point_estimate" not in ns._record(row, "cfb")


@pytest.mark.parametrize("target,field,value", [
    ("quote", "observed_at", "2026-12-14T03:00:00Z"), ("quote","fresh",False),
    ("quote","expires_at","2026-12-14T02:00:00Z"), ("quote","missing_reason","identity_not_bound"),
    ("quote","missing_reason","forecast_stale"), ("link","player_id","cfb:espn:42"),
    ("research_log","late_roster_at","2026-12-14T02:00:00Z"),
    ("research_log","schedule_difference","2026-12-14T04:00:00Z"),
    ("research_log","player_id","cfb:espn:66"),
])
def test_all_existing_holds_still_bind(target,field,value):
    row = _seal(_row())
    row[target][field] = value
    assert "point_estimate" not in ns._record(row,"cfb")


@pytest.mark.parametrize("fault", ["outcome", "forecast", "foreign", "event", "order", "date", "duplicate", "scope",
                                   "short", "mixed", "moved", "provider", "renew", "one_side", "future", "source"])
def test_worker_refuses_incomplete_or_misbound_data(fault):
    row = _row()
    log = row["research_log"]
    games = log["games"]
    if fault == "outcome": games[0][3] = 431
    elif fault == "forecast": log["point"]["projection"] = 85
    elif fault == "foreign": games[0][0] = "soccer:espn:10"
    elif fault == "event": games[1][0] = row["link"]["event_id"]
    elif fault == "order": games.reverse()
    elif fault == "date": games[0][1] = "2026-12-14T02:00:00Z"
    elif fault == "duplicate": games[-1][0] = games[0][0]
    elif fault == "scope": row["offer"]["scope"] = log["scope"] = "q1"
    elif fault == "short": games.pop()
    elif fault == "mixed": row["no_forecast"] = "no_forecast"
    elif fault == "moved": row["quote"]["evaluated_at"] = "2026-12-14T02:02:00Z"
    elif fault == "provider": row["link"].pop("event_id")
    elif fault == "renew": row["quote"]["expires_at"] = "2026-12-14T08:00:00Z"
    elif fault == "one_side": row["offer"]["sides"] = {}
    elif fault == "future": row["offer"]["observed_at"] = row["quote"]["observed_at"] = "2026-12-14T02:01:00Z"
    elif fault == "source": row["source_lock"] = "2026-12-14T01:35:00Z"
    _seal(row)
    assert "form_proof" not in log
    assert "point_estimate" not in ns._record(row, "cfb")


def test_earlier_sibling_link_can_supply_event_only_but_independent_resolution_is_required():
    from history_point.cfb_form import bind
    row = _row()
    row["link"].pop("player_id")
    log = row["research_log"]
    for resolution in ({"resolved": False}, {"resolved": True, "event_id": log["event_id"], "player_id": "cfb:espn:7"}):
        bind(row, log, row["quote"]["evaluated_at"], resolution)
        assert "form_proof" not in log
    _seal(row)
    assert "point_estimate" in ns._record(row, "cfb")
    log["player_id"] = "cfb:espn:9"
    assert "point_estimate" not in ns._record(row, "cfb")


def test_renewal_is_not_history_refresh():
    row = _seal(_row())
    q = row["quote"]
    row["offer"]["observed_at"] = q["observed_at"] = "2026-12-14T02:10:00Z"
    q.update(evaluated_at="2026-12-14T02:11:00Z", expires_at="2026-12-14T02:15:00Z")
    assert "point_estimate" in ns._record(row, "cfb")
    row["offer"]["observed_at"] = q["observed_at"] = "2026-12-14T04:59:00Z"
    q.update(evaluated_at="2026-12-14T05:00:00Z", expires_at="2026-12-14T05:04:00Z")
    assert "point_estimate" not in ns._record(row, "cfb")


@pytest.mark.parametrize("field", ["point","games","form_proof"])
def test_no_post_capture_changes(field):
    row = _seal(_row())
    proof = row["research_log"]
    if field == "point":
        proof[field]["projection"] = 25.1
    elif field == "games":
        proof[field][1][3] = 123
    else:
        proof[field][0] = "2026-12-14T01:58:30Z"
    assert "point_estimate" not in ns._record(row, "cfb")
