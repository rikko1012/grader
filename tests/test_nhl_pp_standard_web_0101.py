"""Website-side verification for G3 PrizePicks standard pending history rows.

Pure website test (imports no sports modules): verifies that a PrizePicks
standard refresh_pending row carrying a verified official link and target-bound
research_log renders with canonical IDs, recounted L10 at the new line, and
no forecast, grade, or stake carried over.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib

import grade_every as ge
import workspace_newsports as web


def _row(*, line=0.5, missing_reason="refresh_pending", with_link=True, with_log=True):
    now = datetime(2027, 1, 1, 8, 0, 0, tzinfo=timezone.utc)
    as_of = now.isoformat()
    seen = (now - timedelta(seconds=2)).isoformat()
    start = (now + timedelta(hours=12)).isoformat()
    expires = (now + timedelta(seconds=298)).isoformat()
    row = {
        "row_id": "n-" + hashlib.sha256(b"nhl|prizepicks|900001").hexdigest()[:24],
        "no_forecast": "no_forecast",
        "offer": {
            "sport": "nhl",
            "platform": "prizepicks",
            "offer_id": "900001",
            "event_id": "nhl:prizepicks:208234",
            "player_id": "nhl:prizepicks:268079",
            "player": "Skater Alpha",
            "role": "F",
            "team": "AAA",
            "team_name": "Club AAA",
            "teams": ["AAA", "BBB"],
            "opponent": "BBB",
            "opponent_name": "Club BBB",
            "match": "AAA @ BBB",
            "stat": "points",
            "label": "Points",
            "scope": "full_game",
            "line": line,
            "variant": "standard",
            "start": start,
            "sides": {"over": {"multiplier": None}, "under": {"multiplier": None}},
            "revision": "a" * 64,
            "observed_at": seen,
        },
        "quote": {
            "missing_reason": missing_reason,
            "observed_at": seen,
            "age_s": 2.0,
            "fresh": True,
            "evaluated_at": as_of,
            "expires_at": expires,
        },
    }
    if with_link:
        row["link"] = {"event_id": "nhl:nhl:2026020653", "player_id": "nhl:nhl:8477989"}
    if with_log:
        row["research_log"] = {
            "player_id": "nhl:nhl:8477989",
            "event_id": "nhl:nhl:2026020653",
            "stat": "points",
            "scope": "full_game",
            "history_at": as_of,
            "games": [
                [f"nhl:nhl:{2026020100 + i}", (now - timedelta(days=i + 1)).isoformat(), 8, v]
                for i, v in enumerate([1, 0, 2, 0, 1, 0, 1, 0, 1, 0])
            ],
        }
    return row, now.timestamp()


def test_pp_standard_pending_row_renders_canonical_and_recounts_at_line(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "1")
    row_half, ts = _row(line=0.5)
    assert not web._bare_problem(row_half, "nhl", ts)
    rec_half = web._bare_record(row_half, "nhl")
    assert rec_half["event"]["id"] == "nhl:nhl:2026020653"
    assert rec_half["event"]["id_kind"] == "canonical"
    assert rec_half["player"]["id"] == "nhl:nhl:8477989"
    assert rec_half["history"]["l10"] == {"n": 10, "over": 5, "under": 5, "push": 0}
    assert rec_half["research_only"] is True and rec_half["slip_ok"] is False
    assert all(rec_half["scout"][k] is None for k in ("grade", "units", "projection", "side", "p_side"))

    # Recounts cleanly at a different line (1.5 -> only 1 game > 1.5, 9 < 1.5)
    row_high, _ = _row(line=1.5)
    rec_high = web._bare_record(row_high, "nhl")
    assert rec_high["history"]["l10"] == {"n": 10, "over": 1, "under": 9, "push": 0}

    # grade_every view does not promote or assign stake to pending research row
    viewed = ge.view(rec_half, now=ts)
    assert viewed["research_only"] is True and viewed["slip_ok"] is False
    assert (viewed["scout"].get("units") or 0) == 0


def test_pp_standard_pending_row_rejects_mismatched_link_or_stat():
    row_bad_link, _ = _row(line=0.5)
    row_bad_link["link"]["player_id"] = "nhl:nhl:9999999"
    assert web._past_games(row_bad_link, "nhl") == []

    row_bad_stat, _ = _row(line=0.5)
    row_bad_stat["research_log"]["stat"] = "goals"
    assert web._past_games(row_bad_stat, "nhl") == []

    row_bad_scope, _ = _row(line=0.5)
    row_bad_scope["research_log"]["scope"] = "first_period"
    assert web._past_games(row_bad_scope, "nhl") == []
