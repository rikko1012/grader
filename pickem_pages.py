"""Supplemental pick'em data for member research only.

Identifiers from the archived 2026-12-09 provider board, Splash filters,
HotStreak games and system.sports. Keep the usual per-provider parsers and
eligibility rules. No extra schedules, league geolocation or member requests.
"""
from collections import Counter, defaultdict

import pickem_extra as extra


# Full player totals only. No markets inferred from a similarly named sport.
EPICK = {"College Basketball": ("Basketball", 648, "cbb"),
         "College Football": ("American Football", 27653, "cfb"), "NHL": ("Ice Hockey", 234, "nhl")}
SPLASH = {"nhl": "nhl", "ncaab": "cbb", "ncaaf": "cfb"}
HOTSTREAK = {"NHL": ("4", "nhl"), "NCAA": ("9", "cbb")}
# League-specific type ids from the archived Splash filter catalogue. A
# definition is not an offer. A live, active player card is still required.
SPLASH_MORE = {
    "nhl": {"shots_on_goal": "shots_on_goal", "points": "points", "assists": "assists",
            "blocked_shots": "blocked_shots", "goals": "goals", "saves": "saves",
            "powerplay_points": "power_play_points"},
    "cbb": {"assists_plus_rebounds": "ra", "turnovers": "turnovers", "steals": "steals",
            "steals_plus_blocks": "stocks"},
    "cfb": {"passing_plus_rushing_yards": "pass_rush_yds", "longest_rush": "longest_rush",
            "longest_reception": "longest_reception", "field_goals_made": "field_goals",
            "total_kicking_points": "kicking_points", "receiving_touchdowns": "rec_td",
            "rushing_touchdowns": "rush_td", "extra_points_made": "extra_points"},
}
KIND = {"epick": "decimal", "splash": "chance", "hotstreak": "multiplier"}
MAX_ROWS = 800
MAX_PAGE = 200
MAX_CALLS = 2
TIMEOUT = 5


def _emit(o, now, p, teams, observed=None):
    book = o["book"]
    if (not o["subject_id"] or not o["game_id"] or not extra._text(o["player"]) or
            len(teams) != 2 or not all(extra._text(x) for x in teams) or teams[0].casefold() == teams[1].casefold()
            or not extra._number(o["line"]) or o["period"] != "game"
            or (o["line"] < 0 and (o["sport"], o["stat"]) != ("nhl", "plus_minus"))):
        return None
    team = o.get("team")
    if book != "epick" and team not in teams:
        return None
    sid = f'{book}:{o["sport"]}:{o["game_id"]}:{o["subject_id"]}:{o["stat"]}'
    seen = now if observed is None else observed
    start = o["event_start"]
    if not (len(sid) <= 240 and sid.isprintable() and extra._number(start) and extra._number(seen) and 0 < seen <= now):
        return None
    expires = min(start, seen + p["feed"]["stale_after_s"])
    if expires <= now:
        return None

    def read(d):
        side = o[d]
        v = side.get("payout" if book == "hotstreak" else "price")
        if not side["offered"] or not extra._number(v):
            return None
        ok = 0 < v < 1 if book == "splash" else v >= 1 if book == "hotstreak" else v > 1
        return v if ok else None

    over, under = read("over"), read("under")
    if over is None and under is None:
        return None
    row = dict(sport=o["sport"], book=book, source_id=sid, player=o["player"], teams=tuple(teams), start=start,
               stat=o["stat"], period="full_game", line=o["line"], kind=KIND[book], over=over, under=under,
               seen=seen, expires=expires)
    if team:
        row["team"] = team
    return row


def _unique(rows):
    ids = Counter(r["source_id"] for r in rows if r)
    return [r for r in rows if r and ids[r["source_id"]] == 1]


def _publish(st, rows, room, now):
    out = defaultdict(list)
    for row in _unique(rows):
        if room <= 0:
            break
        if row["seen"] <= now < row["expires"]:
            out[row["sport"]].append(row)
            room -= 1
    st["extra_rows"] = dict(out)


def epick(doc, p, now):
    """Validate the free board already in memory. A 304 must not change the
    exchange verification time, even when the main poll confirms its ETag."""
    import book_providers as bp
    age = p["feed"]["stale_after_s"]
    at = extra._start(doc.get("generatedAt"))
    if not at or not now - age < at <= now:
        return []
    stats = {"cbb": p["stats"]["nba"], "cfb": p["stats"]["nfl"],
             "nhl": {"player_total_assists": (" Total Assists", "assists", "game"),
                     "player_total_points": (" Total Points", "points", "game"),
                     "player_total_shots_on_goal": (" Total Shots On Goal", "shots_on_goal", "game"),
                     "player_total_saves": (" Total Saves", "saves", "game"),
                     "player_powerplay_points": (" Power Play Points", "power_play_points", "game"),
                     "player_total_blocked_shots": (" Total Blocked Shots", "blocked_shots", "game")}}
    events, teams = [], {}
    raw = [e for e in doc["sportEvents"] if isinstance(e, dict) and type(e.get("eventId")) is int]
    counts = Counter(e["eventId"] for e in raw)
    for e in raw:
        eid = e["eventId"]
        rule = EPICK.get(e.get("tournamentName"))
        if (not rule or rule[:2] != (e.get("sportName"), e.get("tournamentId"))
                or counts[eid] != 1 or e.get("status") != "not_started" or (extra._start(e.get("scheduled")) or 0) <= now):
            continue
        sides = e.get("competitors")
        if (not isinstance(sides, list) or len(sides) != 2 or not all(isinstance(c, dict) and c.get("id") for c in sides)
                or {c.get("side") for c in sides} != {"home", "away"} or sides[0]["id"] == sides[1]["id"]):
            continue
        events.append(e)
        teams[str(eid)] = [c.get("abbreviation") or c.get("name") for c in sides]
    groups = []
    for group in doc["markets"]:
        if not isinstance(group, dict) or str(group.get("eventId")) not in teams:
            continue
        markets = []
        for m in group.get("markets") or ():
            if (not isinstance(m, dict) or m.get("type") != "total" or type(m.get("id")) is not int
                    or type(m.get("playerId")) is not int or m["playerId"] <= 0 or m.get("status") != "active"):
                continue
            active = [c for c in m.get("marketContracts") or () if isinstance(c, dict) and c.get("status") == "active"]
            if len(active) != 1:
                continue
            c = active[0]
            verified = extra._start(c.get("quoteVerifiedAt"))
            if (not verified or not now - age < verified <= at or c.get("id") != m["id"]
                    or c.get("type") != "total" or c.get("playerId") not in (0, m["playerId"])
                    or c.get("subType") not in ("", m.get("subType")) or not extra._number(c.get("strike"))):
                continue
            if any(not isinstance(s, dict) or s.get("marketId") != m["id"] or s.get("status") not in (None, "active")
                   for selection in c.get("selections") or [] for s in selection):
                continue
            markets.append(m)
        if markets:
            groups.append(dict(eventId=group["eventId"], markets=markets))
    offers, _ = bp.parse_epick(dict(sportEvents=events, markets=groups), now, stats, {k: v[2] for k, v in EPICK.items()})
    return _unique([_emit(o, now, p, teams[o["game_id"]], o["source_at"]) for o in offers])


def epick_publish(st, p, doc, count, now):
    room = min(MAX_ROWS, p["feed"]["max_offers"] - count)
    if room <= 0 or not extra.enabled("epick"):
        st.pop("extra_rows", None)
        return
    try:
        _publish(st, epick(doc, p, now), room, now)
        st["extra_status"] = "ok"
    except Exception as exc:
        st.update(extra_rows={}, extra_status=type(exc).__name__)


def _byid(rows):
    result = {}
    for row in rows or ():
        if isinstance(row, dict) and extra._text(row.get("id")):
            result[row["id"]] = row if row["id"] not in result else {}
    return result


def splash(doc, p, now, league):
    import book_providers as bp
    inc = doc["included"]
    sport = SPLASH[league]
    entities, games, teams = (_byid(inc[k]) for k in ("entities", "games", "teams"))
    # The college catalogues use the same ids and meanings as their matching
    # professional sports. Ambiguous "interceptions" and binary scorers stay out.
    rules = {"nhl": {}, "cfb": dict(p["stats"]["nfl"]), "cbb": dict(p["stats"]["nba"])}
    rules[sport].update({k: (stat, "game") for k, stat in SPLASH_MORE[sport].items()})
    valid, team_by_game = [], {}
    for card in doc["data"]:
        if not isinstance(card, dict) or card.get("league") != league:
            continue
        for r in [card] + (card.get("related_props") or []):
            if (not isinstance(r, dict) or not extra._number(r.get("line")) or
                    any(r.get(k) != card.get(k) for k in ("league", "entity_id", "team_id", "game_id"))):
                continue
            entity, g = entities.get(r.get("entity_id"), {}), games.get(r.get("game_id"), {})
            if (entity.get("league") != league or entity.get("current_team_id") != r.get("team_id")
                    or entity.get("name") != r.get("entity_name") or g.get("league") != league
                    or g.get("start_date") != r.get("game_start") or (g.get("state") or {}).get("phase") != "pregame"):
                continue
            pair = [g.get("home") or {}, g.get("away") or {}]
            if (r["team_id"] not in {side.get("id") for side in pair}
                    or any(side.get("league") != league or not extra._text(side.get("alias"))
                           or teams.get(side.get("id"), {}).get("alias") != side["alias"]
                           or teams[side["id"]].get("league") != league for side in pair)):
                continue
            team_by_game[g["id"]] = [side["alias"] for side in pair]
            valid.append(dict(r, related_props=[]))
    result, skipped = bp.parse_splash(dict(data=valid, included=inc), now, rules, {league: sport})
    if skipped.get("unreadable page"):
        raise ValueError("invalid page")
    return _unique([_emit(o, now, p, team_by_game[o["game_id"]]) for o in result])


def leagues(doc, now):
    import book_providers as bp
    ids, _ = bp.hotstreak_games(doc, HOTSTREAK)
    out = {}
    for label, (expected, sport) in HOTSTREAK.items():
        lid = ids.get(label)
        if not lid or bp._gid_num(lid, "League") != expected:
            continue
        valid = []
        for g in doc["data"]["games"]:
            lg = g.get("league") or {}
            if ((lg.get("name"), lg.get("id")) != (label, lid) or g.get("status") != "pregame"
                    or not g.get("id") or (extra._start(g.get("scheduledAt")) or 0) <= now):
                continue
            pair = g.get("opponents")
            if (isinstance(pair, list) and len(pair) == 2 and all(t.get("id") for t in pair)
                    and pair[0]["id"] != pair[1]["id"]):
                valid.append(g)
        _, opp = bp.hotstreak_games({"data": {"games": valid}}, {label: sport})
        if len(opp) == 2 * len(valid) and opp:
            out[label] = lid, opp
    return out


def hotstreak(doc, p, now, league, table):
    import book_providers as bp
    sport = HOTSTREAK[league][1]
    feed = p["feed"]
    # HotStreak NCAA is only usable when an exact basketball category is
    # present. Hockey 225 ("Shots") is not assumed to be shots on goal.
    stats = {"cbb": p["stats"]["nba"],
             "nhl": {n: (stat, "game") for n, stat in (("226", "goals"), ("227", "assists"), ("228", "blocked_shots"),
                                                       ("231", "saves"), ("233", "power_play_points"), ("234", "plus_minus"),
                                                       ("235", "points"), ("238", "faceoffs_won"), ("239", "hits"))}}
    _, opp = table[league]
    offers, sk = bp.parse_hotstreak(doc, now, stats, sport, opp, {}, feed["ladder_keep"], feed["max_markets_bytes"])
    if sk.get("unreadable page"):
        raise ValueError("invalid page")
    teams = {v["game"]: v["teams"] for v in opp.values()}
    return _unique([_emit(o, now, p, teams[o["game_id"]]) for o in offers if o["market_id"]])


def _page(book, league, page, p, table, fetch, now):
    import book_providers as bp
    f = p["feed"]
    opts = dict(timeout=min(TIMEOUT, f["timeout_s"]), tries=1)
    if book == "splash":
        offset = page * f["page_size"]
        url = f["props_url"].format(league=league, offset=offset, limit=f["page_size"])
        _, data, _ = fetch(url, **opts)
        doc = bp._json(data)
        more = len(doc["data"]) == f["page_size"] and type(doc.get("total")) is int and doc["total"] > offset + f["page_size"]
        return splash(doc, p, now, league), more
    variables = {"page": page + 1, "filters": {"league": table[league][0], "activeMarketsOnly": True}}
    url = bp._hs_url(f, bp.HOTSTREAK_SEARCH_Q, variables, "search")
    _, data, _ = fetch(url, headers={f["version_header"]: str(f["client_version"])}, **opts)
    doc = bp._json(data)
    section = doc["data"]["search"]
    count = len(section["results"])
    more = count > 0 and type(section.get("totalCount")) is int and section["totalCount"] > count
    return hotstreak(doc, p, now, league, table), more


def pages(st, p, table, fetch, sleep, clock, deadline, used, now, scheduled=False):
    """Use up to two idle page slots after the primary leagues finish. A failed
    league rotates to the back. Never create new primary offers or change grades."""
    import book_providers as bp
    book, feed = st["id"], p["feed"]
    room = min(MAX_ROWS, feed["max_offers"] - len(st["offers"]))
    if not extra.enabled(book) or not table or room <= 0:
        for k in ("extra_rows", "extra_pages", "extra_attempts", "extra_status"):
            st.pop(k, None)
        return
    if st["backoff_until"] > now:
        return
    slots = min(MAX_CALLS, len(feed["leagues"]) * feed["max_pages_per_league"] - used)
    attempts, cache = st.setdefault("extra_attempts", {}), st.setdefault("extra_pages", {})
    deadline = min(deadline, clock() + (TIMEOUT + feed["page_gap_s"]) * MAX_CALLS + 1)
    for key in list(cache):
        if key[0] not in table:
            del cache[key]
    active = {}
    if book == "hotstreak":
        active = {v["game"]: (v["start"], tuple(v["teams"])) for _, opp in table.values() for v in opp.values()}
    try:
        for league in sorted(table, key=lambda k: attempts.get(k, 0)):
            if slots <= 0 or clock() + feed["page_gap_s"] + TIMEOUT >= deadline:
                break
            sleep(feed["page_gap_s"])
            if clock() + TIMEOUT >= deadline:
                break
            page = int(cache.get((league, 0), ([], False))[1] and feed["max_pages_per_league"] > 1)
            attempts[league] = now
            st["requests"] += 1
            slots -= 1
            rows, more = _page(book, league, page, p, table, fetch, now)
            cache[league, page] = rows[:MAX_PAGE], more and not page
            if page:
                cache[league, 0] = cache[league, 0][0], False
            elif not more:
                cache.pop((league, 1), None)
            st["extra_status"] = "ok"
    except bp.FetchError as exc:
        st["extra_status"] = "read failed"
        if exc.status in (403, 426, 429) or exc.retry_after:
            at = max(now, clock()) if scheduled else now
            bp.on_failure(st, feed, at, exc)
            wait = min(253402300799, at + (exc.retry_after or 0))
            if exc.status == 426:
                wait = max(wait, at + feed.get("outdated_backoff_s", feed["backoff_max_s"]))
            st.update(backoff_until=max(st["backoff_until"], wait), next_at=max(st["next_at"], wait))
    except Exception as exc:
        st["extra_status"] = type(exc).__name__
    finally:
        data = [r for rows, _ in cache.values() for r in rows
                if r["seen"] <= now < r["expires"] and
                (book != "hotstreak" or active.get(r["source_id"].split(":")[2]) == (r["start"], r["teams"]))]
        _publish(st, data, room, now)
