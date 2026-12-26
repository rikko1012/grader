"""Pregame component totals on one NBA board.

Source components are simultaneous means. A total's expectation adds exactly,
including when the components are correlated. No distribution, side, payout,
grade or stake is inferred from the sum. Ambiguous IDs or rotation versions
must leave the existing estimate alone.
"""
import math
import re
from datetime import datetime
from typing import NamedTuple

PARTS = {"pa": ("points", "assists"), "pr": ("points", "rebounds"),
         "ra": ("rebounds", "assists"), "pra": ("points", "rebounds", "assists")}
CORE = frozenset(PARTS["pra"])
MODEL = "nmr-sum-1"
MAX_AGE = 3600
DIGITS = re.compile(r"[1-9][0-9]{0,15}")


def _time(iso):
    if isinstance(iso, str):
        try:
            t = datetime.fromisoformat(iso)
            return t.timestamp() if t.tzinfo is not None else None
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _within(x, lo, hi):
    return type(x) in (float, int) and lo <= x <= hi


def _identity(r):
    e, pl, m = r.get("event") or {}, r.get("player") or {}, r.get("market") or {}
    if (r.get("sport") != "nba" or e.get("status") != "scheduled" or m.get("period") != "full_game"
            or (r.get("state") or {}).get("kind") != "ok" or " + " in str(pl.get("name") or "")
            or r.get("view_only") or r.get("comparison_only")):
        return None
    ev, pid, team = e.get("id"), pl.get("id"), pl.get("team")
    if (not isinstance(ev, str) or not ev.startswith("nba:espn:") or not DIGITS.fullmatch(ev[9:])
            or not isinstance(pid, str) or not pid.startswith("nba:player:espn:") or not DIGITS.fullmatch(pid[16:])
            or not isinstance(team, str) or not team or team == pl.get("opponent")):
        return None
    start = _time(e.get("start_utc"))
    if not start:
        return None
    return ev, pid, team, start


class Component(NamedTuple):
    mean: float
    stamp: tuple


class RotationTotals:
    """Bounded per-board index. No IO, no next-slate cache."""

    def __init__(self, now):
        self.now = now
        self.by_player = {}

    def add(self, r):
        stat = (r.get("market") or {}).get("stat")
        if stat not in CORE:
            return
        sc = r.get("scout") or {}
        if (sc.get("model_version") != "sm-1" or not sc.get("rotation")
                or any(sc.get(k) for k in ("hold","ga","ap","uncalibrated","letter_held","chance_withheld","shadow",
                                           "rotation_split","side_unavailable","unavailable"))
                or sc.get("no_stake") not in (None,"no_edge","grade_only","push_basis")
                or not _within(sc.get("projection"),0.,150.)):
            return
        key = _identity(r)
        if key is None or key[3] <= self.now:
            return
        rot = sc["rotation"]
        model, at = sc.get("projection_model"), _time(sc.get("projection_at"))
        if (not isinstance(model,str) or not model.startswith("nmr-1:") or len(model)>130
                or not isinstance(rot,dict) or not isinstance(rot.get("role"),str) or not rot["role"]
                or not _within(rot.get("minutes"),.01,48.) or not _within(rot.get("games"),1,1000)
                or not _within(rot.get("out",0),0,30) or not at or not 0 <= self.now-at <= MAX_AGE):
            return
        row = Component(sc["projection"],(model, at, rot["minutes"], rot["role"], rot.get("out",0)))
        group = self.by_player.setdefault(key, {})
        if group.setdefault(stat,row) != row:
            group[stat] = None  # Never pick whichever conflicting source came first.

    def get(self, r):
        terms = PARTS.get((r.get("market") or {}).get("stat"))
        if not terms:
            return None
        group = self.by_player.get(_identity(r))
        if not group or any(not group.get(k) for k in terms):
            return None
        stamp = group[terms[0]].stamp
        if any(group[k].stamp != stamp for k in terms):
            return None
        model, t, minutes, role, out = stamp
        return dict(model=MODEL, source=model, at=t, minutes=minutes, role=role, out=out,
                    projection=round(math.fsum(group[k].mean for k in terms),3),
                    parts={k:group[k].mean for k in terms})
