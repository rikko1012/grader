"""Exact NFL Sleeper comparisons for live, research-only app listings.

The ordinary fixture index deliberately excludes inventory lines. This
separate join cannot add fixtures or change the primary player/price index.
"""
from collections import defaultdict
from copy import copy
import json
import os
import re

from quote_identity import _timestamp, club, numeric, person
from scripts import novig_coverage as nv

_LABELS = {
    "longest_reception": ("Longest Reception", "Longest Rec"),
    "longest_rush": ("Longest Rush",),
    "longest_completion": ("Longest Completion",),
    "field_goals": ("FG Made",),
    "extra_points": ("XP Made",),
    "kicking_points": ("Kicking Points",),
    "tackles": ("Tackles + Assists", "Tackles+Ast"),
    "sacks": ("Sacks",),
}
_STAT = re.compile(rb'"stat"\s*:\s*"(?:' + "|".join(_LABELS).encode() + rb')"')
_BAD = (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, OverflowError)


def current(now, snap=None):
    """Only the existing in-memory listing, never an on-demand fetch."""
    import workspace_listings as listing
    if not listing.enabled() or os.getenv("SCOUT_SLEEPER_EXTRA", "1").strip() == "0":
        return None
    view = listing.LIVE.get("nfl")
    if (not view or not view.get("cards") or view.get("gen") is None
            or (snap is not None and snap.get("gen") != view["gen"])
            or not numeric(view.get("at")) or not numeric(view.get("stop")) or not view["at"] <= now < view["stop"]):
        return None
    return view


def listings(view, feeds, now):
    """Validate each app's real standard number, both offered sides and earliest deadline."""
    import workspace_listings as listing
    if not view:
        return
    keep = listing.keep_s()
    unavailable = {"Out", *(v for code, v in listing.core.HOLD_SHORT.items() if code.startswith("av_"))}
    for ref, item in view["cards"].items():
        try:
            app, rid = ref
            if (app not in ("prizepicks", "underdog") or (feeds.get(app) or {}).get("state") != "ok"
                    or ref in (view.get("omit") or ()) or ref in (view.get("payouts") or ())
                    or not _STAT.search(item[0])):
                continue
            r = json.loads(item[0])
            m, e, o = r["market"], r["event"], r["offer"]
            if (r.get("inventory_only") is not True or r.get("research_only") is not True
                    or r.get("slip_ok") is not False or r.get("comparison_only") or r.get("price_ladder_only")
                    or e.get("status") != "scheduled" or e.get("started") or e.get("locked")
                    or r["state"]["kind"] != "ok" or not (r["player"].get("role") or "").strip()
                    or (r.get("scout", {}).get("hold") or {}).get("short") in unavailable
                    or m["period"] != "full_game" or m["period_label"] != "Full game" or m["line_type"] != "standard"
                    or m["stat_label"] not in _LABELS.get(m["stat"], ()) or " + " in r["player"]["name"]
                    or not numeric(r.get("inventory_until"))
                    or not rid or o["offer_id"] != rid or o["platform"] != app or not o.get("revision")
                    or o.get("revision_kind") != "exact" or not numeric(o["line"]) or o["line"] <= 0
                    or any(o.get(k) for k in ("promotional", "closed", "suspended", "locked"))
                    or not all(o[s]["offered"] is True for s in ("over", "under"))):
                continue
            _, _, start, _, _, _ = nv.board_identity(r, "nfl")
            lock, seen = _timestamp(e["lock_utc"]), _timestamp(o["seen_at"])
            end = min(view["stop"], lock, seen + keep, r["inventory_until"])
            if "expires_at" in o:
                end = min(end, _timestamp(o["expires_at"]))
            if seen <= now < end and lock <= start.timestamp():
                yield r, end
        except _BAD:
            continue


def attach(games, snap, candidates, meetings, now):
    """Keep Sleeper's full identity, two-team, position, rematch and cold-start checks."""
    import sleeper_links
    original = sleeper_links.link("nfl", games, candidates, now, meetings)
    view = current(now, snap)
    if not view or not candidates:
        return original, {}
    index = copy(games)
    index.resolved = {}
    for field in ("names", "players", "roles"):
        setattr(index, field, defaultdict(set, {k: set(v) for k, v in getattr(games, field).items()}))
    offers, by_app = {}, set()
    for row, end in listings(view, snap.get("feeds") or {}, now):
        e, p, o, m = (row[k] for k in ("event", "player", "offer", "market"))
        eid, pid = e["id"], p["id"]
        if games.games.get(eid) != (frozenset(club("nfl", t) for t in e["teams"]), _timestamp(e["start_utc"])):
            continue
        name = person("nfl", p["name"])
        index.names[eid, name].add(pid)
        index.players[eid, pid].add((name, club("nfl", p["team"])))
        index.roles[eid, pid].add(p["role"].strip().upper())
        key = eid, pid, m["stat"], m["period"]
        if key in games.ids:  # no override of a known market or a conflicting primary label
            continue
        key += (o["line"],)
        app = key, o["platform"]
        if app in by_app:
            offers[key] = None
        elif key not in offers:
            offers[key] = row, end
        elif offers[key] is not None:
            offers[key] = offers[key][0], min(end, offers[key][1])
        by_app.add(app)
    if not offers:
        return original, {}
    verified = {}
    existing = {q["source_id"]: q for q in original}
    for q in sleeper_links.link("nfl", index, candidates, now, meetings):
        if (q["stat"] not in _LABELS or q["period"] != "full_game"
                or not all(numeric(q.get(s)) and q[s] > 1 for s in ("over", "under"))):
            continue
        who = index.who(q, skew=0)
        hit = offers.get((*who[:2], q["stat"], q["period"], q["line"])) if who else None
        if hit:
            source = q["source_id"]
            if source in existing:
                if existing[source] != q:
                    continue
                q = existing[source]
            else:
                original.append(q)
            # The fallback only belongs to the exact quote object this pass verified.
            verified[source] = (q, *hit)
    return original, verified
