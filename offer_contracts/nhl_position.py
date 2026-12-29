"""Short lived first period shot history for a verified NHL forward.

The receipt is for display only. It is not a research_log, point estimate,
tracking proof or forecast. Refreshing a quote cannot refresh this evidence.
"""
import math
import re

from .new_sports_prices import digest, rid, ts

OFFICIAL = re.compile(r"nhl:nhl:[1-9][0-9]{0,19}")
ROLES = {"C": "C", "LW": "L", "RW": "R"}
KEYS = ("sport", "platform", "player_id", "event_id", "player", "role", "stat", "team", "team_name",
        "opponent", "opponent_name", "teams", "match", "start", "variant")
TAG = "nhl.ud.sog.position.1"
SPLIT = "nhl.ud.sog.split.1"


def _terms(row):
    return [row["row_id"], {k: v for k, v in row["offer"].items() if k != "observed_at"}]


def _seal(row, main, contents):
    return digest([TAG, _terms(row), row["link"], _terms(main), main["identity"], main["forecast"]["id"], contents])


def _games(games, event, then):
    if not isinstance(games, list) or not 1 <= len(games) <= 20:
        return False
    seen = {event}
    for prior, start, opponent, count in games:
        if (not OFFICIAL.fullmatch(prior) or prior in seen or ts(start) >= then
                or type(opponent) is not int or opponent <= 0 or type(count) is not int or not 0 <= count <= 200):
            return False
        then = ts(start)
        seen.add(prior)
    return True


def packet(row, main, games, role, at):
    original = [main["row_id"], role, at, row["offer"]["observed_at"],
                min(ts(row["quote"]["expires_at"]), ts(main["join"]["expires_at"])), games]
    packed = [_seal(row, main, original), original]
    if checked(dict(row, nhl_position_form=packed), main, ts(at)):
        return packed


def checked(row, main, now):
    """The board separately checks both current offers and the source clock."""
    try:
        seal, original = row["nhl_position_form"]
        anchor, role, at, seen, expiry, games = original
        o, link, quote = row["offer"], row["link"], row["quote"]
        other, joined, ident = main["offer"], main["join"], main["identity"]
        then, first = ts(at), ts(seen)
        if (type(expiry) not in (int, float) or not math.isfinite(expiry) or not math.isfinite(now)
                or not first <= then < first + 300 or not then <= now
                or any(k in row for k in ("forecast", "join", "research_log", "price_ladder_only", "source_lock"))
                or row["no_forecast"] != "line_not_graded" or quote.get("missing_reason") or quote["fresh"] is not True
                or anchor != main["row_id"] or main.get("inferred_roster") or main.get("source_lock")
                or not joined["quote_fresh"] or joined["offer_revision"] != other["revision"]
                or joined["forecast_receipt_id"] != main["forecast"]["id"] or ident["source"] != "nhl"
                or link != {k: ident[k] for k in ("player_id", "event_id")}
                or not all(OFFICIAL.fullmatch(v) for v in link.values())
                or not all(o[k] == other[k] for k in KEYS)
                or o["sport"] != "nhl" or o["platform"] != "underdog" or o["stat"] != "shots_on_goal"
                or o["role"] not in ROLES or role not in ROLES.values() or role == ROLES[o["role"]]
                or other["scope"] != "full_game" or other["label"] != "Shots on Goal"
                or o["offer_id"] == other["offer_id"] or o["variant"] != "standard"
                or o["scope"] != "first_period" or o["label"] != "1st Period Shots on Goal"
                or o["line"] != .5 or set(o["sides"]) != {"over"}
                or o["observed_at"] != quote["observed_at"] or other["observed_at"] != joined["quote_observed_at"]
                or not first <= ts(o["observed_at"]) <= ts(quote["evaluated_at"]) <= now
                or not first <= ts(other["observed_at"]) <= ts(joined["evaluated_at"]) <= now
                or not then <= min(ts(quote["evaluated_at"]), ts(joined["evaluated_at"]))):
            return
        stop = min(expiry, then + 180, first + 300, ts(o["start"]), ts(quote["expires_at"]), ts(joined["expires_at"]))
        if now >= stop or not _games(games, link["event_id"], then):
            return
        if seal == _seal(row, main, original):
            return ({**link, "stat": o["stat"], "scope": o["scope"], "games": games}, stop)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return


def split_groups(checked, keys):
    """Collect only requested UD siblings, before deduplication. Never ignore a rejected sibling."""
    groups = {key: [] for key in keys if all(isinstance(v, str) for v in key)}
    if not 1 <= len(groups) <= 16:
        return {}
    seen, reused = set(), set()
    for row, why in checked:
        o = row.get("offer") if isinstance(row, dict) else None
        if not isinstance(o, dict) or o.get("platform") != "underdog":
            continue
        oid = o.get("offer_id")
        if isinstance(oid, str):
            if oid in seen:
                reused.add(oid)
            seen.add(oid)
        key = o.get("event_id"), o.get("player_id")
        if all(isinstance(v, str) for v in key) and key in groups:
            if why or len(groups[key]) == 8 or not isinstance(oid, str):
                del groups[key]
            else:
                groups[key].append(row)
    return {k: group for k, group in groups.items() if 3 <= len(group) <= 8
            and not any(r["offer"]["offer_id"] in reused for r in group)}


def _witnesses(row, group, ids, at, now):
    """All current native offers must support one athlete. Full-game values are never read as shots."""
    o, evidence = row["offer"], {}
    expiry = ts(row["quote"]["expires_at"])
    evaluated = row["quote"]["evaluated_at"]
    if not any(item is row for item in group):
        return
    for item in group:
        other = item["offer"]
        if (item["row_id"] != rid(other) or ("link" in item and item["link"] != ids)
                or any(k in item for k in ("source_lock", "price_ladder_only", "nhl_peer", "_nhl_reference",
                                           "_peer_stamp", "period_until", "inferred_roster", "prior_only", "late_roster_at"))
                or any(other[k] != o[k] for k in (*KEYS, "observed_at") if k != "stat")):
            return
        if item is row:
            continue
        stat = other["stat"]
        if (other["scope"] != "full_game" or stat in evidence or "nhl_position_form" in item
                or stat not in ("first_goal_scorer", "goals", "assists", "points", "power_play_points",
                                "plus_minus", "shots_on_goal")):
            return
        if "forecast" in item:
            # A forecast for full-game shots has its own, stricter position receipt.
            q, record = item["join"], item["identity"]
            if (stat not in ("goals", "assists", "points") or "research_log" in item
                    or record["source"] != "nhl" or ts(record["checked_at"]) > ts(at)
                    or q["quote_fresh"] is not True or q["quote_observed_at"] != o["observed_at"]
                    or q["forecast_receipt_id"] != item["forecast"]["id"] or q["offer_revision"] != other["revision"]):
                return
        else:
            q, record = item["quote"], item["research_log"]
            if ("join" in item or "identity" in item or q["fresh"] is not True or q["observed_at"] != o["observed_at"]
                    or record["scope"] != "full_game" or record["stat"] != stat or not record["games"]):
                return
            if stat == "first_goal_scorer" and (record.get("verified_splits") is not True
                    or other["label"] != "First Goalscorer" or other["line"] != .5 or set(other["sides"]) != {"over"}
                    or item.get("link") != row.get("link")):
                return
        if (any(k in record for k in ("inferred_roster", "prior_only", "late_roster_at", "roster_basis"))
                or any(record[k] != v for k, v in ids.items()) or q.get("missing_reason")
                or q["evaluated_at"] != evaluated):
            return
        expiry = min(expiry, ts(q["expires_at"]))
        evidence[stat] = [_terms(item), item.get("link"), record, q.get("forecast_receipt_id")]
    if now < expiry and "first_goal_scorer" in evidence and "goals" in evidence:
        return digest([_terms(row), row.get("link"), evidence]), expiry


def split_packet(row, group, games, proof, at):
    from . import nhl_peer
    facts = nhl_peer.authority(row, proof, at)
    ids = {k: proof[k] for k in ("event_id", "player_id")}
    current = ts(at)
    if (facts and nhl_peer.verify_authority(row, facts, current) and _games(games, ids["event_id"], current)):
        bound = _witnesses(row, group, ids, at, current)
        if bound:
            fingerprint, expiry = bound
            contents = [SPLIT, facts, expiry, games]
            return [digest([contents, fingerprint]), contents]


def checked_split(row, group, feed, now):
    """The first-goalscorer receipt attests the split reader ran. Require the exact original group."""
    from . import nhl_peer
    try:
        seal, contents = row["nhl_position_form"]
        tag, facts, expiry, games = contents
        if (tag != SPLIT or feed["state"] != "ok" or feed["at"] != row["offer"]["observed_at"]
                or type(expiry) not in (int, float) or not math.isfinite(expiry) or now >= expiry):
            return
        (event, player), _, at, stop = nhl_peer.verify_authority(row, facts, now)
        ids = {"event_id": event, "player_id": player}
        fingerprint, limit = _witnesses(row, group, ids, at, now)
        if _games(games, event, ts(at)) and seal == digest([contents, fingerprint]):
            return ({**ids, "stat": "shots_on_goal", "scope": "first_period", "games": games},
                    min(stop, expiry, limit))
    except nhl_peer.BAD:
        return
