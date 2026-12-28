"""T2.3: Expose already-collected ESPN depth charts, roles, and splits as candidate features for sm-2.

Flag-gated behind SPORTS_ESPN_FEATURES (default OFF).
Ground rules:
- Emits depth_role, snap_share_source, teammate_absence_confirmed, and starter_today.
- starter_today is ONLY populated when a verified pregame starter source exists; otherwise it is
  explicitly None (never silently defaulted to True / "starter").
- Never reads post-event / actual game stats.
"""
from __future__ import annotations

from datetime import datetime
import os

VERIFIED_STARTER_SOURCES = frozenset({"official_lineup", "espn_verified_pregame", "team_pregame_release"})
OUT_STATUSES = frozenset({"out", "inactive", "ir", "injured reserve", "suspended"})


def enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return (env.get("SPORTS_ESPN_FEATURES") or "").strip().lower() in ("1", "true", "on", "yes")


def _clock(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else None
    except ValueError:
        return None


def _id(value):
    return str(value).strip() if type(value) in (str, int) else ""


def extract_nfl_features(player_id: str, team: str, *, depth_index: dict | None = None,
                         injuries: list[dict] | None = None,
                         pregame_starter: dict | None = None,
                         snap_share_source: str | None = None,
                         forecast_at=None, start_at=None) -> dict:
    """Only observed pre-lock evidence counts. Zero confirmations need not mean everyone plays."""
    pid = _id(player_id)
    club = _id(team).upper()
    forecast, start = _clock(forecast_at), _clock(start_at)

    def verified(row):
        if not (pid and club and isinstance(row, dict) and forecast and start and forecast < start):
            return False
        if _id(row.get("team")).upper() != club:
            return False
        stamps = [_clock(row[k]) for k in ("observed_at", "known_at") if k in row]
        return bool(stamps) and all(t is not None and t <= forecast for t in stamps)

    depth_role = None
    depth = depth_index.get(pid) if isinstance(depth_index, dict) else None
    if verified(depth) and _id(depth.get("player_id", pid)) == pid:
        # ESPN depth is zero-based. Its formatted role also disambiguates WR1 vs WR2.
        pos = _id(depth.get("position") or depth.get("pos")).upper()
        slot = depth.get("depth", depth.get("slot"))
        depth_role = _id(depth.get("role")) or None
        if not depth_role and pos and type(slot) is int:
            rank = slot + 1 if "pos" in depth and "depth" in depth else slot
            if rank > 0:
                depth_role = f"{pos}{rank}"

    # Take each player's latest observation. Conflicts at one instant are unknown.
    latest = {}
    for row in injuries or ():
        if not verified(row):
            continue
        mate = _id(row.get("player_id"))
        if not mate or mate == pid:
            continue
        at = _clock(row.get("observed_at", row.get("known_at")))
        status = _id(row.get("status")).lower()
        confirmed = status in OUT_STATUSES and row.get("confirmed", True) is True
        old = latest.get(mate)
        if old is None or at > old[0]:
            latest[mate] = at, confirmed
        elif at == old[0]:
            latest[mate] = at, old[1] and confirmed

    starter_today = None
    if verified(pregame_starter) and _id(pregame_starter.get("player_id")) == pid:
        src = _id(pregame_starter.get("source")).lower()
        if src in VERIFIED_STARTER_SOURCES and type(pregame_starter.get("is_starter")) is bool:
            starter_today = pregame_starter["is_starter"]

    return {
        "depth_role": depth_role,
        "snap_share_source": (snap_share_source or "espn_depth") if depth_role else None,
        "teammate_absence_confirmed": sum(out for _, out in latest.values()),
        "starter_today": starter_today,
    }


def from_snapshot(inputs, player_id, team, as_of, start_at, event_rows):
    """Reuse ro-1's verified higher-ranked positional teammates and lineup, without new reads."""
    depth = inputs.get("depth", {})
    role = depth.get("value") or {}
    mates = inputs.get("higher_rank_teammates", {}).get("value", [])
    club = team or role.get("team")
    injuries = []
    for mate in mates:
        # ro-1 applies the existing availability rule (including return date)
        # and verifies that each teammate is higher on the same team chart.
        lineup = mate.get("lineup") or {}
        if lineup:
            raw = event_rows.get(("lineup", mate["player_id"]), {}).get("p") or {}
            if not raw.get("team") or raw["team"] != club:
                continue
        inactive = lineup.get("active") is False
        status = (mate.get("desig") or {}).get("status")
        injuries.append(dict(team=role.get("team"), player_id=mate["player_id"],
                             observed_at=mate["observed_at"], status="inactive" if inactive else status,
                             confirmed=mate.get("out") is True and lineup.get("active") is not True))
    entry = inputs.get("lineup", {})
    lineup = entry.get("value") or {}
    raw = event_rows.get(("lineup", player_id), {}).get("p") or {}
    starter = dict(source="espn_verified_pregame", player_id=player_id, team=raw.get("team"),
                   observed_at=entry.get("observed_at"), is_starter=lineup.get("starter"))
    if lineup.get("active") is False or lineup.get("did_not_play") is True:
        starter = None
    return extract_nfl_features(
        player_id, club, forecast_at=as_of, start_at=start_at, injuries=injuries,
        pregame_starter=starter, depth_index={player_id: dict(role, observed_at=depth.get("observed_at"))},
    )


def coverage_rate(rows) -> float:
    """Fraction of rows where ESPN depth_role was populated."""
    if not rows:
        return 0.0
    hits = sum(1 for r in rows if r.get("depth_role") is not None)
    return hits / len(rows)
