"""Previous games for a few unresolved NHL names, outside every price, link and forecast."""
from itertools import chain
import re
import time

from offer_contracts import new_sports_prices as wire, nhl_names
from . import identity, nhl_position, research, splits


def _check(row, events, players, at, memo):
    o, q = row["offer"], row["quote"]
    pair = nhl_names.PAIRS[o["player_id"]]
    tick = wire.ts(at)
    receipt = dict(o, source_description=o["opponent"]) if o["platform"] == wire.PP else o
    if (not nhl_names.target(row) or not nhl_position._revision(receipt) or q["evaluated_at"] != at
            or not 0 <= tick - wire.ts(o["observed_at"]) < wire.LIFE or tick >= wire.ts(q["expires_at"])
            or identity.resolve(o, events, players, now=at, memo=memo).get("reason") != "unverified_player_event_team"):
        return
    # Only the accented/unaccented official Montreal title on the same club ID.
    named = dict(o)
    if o["opponent"] == "MTL" and o["opponent_name"] == "Montreal Canadiens":
        named["opponent_name"] = "Montréal Canadiens"
    check = identity.resolve(dict(named, player=pair[5]), events, players, now=at, memo=memo)
    if (not check["resolved"] or check["source"] != "nhl" or check["source_start"] != o["start"]
            or (check["player_id"], check["role"]) != pair[3:5]
            or row.get("link", {}).get("event_id", check["event_id"]) != check["event_id"]):
        return
    # A second appearance of either spelling on this team, or the same ID anywhere,
    # is a conflict even when one row is stale. Never accept an inferred roster.
    names = {identity.key(pair[2]), identity.key(pair[5])}
    person, = [p for p in players if p["id"] == pair[3] or
               (p["team_id"] == check["team_id"] and names & identity.player_keys(p, espn=False))]
    event, = [e for e in events if e["id"] == check["event_id"] or
              (e["start"] == o["start"] and any(t["id"] == check["team_id"] for t in e["teams"]))]
    catalog = memo[identity._INDEX]
    if (person["name"] != pair[5] or person.get("roster_basis") or person.get("event_id")
            or person.get("source", "nhl") != "nhl" or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{9}", event["id"])
            or not identity._book_fixture(named, event, o["teams"].index(o["team"]),
                                          catalog.keys[id(event)], catalog.owners, pair)
            or any(not 0 <= tick - wire.ts(check["proof"][key]) < 21600
                   for key in ("event_observed_at", "player_observed_at"))):
        return
    return check


def _games(o, check, prior, detail, at, end):
    pid, eid = check["player_id"], check["event_id"]
    boxes = prior(pid)
    if (not boxes or time.monotonic() >= end or any(
            b["source"] != "nhl" or b["sport"] != "nhl" or b["scope"] != "full_game" or b["player_id"] != pid
            or not b.get("_revision") or b["context"]["role"] != "skater" or b["context"]["completed"] is not True
            or b["event_id"] == eid or wire.ts(b["start"]) >= wire.ts(at) or wire.ts(b["known_at"]) > wire.ts(at)
            for b in boxes)):
        return
    if o["stat"] == "first_goal_scorer":
        games = splits.games("nhl", o, check, boxes, detail(pid), at)
    else:
        games = research.card(boxes, "nhl", pid, "goals", o["line"], before=at, known_by=at,
                              context_filter={"completed": True, "role": "skater"}, game_limit=20)["games"]
    if games:
        return dict(player_id=pid, event_id=eid, stat=o["stat"], scope=o["scope"],
                    games=[[g["event_id"], g["start"], g["opponent"], g["value"]] for g in games[:20]])


def _price_rows(extra):
    for row in extra:
        # The PP reader uses this private flag after collection to schedule
        # unfinished work. Check a copy only for its own named ladder rows.
        if (row.get("_nhl_attempted") is True and row["offer"].get("platform") == wire.PP
                and row["offer"].get("player_id") in nhl_names.PAIRS
                and isinstance(row.get("_ladder_key"), str) and re.fullmatch(r"[0-9a-f]{32}", row["_ladder_key"])):
            row = row.copy()
            del row["_nhl_attempted"]
        yield row


def collect(primary, extra, result, events, players, at, prior, detail, end):
    """Last on the existing price reader. No new turn, carried proofs or network requests."""
    candidates, conflicts, actors = {}, set(), {}
    for row in chain(primary, _price_rows(extra)):
        o = row["offer"]
        who = o.get("player_id")
        if who not in nhl_names.PAIRS:
            continue
        actor = tuple(o.get(k) for k in ("player", "role", "team", "team_name", "opponent", "opponent_name",
                                         "teams", "match", "event_id", "start", "observed_at"))
        if actors.setdefault(who, actor) != actor:
            conflicts.add(who)
        key = who, o["stat"]
        if key in candidates:
            conflicts.add(who)
        candidates[key] = row
    memo = {}
    for (who, stat), row in candidates.items():
        if who in conflicts or stat not in ("goals", "first_goal_scorer") or time.monotonic() >= end:
            continue
        try:
            check = _check(row, events, players, at, memo)
            if not check or time.monotonic() >= end:
                continue
            o = row["offer"]
            data = _games(o, check, prior, detail, at, end)
            if data and time.monotonic() < end:
                proof = [at, o["observed_at"], row["quote"]["expires_at"], check["proof"]["event_observed_at"],
                         check["proof"]["player_observed_at"], data]
                result[row["row_id"]] = [nhl_names.seal(o, proof), proof]
        except nhl_position.FAIL:
            continue
