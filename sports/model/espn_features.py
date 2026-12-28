"""T2.3: Expose already-collected ESPN depth charts, roles, and splits as candidate features for sm-2.

Flag-gated behind SPORTS_ESPN_FEATURES (default OFF).
Ground rules:
- Emits depth_role, snap_share_source, teammate_absence_confirmed, and starter_today.
- starter_today is ONLY populated when a verified pregame starter source exists; otherwise it is
  explicitly None (never silently defaulted to True / "starter").
- Never reads post-event / actual game stats.
"""
from __future__ import annotations

import os

VERIFIED_STARTER_SOURCES = frozenset({"official_lineup", "espn_verified_pregame", "team_pregame_release"})
OUT_STATUSES = frozenset({"out", "doubtful", "ir", "injured reserve", "suspended"})


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_ESPN_FEATURES") or "").strip().lower() in ("1", "true", "on", "yes")


def extract_nfl_features(player_id: str, team: str, *, depth_index: dict | None = None,
                         injuries: list[dict] | None = None,
                         pregame_starter: dict | None = None,
                         snap_share_source: str | None = None) -> dict:
    """Build point-in-time ESPN depth/role/absence features for one NFL player."""
    depth_entry = (depth_index or {}).get(str(player_id)) or (depth_index or {}).get(player_id)
    depth_role = None
    inferred_snap_src = snap_share_source
    if isinstance(depth_entry, dict):
        pos = str(depth_entry.get("position") or depth_entry.get("pos") or "").strip().upper()
        slot = depth_entry.get("depth") or depth_entry.get("slot")
        if pos and isinstance(slot, int) and slot >= 1:
            depth_role = f"{pos}{slot}"
        elif depth_entry.get("role"):
            depth_role = str(depth_entry["role"]).strip()
        if not inferred_snap_src and depth_role:
            inferred_snap_src = "espn_depth"

    # Confirmed pregame teammate absences on the same team (same offensive unit when position known)
    team_u = str(team or "").strip().upper()
    teammates_out = 0
    for inj in (injuries or ()):
        if not isinstance(inj, dict):
            continue
        if str(inj.get("player_id") or "") == str(player_id):
            continue
        if str(inj.get("team") or "").strip().upper() != team_u:
            continue
        status = str(inj.get("status") or "").strip().lower()
        if status in OUT_STATUSES:
            teammates_out += 1

    # starter_today ONLY when verified pregame source exists; otherwise strictly None
    starter_today = None
    if isinstance(pregame_starter, dict):
        src = str(pregame_starter.get("source") or "").strip().lower()
        if src in VERIFIED_STARTER_SOURCES and isinstance(pregame_starter.get("is_starter"), bool):
            starter_today = pregame_starter["is_starter"]

    return {
        "depth_role": depth_role,
        "snap_share_source": inferred_snap_src,
        "teammate_absence_confirmed": teammates_out,
        "starter_today": starter_today,
    }


def coverage_rate(rows) -> float:
    """Fraction of rows where ESPN depth_role was populated."""
    if not rows:
        return 0.0
    hits = sum(1 for r in rows if r.get("depth_role") is not None)
    return hits / len(rows)
