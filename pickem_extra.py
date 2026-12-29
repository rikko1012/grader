"""View-only extra pick'em data from the existing provider polls.

No reader, URL, subscriber or request-time fetch of its own. The provider's
ordinary discovery feed is authoritative. The primary four sports always go
first and never compete with these lines for queue, deadline or record space.
No grade, payout conversion, canonical player mapping or persistent data here.
"""
from collections import Counter, defaultdict
from datetime import datetime
import math
import os
import re

# Competition names, codes and sports recorded in tests/fixtures/dabble/
# competitions_active.json. Bind the current id at discovery, not a stale id.
# The first group interleaves sports when several leagues are available.
COMPETITIONS = {
    ("US NHL", "NHL", "Ice Hockey"): "nhl",
    ("CBB", "CBB", "Basketball"): "cbb",
    ("CFB", "CFB", "American Football"): "cfb",
    ("England - Premier League", "SOC", "Football"): "soccer",
    ("Men's Tennis", "TEN", "Tennis"): "tennis",
    ("USA - Major League Soccer", "SOC", "Football"): "soccer",
    ("Women's Tennis", "TEN", "Tennis"): "tennis",
    ("France - Ligue 1", "SOC", "Football"): "soccer",
    ("Germany - Bundesliga", "SOC", "Football"): "soccer",
    ("Italy - Serie A", "SOC", "Football"): "soccer",
    ("Spain - LaLiga", "SOC", "Football"): "soccer",
}
SPORTS = tuple(dict.fromkeys(COMPETITIONS.values()))
# Only explicit player-stat keys. In the board's full_game scope soccer
# means regulation plus stoppage (Dabble General Game Rules §14.4).
STATS = {
    "nhl": {"goals": "goals", "assists": "assists", "points": "points",
            "shots-on-goal": "shots_on_goal", "blocked-shots": "blocked_shots",
            "goalie-saves": "saves", "saves": "saves", "hits": "hits", "faceoffs-won": "faceoffs_won"},
    "soccer": {"shots": "shots", "shots-on-target": "shots_on_target", "goals": "goals",
               "assists": "assists", "assists+goals": "goals_assists", "passes-attempted": "passes_attempted",
               "goalie-saves": "saves", "tackles": "tackles", "clearances": "clearances", "crosses": "crosses"},
    "tennis": {"aces": "aces", "double-faults": "double_faults", "games-won": "games_won",
               "break-points-won": "breakpoints_won", "sets-won": "sets_won"},
}
_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_PARTIAL = re.compile(r"\b(?:period|quarter|half|inning|set|q[1-4]|[1-4]q|[1-4]h|[1-5](?:st|nd|rd|th)|first|second|third|fourth|in play|live|season)\b", re.I)
MAX_EVENTS = 8                    # two details/poll, refreshed every ≤4 polls when healthy
MAX_ROWS = 800                    # also bounded by unused provider slots
MAX_SECONDS = 18
MAX_FETCH = 5                     # one attempt, no supplemental retries


def enabled(book="dabble"):
    import book_providers as bp
    return (os.getenv("SCOUT_PICKEM_EXTRA") == "1" and os.getenv("SCOUT_RESEARCH_1220", "1") == "1"
            and bp.enabled(book))


def publication(sport, now):
    """Immutable generations, including a fresh-to-stale transition without a new poll."""
    import book_providers as bp
    if sport not in SPORTS:
        return ()
    out = []
    for book in ("dabble", "splash", "epick", "hotstreak"):
        if enabled(book):
            st, feed = bp.state(book), bp.providers()[book]["feed"]
            if bp.freshness(st, feed, now) == "ok" and now >= st["at"]:
                out.append((book, st["at"], st.get("extra_rows", {}).get(sport, ())))
    return tuple(out)


def offers(sport, now):
    """One immutable publication, returned as private copies to the caller."""
    import book_providers as bp
    if sport not in SPORTS or not _number(now):
        return []
    result = []
    for book in ("dabble", "splash", "epick", "hotstreak"):
        if not enabled(book):
            continue
        st, feed = bp.state(book), bp.providers()[book]["feed"]
        if bp.freshness(st, feed, now) != "ok" or now < st["at"]:
            continue
        rows = st.get("extra_rows", {}).get(sport, ())
        result.extend(dict(r, teams=list(r["teams"])) for r in rows
                      if r["seen"] <= now < r["expires"] <= min(r["start"], r["seen"] + feed["stale_after_s"]))
    return result


def _number(v):
    return type(v) in (int, float) and -1e11 < v < 1e11 and math.isfinite(v)


def _text(v):
    return isinstance(v, str) and 0 < len(v) <= 160 and v == v.strip() and v.isprintable()


def _id(v):
    return isinstance(v, str) and _ID.fullmatch(v)


def _start(v):
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return d.timestamp() if d.tzinfo else None
    except (AttributeError, TypeError, ValueError, OverflowError, OSError):
        return None


def discover(doc):
    """Require one unambiguous, current id per exact known competition."""
    data = doc.get("data") if isinstance(doc, dict) else None
    raw = data.get("activeCompetitions") if isinstance(data, dict) else None
    if not isinstance(raw, list) or len(raw) > 2000:
        return {}
    rows = [r for r in raw if isinstance(r, dict) and _id(r.get("id")) and _id(r.get("sportId"))
            and all(_text(r.get(k)) for k in ("name", "code", "sportName"))]
    ids = Counter(r["id"] for r in raw if isinstance(r, dict) and _id(r.get("id")))
    names = Counter(r["name"] for r in raw if isinstance(r, dict) and _text(r.get("name")))
    by_key = {(r["name"], r["code"], r["sportName"]): r for r in rows if ids[r["id"]] == names[r["name"]] == 1}
    return {r["id"]: (sport, key[0], key[2], r["sportId"])
            for key, sport in COMPETITIONS.items() if (r := by_key.get(key))}


def _scope(m):
    text = " ".join(str(m.get(k, "")) for k in ("name", "resultingType", "period", "scope"))
    return (not _PARTIAL.search(re.sub("[_-]", " ", text)) and
            all(m.get(k) in (None, "", "full_game", "Full", "full") for k in ("scope", "period")))


def _index(rows, key):
    if not isinstance(rows, list) or len(rows) > 15000:
        raise ValueError("invalid list")
    out = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        k = tuple(r.get(k) for k in key)
        if all(_id(v) for v in k):
            out[k] = r if k not in out else {}  # an ambiguous id is never eligible
    return out


def _stats(sport, p):
    if sport in ("cbb", "cfb"):
        table = p["stats"]["nba" if sport == "cbb" else "nfl"]
        return {k: v[0] for k, v in table.items() if v[1] == "game"}
    return STATS[sport]


def parse(doc, event, competition, now, p):
    """Return raw pick'em prices on one verified fixture, no probability math."""
    import book_providers as bp
    fid, cid, start = event
    sport, label, family, sport_id = competition
    d = doc.get("data") if isinstance(doc, dict) else None
    if (not isinstance(d, dict) or d.get("id") != fid or d.get("competitionId") != cid
            or d.get("competitionName") != label or d.get("sportId") != sport_id or d.get("sportName") != family
            or d.get("status") != "Open" or d.get("isDisplayed") is not True
            or _start(d.get("advertisedStart")) != start or start <= now or d.get("isInPlay")):
        return []
    teams = d.get("teams")
    if not isinstance(teams, list) or len(teams) != 2:
        return []
    team_names = {t["id"]: t["name"] for t in teams if isinstance(t, dict) and _id(t.get("id"))
                  and _text(t.get("name")) and t.get("sportId", sport_id) == sport_id}
    if len(team_names) != 2 or len({n.casefold() for n in team_names.values()}) != 2:
        return []
    markets = _index(d.get("markets"), ("id",))
    prices = _index(d.get("prices"), ("marketId", "selectionId"))
    selections = _index(d.get("selections"), ("id",))
    props = d.get("playerProps")
    if not isinstance(props, list) or len(props) > 15000:
        return []
    groups = defaultdict(list)
    for r in props:
        if isinstance(r, dict) and _id(r.get("marketId")) and r.get("isDisplayed") is True:
            groups[r["marketId"]].append(r)
    stats = _stats(sport, p)
    by_player, identities = {}, defaultdict(set)
    for mid, rows in groups.items():
        m = markets.get((mid,), {})
        if (m.get("status") != "open" or m.get("isDfsAllowed") is not True or m.get("isDisplayed") is not True
                or not _scope(m) or len(rows) > 2):
            continue
        first = rows[0]
        pid, name = first.get("playerId"), first.get("playerName")
        team, team_id = first.get("teamName"), first.get("teamId")
        line = first.get("value")
        key = bp.dabble_stat_key(first.get("stats"))
        if (not _id(pid) or not _text(name) or not _number(line) or line < 0 or key not in stats
                or not _id(team_id) or team_names.get(team_id) != team
                or (sport == "tennis" and name.casefold() != team.casefold())):
            continue
        sides = {}
        for r in rows:
            side, sid = r.get("lineType"), r.get("selectionId")
            if (not _id(sid) or (sides and sid == first.get("selectionId")) or side not in ("under", "over")
                    or side in sides or r.get("isOptimal") is not True
                    or not _number(r.get("value")) or not _scope(r)
                    or any(r.get(k) != first.get(k) for k in ("playerId", "playerName", "teamId", "teamName", "value"))
                    or bp.dabble_stat_key(r.get("stats")) != key):
                break
            offer, selection = prices.get((mid, sid), {}), selections.get((sid,), {})
            price = offer.get("price")
            ok = (selection.get("isDisplayed") is True and _number(price) and price > 1
                  and all(item.get("status") in (None, "Open", "open", "active")
                          and not item.get("isSuspended") and item.get("isDisplayed") is not False
                          for item in (selection, offer, r)))
            sides[side] = price if ok else None
        else:
            if not any(sides.values()):
                continue
            stat = stats[key]
            identities[name.casefold()].add(pid)
            k = (pid, stat)
            row = dict(sport=sport, book="dabble", source_id=f"dabble:{fid}:{pid}:{stat}", player=name,
                       team=team, teams=tuple(team_names.values()), start=start, stat=stat, period="full_game",
                       line=line, kind="raw", over=sides.get("over"), under=sides.get("under"), seen=now,
                       expires=min(start, now + p["feed"]["stale_after_s"]))
            by_player[k] = row if k not in by_player else None
    return [r for r in by_player.values() if r and len(identities[r["player"].casefold()]) == 1]


def _list(doc, cid, now, feed):
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(data, list) or len(data) > 4000:
        raise ValueError("invalid fixture list")
    rows = []
    for d in data:
        if (not isinstance(d, dict) or not _id(d.get("id")) or d.get("status") != "Open"
                or d.get("isDisplayed") is False or d.get("competitionId", cid) != cid):
            continue
        start = _start(d.get("advertisedStart"))
        if start and now < start <= now + 3600 * feed["horizon_h"]:
            rows.append((d["id"], cid, start))
    return sorted(rows, key=lambda e: e[2])[:feed["max_fixtures_per_sport"]]


def _active(st, ids, lists, now, feed):
    """Nearest first within each sport; one game per sport before a second."""
    games = [e for cid, (at, comp, events) in lists.items() if ids.get(cid) == comp
             and 0 <= now - at <= feed["fixtures_refresh_s"] + 2 * feed["poll_s"]
             for e in events if e[2] > now and e[0] not in st["fixtures"]]
    counts = Counter(e[0] for e in games)
    by_sport = defaultdict(list)
    for e in sorted(games, key=lambda e: e[2]):
        if counts[e[0]] == 1:
            by_sport[ids[e[1]][0]].append(e)
    return [rows[i] for i in range(MAX_EVENTS) for rows in by_sport.values() if i < len(rows)][:MAX_EVENTS]


def _publish(st, ids, cache, live, room, now):
    rows = defaultdict(list)
    for e in live:
        if e not in cache:
            continue
        sport = ids[e[1]][0]
        fresh = [r for r in cache[e][2] if r["seen"] <= now < r["expires"]]
        fresh = fresh[:min(room, MAX_ROWS // len(SPORTS) - len(rows[sport]))]
        rows[sport].extend(fresh)
        room -= len(fresh)
    st["extra_rows"] = dict(rows)


def refresh(st, p, now, fetch, sleep, clock, deadline, free):
    """Called only after a successful primary poll. A refusal propagates
    immediately to the one shared provider hold, including across a restart.
    No alternate host, separate thread, caller-triggered fetch or retry."""
    import book_providers as bp
    ids = st.get("extra_competitions", {})
    feed = p["feed"]
    room = min(MAX_ROWS, feed["max_offers"] - len(st["offers"]))
    lists, cache = st.setdefault("extra_lists", {}), st.setdefault("extra_cache", {})
    # LRU by attempt (including failed reads). One unavailable league or
    # fixture must not prevent rotation through the other active leagues.
    attempts = st.setdefault("extra_attempts", {})
    for cid in list(lists):
        if ids.get(cid) != lists[cid][1]:
            del lists[cid]
    live = _active(st, ids, lists, now, feed)
    if not ids or room <= 0:
        cache.clear()
        st["extra_rows"] = {}
        return
    # At most one list and two details taken from the unused primary capacity.
    deadline = min(deadline, clock() + MAX_SECONDS)

    def spare():
        return free > 0 and clock() + feed["detail_gap_s"] + MAX_FETCH + 1 < deadline

    def get(path, phase, etag=None):
        nonlocal free
        sleep(feed["detail_gap_s"])
        if clock() + MAX_FETCH + 1 >= deadline:
            raise ValueError("budget consumed")
        free -= 1
        st["requests"] += 1
        st["read_phase"] = phase
        return fetch(feed["base_url"] + path, etag=etag, tries=1, timeout=min(MAX_FETCH, feed["timeout_s"]))

    try:
        cid = min(ids, key=lambda c: attempts.get(c, 0))
        if spare() and (cid not in attempts or now - attempts[cid] >= feed["fixtures_refresh_s"]):
            attempts[cid] = now
            _, raw, _ = get(feed["fixtures_path"].format(id=cid), "extra fixture list " + ids[cid][0])
            lists[cid] = now, ids[cid], _list(bp._board_json(raw), cid, now, feed)
            del raw
            live = _active(st, ids, lists, now, feed)
        for event in sorted(live, key=lambda e: (attempts.get(e, 0), e[2]))[:2]:
            if not spare():
                break
            fid, cid, start = event
            attempts[event] = now
            etag = cache[event][1] if event in cache else None
            status, raw, new_tag = get(feed["details_path"].format(id=fid), "extra fixture details " + ids[cid][0], etag)
            if status == 304 and etag:
                st["not_modified"] += 1
                rows = [dict(r, seen=now, expires=min(start, now + feed["stale_after_s"])) for r in cache[event][2]]
                new_tag = etag
            elif status == 200:
                cache.pop(event, None)
                rows = parse(bp._board_json(raw), event, ids[cid], now, p)
            else:
                raise ValueError("unexpected status")
            del raw
            cache[event] = now, new_tag, rows[:MAX_ROWS // len(SPORTS)]
        st["extra_status"] = "ok"
        st["read_phase"] = None
    except bp.FetchError as e:
        st["extra_status"] = "read failed"
        if isinstance(e, bp.BoardError) or e.status in bp.DABBLE_STOP or e.retry_after:
            raise
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        st["extra_status"] = "invalid answer"
    finally:
        st["extra_attempts"] = {k: at for k, at in attempts.items() if k in ids or k in live}
        for event in list(cache):
            if event not in live:
                del cache[event]
        _publish(st, ids, cache, live, max(0, room), now)
