"""Display-only Underdog alternatives present in a successful public board read.

The ordinary parser admits the anchor. Require its exact provider market, player,
appearance, stat, team and game for each alternative. Never fetch on a card read.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import isfinite
import time


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        n = float(value)
        return n if isfinite(n) else None
    except (OverflowError, ValueError, TypeError):
        return None


def active_options(line):
    """Never read the price of an inactive side. Contradictory active prices
    cannot be resolved by the order in which the app sent the options.
    """
    active = {}
    for opt in line.get("options") or ():
        if not isinstance(opt, dict) or opt.get("status") not in (None, "active"):
            continue
        side = opt.get("choice")
        if side not in ("higher", "lower"):
            continue
        raw = opt.get("payout_multiplier")
        payout = number(raw)
        if raw not in (None, "") and (payout is None or payout <= 0):
            return None
        price = number(opt.get("decimal_price"))
        pair = payout, price if price is not None and price > 1 else None
        if side in active and active[side] != pair:
            return None
        active[side] = pair
    return active


def _when(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (OverflowError, OSError, ValueError):
        return None


def _iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def _unique(rows):
    found = {}
    for item in rows or ():
        if isinstance(item, dict) and item.get("id"):
            key = item["id"]
            found[key] = None if key in found else item
    return found


def ladders(body, sport_id, anchors, seen_at, ttl, *, balanced_anchors=False):
    """{raw standard line id: alternatives}, never a second board or a forecast.

    Some leagues admit a single balanced line with non-neutral multipliers.
    For those, balanced_anchors requires any alternative to be explicitly
    marked as such. Ambiguous groups never supply a price.
    """
    try:
        return _ladders(body, sport_id, set(map(str, anchors)), seen_at, ttl, balanced_anchors)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        # Bad optional metadata must not suppress the underlying board.
        return {}


def _ladders(body, sport_id, anchors, seen_at, ttl, balanced_anchors):
    seen = _when(seen_at)
    if not seen or not anchors:
        return {}
    groups = defaultdict(list)
    games, players, apps, lines = (_unique(body.get(k)) for k in ("games", "players", "appearances", "over_under_lines"))
    for line_id, ln in lines.items():
        if not ln or ln.get("status") != "active" or ln.get("live_event") or ln.get("non_discounted_stat_value") is not None:
            continue
        ou = ln.get("over_under") or {}
        st = ou.get("appearance_stat") or {}
        app = apps.get(st.get("appearance_id")) or {}
        game = games.get(app.get("match_id")) or {}
        person = players.get(app.get("player_id")) or {}
        if (game.get("sport_id") != sport_id or person.get("sport_id") != sport_id
                or any(x.get("sport_id") not in (None, sport_id) for x in (app, st, ou, ln))
                or game.get("status") != "scheduled" or app.get("match_type") != "Game"
                or st.get("match_type") not in (None, "Game") or st.get("graded_by") != "high_score"
                or (st.get("match_id") is not None and str(st["match_id"]) != str(game["id"]))
                or not st.get("stat") or not st.get("display_stat")
                or not ou.get("id") or ou["id"] != ln.get("over_under_id") or ou.get("category") != "player_prop"
                or ou.get("boost") or ou.get("supercharge_type") or ln.get("line_type") not in ("balanced", "alternate")):
            continue
        teams = (game.get("away_team_id"), game.get("home_team_id"))
        if not all(teams) or teams[0] == teams[1] or app.get("team_id") not in teams:
            continue
        start = _when(game.get("scheduled_at"))
        expires = _when(ln["expires_at"]) if ln.get("expires_at") else start
        value, options = number(ln.get("stat_value")), active_options(ln)
        if (not start or not expires or min(expires, start) <= seen or value is None or value < 0 or not options
                or any(not multiplier for multiplier, _ in options.values())):
            continue
        until = min(seen + ttl, start, expires)
        key = (ou["id"], app["id"], person["id"], game["id"], app["team_id"], st["stat"], st["display_stat"])
        standard = ln.get("line_type") == "balanced" and (balanced_anchors or all(mult == 1 for mult, _ in options.values()))
        groups[key].append((str(line_id), value, options, until, standard))
    out = {}
    for entries in groups.values():
        base = [entry for entry in entries if entry[-1]]
        if len(base) != 1 or base[0][0] not in anchors:
            continue
        anchor, main, _, lock, _ = base[0]
        counts = Counter(entry[1] for entry in entries)
        prices = []
        for line_id, value, options, until, standard in entries:
            if standard or line_id in anchors or counts[value] != 1 or value == main:
                continue
            row = dict(platform="underdog", line_type="alternate", line=value, seen_at=_iso(seen),
                       expires_at=_iso(min(until, lock)), over="higher" in options, under="lower" in options)
            for choice, side in (("higher", "over"), ("lower", "under")):
                if choice in options:
                    row[side + "_multiplier"] = options[choice][0]
            prices.append(row)
        if prices:
            prices.sort(key=lambda x: (abs(x["line"] - main), x["line"]))
            out[anchor] = sorted(prices[:20], key=lambda x: x["line"])
    return out


def fresh(rows, lock=None, now=None):
    now = time.time() if now is None else now
    if not isinstance(rows, (list, tuple)) or (lock is not None and (_when(lock) or 0) <= now):
        return []
    result = []
    for row in rows[:20]:
        if (not isinstance(row, dict) or row.get("platform") != "underdog" or row.get("line_type") != "alternate"
                or number(row.get("line")) is None or float(row["line"]) < 0
                or not any(row.get(side) is True for side in ("over", "under"))
                or any(type(row.get(side)) is not bool or (row[side] and (number(row.get(side + "_multiplier")) or 0) <= 0)
                       for side in ("over", "under"))):
            continue
        seen, expires = _when(row.get("seen_at")), _when(row.get("expires_at"))
        if seen and expires and seen <= now < expires:
            safe = dict(platform="underdog", line_type="alternate", line=float(row["line"]), seen_at=_iso(seen),
                        expires_at=_iso(min(expires, _when(lock))) if lock else _iso(expires))
            for side in ("over", "under"):
                safe[side] = row[side]
                if row[side]:
                    safe[side + "_multiplier"] = float(row[side + "_multiplier"])
            result.append(safe)
    return result
