"""Audit 2026-11-28, Auto-build correctness. Each test reproduces one defect found on origin/main ef3b2cd2 and pins the fix.
No network and no production data: records are built in memory, the sports service is a stub."""
import itertools
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

import slip_quality as sq
import workspace_expansion as wexp

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------ Underdog 'balanced' line type

def _ud_offer(variant="balanced", platform="underdog"):
    start = (NOW + timedelta(hours=3)).isoformat()
    return {"sport": "tennis", "platform": platform, "offer_id": "ud-1", "revision": "r1", "player_id": "p1", "event_id": "e1",
            "player": "A Player", "team": "", "opponent": "B Player", "role": "", "match": "A vs B", "stat": "aces", "label": "Aces",
            "scope": "full_game", "variant": variant, "line": 4.5, "start": start, "observed_at": NOW.isoformat(),
            "sides": {"over": {"multiplier": 1.0}, "under": {"multiplier": 1.0}}}


def _research():
    return {"identity": {"event_id": "tennis:e1", "player_id": "tennis:p1", "competition": "atp"}, "scope": "full_game",
            "games": [{"value": 3, "date": "2026-11-01", "source": "espn"}] * 6, "stats": [], "context": {}}


def _forecast():
    return {"id": "fc1", "side": "over", "p_side": 0.7, "p_over": 0.7, "p_under": 0.3, "p_push": 0.0, "projection": 6.0,
            "range80": [2, 9], "grade": "A", "model_version": "t-1", "made_at": NOW.isoformat(), "sample": 6, "units": 0.0}


def test_underdog_balanced_expansion_line_is_a_standard_line(monkeypatch):
    monkeypatch.delenv("EXPANSION_UD_BALANCED_STANDARD", raising=False)
    rec = wexp._record(_ud_offer(), _research(), _forecast())
    assert rec["market"]["line_type"] == "standard"
    leg = sq.make_leg(dict(rec, slip_ok=True), None)
    assert sq.line_ok(leg, "standard")                  # "No goblins or demons" and the EV slips keep Underdog soccer / tennis legs
    # a PrizePicks standard line and other variants are unchanged
    assert wexp._record(_ud_offer("standard", "prizepicks"), _research(), _forecast())["market"]["line_type"] == "standard"
    assert wexp._record(_ud_offer("goblin", "prizepicks"), _research(), _forecast())["market"]["line_type"] == "goblin"


def test_underdog_balanced_rollback_restores_raw_variant(monkeypatch):
    monkeypatch.setenv("EXPANSION_UD_BALANCED_STANDARD", "0")
    assert wexp._record(_ud_offer(), _research(), _forecast())["market"]["line_type"] == "balanced"
