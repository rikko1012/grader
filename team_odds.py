"""to-1 (owner 2026-12-16: "Add team odds here too on player cards"): each match's team prices for the player card's match banner.

Display only: no grade, chance, stake, projection or side reads this. One small body per sport, {board event id: prices}, shared by
every member. CS2, LoL, NBA, NFL, soccer and tennis prices come from the answers the Moneylines page already shares
(server.moneylines_payload, workspace_game_books) with no request of their own. The sports that page does not carry (POLY) read
Polymarket's public match-winner list, the feed CS2 and LoL already use: at most one small read per sport per two minutes, and only
while somebody has a card of that sport open.

A price is left out, never guessed, when:
- the match is not tied to the board's own event (CS2: the canonical hltv: id; NBA / NFL: the exact ESPN event id; LoL: both teams
  by identity and the start; every other sport: both teams by name and the start, see `fits`) or two listings fit the same event;
- the two teams cannot be placed by name, or (CS2) a draw is possible;
- it is older than its limit, or the match has started. `expires_at` lets an open card drop a price by itself.
SCOUT_TEAM_ODDS=0 turns it off (the route is then the unknown route and the card shows no odds)."""
import json
import os
from datetime import datetime, timedelta, timezone

# Polymarket's tag of each sport's matches (GET /sports, read 2026-12-16) and, where one tag holds two competitions, the series wanted
POLY = {"dota": (102366, None), "valorant": (101672, None), "cod": (100230, None), "nhl": (899, None), "cbb": (102114, "ncaa-cbb"),
        "cfb": (100351, None), "mlb": (100381, None), "wnba": (100254, None)}
POLY_URL = "https://gamma-api.polymarket.com/markets"
POLY_EVERY_S, POLY_LIMIT_S, POLY_PAGES, POLY_DAYS = 120, 600, 3, 4
SPORTS = ("cs2", "lol", "nba", "nfl", "soccer", "tennis") + tuple(POLY)
COLLEGE = ("cbb", "cfb")
ESPORTS = ("dota", "valorant", "cod")
TTL = 30
EXCHANGE_MAX_S = 180                       # the Moneylines page's own limits (web/v3/views.js EX_MAX_AGE_S, LIMIT_S)
LIMIT_S = {"lol": 600, "soccer": 300, "tennis": 300}
GAME_NEAR_S, GAME_FAR_S = 75 * 60, 6 * 3600   # NBA / NFL: read hourly near a game, a few times a day before; the card prints the age
SAME_START_S = {"lol": 3 * 3600, "soccer": 3 * 3600, "tennis": 12 * 3600, "dota": 3 * 3600, "valorant": 3 * 3600, "cod": 3 * 3600}
START_S = 3600                              # the other sports: a listed kick-off moves by minutes, a team's next game is a day away
KICKOFF_S = 300                            # one team's exact name at the same kick-off: the other side may be spelled differently
COMMON = {"team", "esports", "gaming", "club", "state", "united", "city", "university", "real", "sporting", "athletic", "town",
          "county", "north", "south", "east", "west", "northern", "southern", "eastern", "western", "central"}
# a club's legal-form words, which one feed prints and the other drops ("Arsenal FC" / "Arsenal"). Used only when BOTH teams and the start
# fit, and never for a word that names another side (Women, U21, B, II stay)
CLUB_FORM = {"fc", "afc", "cf", "cfc", "sc", "ssc", "bc", "ac", "acf", "rc", "cd", "ca", "as", "ss", "us", "ud", "sv", "fsv", "calcio", "1", "07",
             "1907"}
EXCHANGE = {"polymarket": "Polymarket", "kalshi": "Kalshi"}


def on():
    return os.environ.get("SCOUT_TEAM_ODDS", "1").strip().lower() not in ("0", "false", "off", "no")


def _ts(s):
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def club(name, norm, form=None):
    words = str(name or "").split()
    return norm(" ".join(w for w in words if w.strip(".").lower() not in (form or CLUB_FORM))) or norm(name)


def _iso(d):
    return d.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _prob(v):
    return v if type(v) in (int, float) and 0 < v < 1 else None


_EVENTS = {}                               # sport -> (board build, its events): a board is read once per build, not once per body


def events_of(sport, snap, record):
    key = None if not snap else (snap.get("gen"), snap.get("at"), len(snap.get("body") or b""), len(snap.get("index") or ()))
    hit = _EVENTS.get(sport)
    if key and any(key[:2]) and hit and hit[0] == key:
        return hit[1]
    out = board_events(snap, record)
    _EVENTS[sport] = (key, out)
    return out


# words that name another side of the same club or brand: never matched to the first team by a shared word
ORG_FORM = {"team", "esports", "esport", "gaming"}      # the same for an esports team ("YFP Gaming" / "YFP")
OTHER_SIDE = {"w", "women", "ladies", "fem", "femenino", "b", "ii", "youth", "academy", "junior", "juniors", "reserves", "u17", "u18",
              "u19", "u20", "u21", "u23"}


def names_of(x):
    """{team as the board prints it: its other names on the same row} (the newer boards print codes: 'NYR', team_name 'Rangers')."""
    o = ((x.get("row") or {}) if isinstance(x, dict) else {}).get("offer") or {}
    return {o.get(k): o.get(k + "_name") for k in ("team", "opponent") if o.get(k) and o.get(k + "_name")}


def board_names(snap):
    """{event id: {team: every name the board gives it}}: an app's own copy of a match shares the names of the same two codes at the
    same start."""
    seen, pool = {}, {}
    for x in ((snap or {}).get("index") or {}).values():
        rec = x.get("rec") if isinstance(x, dict) and x.get("row") else None
        e = rec.get("event") or {} if isinstance(rec, dict) else {}
        if e.get("id"):
            known = seen[e["id"]] = pool.setdefault((frozenset(e.get("teams") or ()), e.get("start_utc")), {})
            for t, n in names_of(x).items():
                known.setdefault(t, set()).add(n)
    return seen


def fits(sport, norm):
    """-> f(board names, listing name) = 2 the same team, 1 a shared distinctive word, 0 neither. A match is the same one when both
    teams are 2 near the start, or one is 2 and the other 1 at the same kick-off (a team plays one match at a time)."""
    key = ((lambda x: club(x, norm)) if sport == "soccer" else (lambda x: club(x, norm, ORG_FORM)) if sport in ESPORTS else norm)
    words = lambda x: {w for w in (norm(p) for p in str(x).replace("-", " ").split()) if len(w) >= 4 and w not in COMMON}   # noqa: E731

    def f(names, listed):
        want = key(listed)
        if want and any(key(n) == want for n in names):
            return 2
        if sport in COLLEGE:                          # 'Fresno State' is the school of 'Fresno State Bulldogs'
            school = [norm(w) for w in str(listed).split()]
            for n in names:
                full = [norm(w) for w in str(n).split()]
                if school and len(full) - len(school) in (1, 2) and full[:len(school)] == school:
                    return 2
        other = lambda x: {w for w in (norm(p) for p in str(x).split()) if w in OTHER_SIDE}                                 # noqa: E731
        return int(any(words(n) & words(listed) and other(n) == other(listed) for n in names))
    return f


def same_match(fit, a, b, x, y, gap, limit):
    """False: board teams (a, b) are the listing's (x, y); True: crossed; None: not this match, or it cannot be told."""
    def ok(p, q):
        return (p == q == 2 and gap <= limit) or (p + q == 3 and gap <= KICKOFF_S)
    straight, crossed = ok(fit(a, x), fit(b, y)), ok(fit(a, y), fit(b, x))
    return None if straight == crossed else crossed


def board_events(snap, record):
    """{event id: ([team, team], start)} of a board snapshot: single two-team matches only (a combo of two matches has no one price)."""
    out = {}
    for x in ((snap or {}).get("index") or {}).values():
        e = (record(x) or {}).get("event") or {}
        teams, eid = e.get("teams") or [], e.get("id")
        if eid and eid not in out and ":combo:" not in str(eid) and len(teams) == 2 and all(teams) and teams[0] != teams[1]:
            out[eid] = (list(teams), _ts(e.get("start_utc")))
    return out


def _entry(teams, prices, kind, source, seen, expires, start, now, draw=None):
    if expires <= now or (start and start <= now):
        return None
    out = {"teams": teams, "prices": [round(v, 4) for v in prices], "kind": kind, "source": source, "seen_at": _iso(seen),
           "expires_at": _iso(min(expires, start) if start else expires)}
    if draw is not None:
        out["draw"] = draw
    return out


def _flip(teams, a, b, norm):
    """False: the listing's a / b are the board's teams in order; True: the other way round; None: cannot be placed. The event is
    already the same one by id, so one exact name places both - unless the names contradict each other."""
    na, nb, ta, tb = norm(a), norm(b), norm(teams[0]), norm(teams[1])
    straight, crossed = (na == ta) + (nb == tb), (na == tb) + (nb == ta)
    return None if straight == crossed else crossed > straight


def cs2(events, doc, norm, now):
    """Thunderpick's bookmaker odds first, else the exchange the Moneylines page reads its baseline from, else the other one."""
    at, out = _ts(doc.get("at")), {}
    for m in doc.get("matches") or []:
        ev = events.get(m.get("match_id"))
        if not ev or m.get("started") or m.get("tie_possible"):
            continue
        teams, start = ev
        names = m.get("teams") or {}
        flip = _flip(teams, names.get("a"), names.get("b"), norm)
        if flip is None:
            continue
        start = _ts(m.get("start")) or start
        t, e = m.get("thunderpick") or {}, None
        oa, ob = t.get("odds_a"), t.get("odds_b")
        seen = max((d for d in (_ts(t.get("retrieved_at")), _ts(t.get("event_last_observed"))) if d), default=None)
        if t.get("eligible") and seen and all(type(v) in (int, float) and v > 1 for v in (oa, ob)):
            e = _entry(teams, [ob, oa] if flip else [oa, ob], "decimal", "Thunderpick", seen,
                       seen + timedelta(seconds=t.get("max_age_s") or 180), start, now)
        first = (m.get("baseline") or {}).get("platform")
        for p in sorted(EXCHANGE, key=lambda p: (p != first, p != "polymarket")):
            b, age = (m.get("platforms") or {}).get(p) or {}, ((doc.get("sources") or {}).get(p) or {}).get("age_s")
            if e or not b.get("usable") or at is None or type(age) not in (int, float):
                continue
            turned = _flip([names.get("a"), names.get("b")], b.get("team_a_name"), b.get("team_b_name"), norm)
            pa = _prob(b.get("prob_a"))
            pb = _prob(b.get("prob_b_yes")) if p == "kalshi" else (None if pa is None else round(1 - pa, 4))   # Kalshi: each team's own contract
            if turned is None or pa is None or pb is None:
                continue
            seen = at - timedelta(seconds=age)
            e = _entry(teams, [pb, pa] if turned != flip else [pa, pb], "chance", EXCHANGE[p], seen,
                       seen + timedelta(seconds=EXCHANGE_MAX_S), start, now)
        if e:
            out[m["match_id"]] = e
    return out


def _quote(quotes, n):
    ok = [q for q in quotes or [] if len(q.get("prices") or []) == n and all(type(v) in (int, float) for v in q["prices"])]
    return min(ok, key=lambda q: (q["source"] != "DraftKings", q["source"])) if ok else None


def games(sport, events, doc, fit, now, more=None):
    out, seen_twice = {}, set()
    for g in doc.get("games") or []:
        names, start = g.get("teams") or [], _ts(g.get("start"))
        q = _quote(g.get("quotes"), len(names))
        seen = _ts((q or {}).get("seen_at") or g.get("seen_at"))
        if not q or not seen or not start:
            continue
        draw = None
        prices = list(q["prices"])
        if len(names) == 3:                       # soccer: [home, Draw, away]
            draw, names, prices = prices[1], [names[0], names[2]], [prices[0], prices[2]]
        if len(names) != 2:
            continue
        if sport in ("nba", "nfl"):
            eid = f"{sport}:{g.get('id')}"          # both feeds carry ESPN's own event id, and both list [away, home]
            hits = [(eid, False)] if eid in events else []
            limit = GAME_NEAR_S if (start - now).total_seconds() < 86400 else GAME_FAR_S
        else:
            hits, limit = [], LIMIT_S.get(sport, POLY_LIMIT_S)
            for eid, (teams, st) in events.items():
                gap, near = abs((st - start).total_seconds()) if st else None, SAME_START_S.get(sport, START_S)
                if gap is None or gap > near:
                    continue
                known = (more or {}).get(eid) or {}
                a, b = ({t, *known.get(t, ())} for t in teams)
                crossed = same_match(fit, a, b, names[0], names[1], gap, near)
                if crossed is not None:
                    hits.append((eid, crossed))
        kind = "chance" if q.get("kind") == "midpoint" else "american"
        for eid, crossed in hits:
            if eid in out or eid in seen_twice:     # two listings fit one event: neither is shown
                out.pop(eid, None)
                seen_twice.add(eid)
                continue
            e = _entry(events[eid][0], prices[::-1] if crossed else prices, kind, q["source"], seen,
                       seen + timedelta(seconds=limit), start, now, draw)
            if e:
                out[eid] = e
    return out


_POLY = {}                                 # sport -> (read at, its markets)
_HTTP = None


def poly_read(sport, now):
    """Polymarket's open match-winner markets of one sport, soonest first. A failed read keeps the last list: every price in it still
    leaves at its own limit."""
    global _HTTP
    import requests
    t, hit = now.timestamp(), _POLY.get(sport)
    if hit and 0 <= t - hit[0] < POLY_EVERY_S:
        return hit
    tag, _ = POLY[sport]
    try:
        _HTTP = _HTTP or requests.Session()
        rows = []
        for page in range(POLY_PAGES):
            res = _HTTP.get(POLY_URL, timeout=6, headers={"User-Agent": "prop-grader/1.0"}, params={
                "tag_id": tag, "sports_market_types": "moneyline", "closed": "false", "limit": 100, "offset": 100 * page,
                "game_start_time_min": _iso(now), "order": "gameStartTime", "ascending": "true"})
            res.raise_for_status()
            got = res.json()
            rows += [{k: m.get(k) for k in POLY_KEYS} for m in got]
            last = _ts(str((got[-1] if got else {}).get("gameStartTime") or "").replace(" ", "T").replace("+00", "+00:00"))
            if len(got) < 100 or (last and last > now + timedelta(days=POLY_DAYS)):
                break
        hit = _POLY[sport] = (t, rows)
    except Exception:
        if hit is None:
            raise
    return hit


POLY_KEYS = ("id", "question", "outcomes", "gameStartTime", "bestBid", "bestAsk", "active", "acceptingOrders", "closed", "archived",
             "sportsMarketType", "events")


def poly_games(sport, now):
    """The read as winner games (lol.odds.series_winners: an open listing, two teams, both sides quoted within 10 points). A best-of-2
    can end level, so its price is not a win chance."""
    from lol.odds import series_winners
    at, rows = poly_read(sport, now)
    events = []
    for m in rows:
        e = (m.get("events") or [{}])[0]
        series = POLY[sport][1]
        if (series and e.get("seriesSlug") != series) or "(BO2)" in str(m.get("question")):
            continue
        events.append({k: e.get(k) for k in ("closed", "live", "ended", "archived")} | {"markets": [m]})
    return series_winners(events, at)


def payload(srv, sport, snap, record, now=None):
    now = now or datetime.now(timezone.utc)
    events = events_of(sport, snap, record)
    if not events:
        return {"sport": sport, "events": {}}
    norm = srv._norm_team()
    if sport in POLY:
        return {"sport": sport, "events": games(sport, events, poly_games(sport, now), fits(sport, norm), now, board_names(snap))}
    if sport == "cs2":
        st, body = srv.shared(("moneylines",), lambda: (200, json.dumps(srv.moneylines_payload(), default=str).encode()), ttl=srv.ML_TTL)
    else:
        import workspace_game_books
        st, body = workspace_game_books.moneylines(srv, sport)
    if st != 200:
        raise RuntimeError("team prices unavailable")
    doc = json.loads(body)
    if sport == "cs2":
        return {"sport": sport, "events": cs2(events, doc, norm, now)}
    if sport == "lol":
        from lol.teams import same_team

        def fit(names, listed):
            return 2 * any(same_team(n, listed) for n in names)
    else:
        fit = fits(sport, norm)
    return {"sport": sport, "events": games(sport, events, doc, fit, now)}


def shared(srv, sport, snapshot, record):
    """(status, body): one build per sport per TTL however many cards are open. A failed read is a 503 the card ignores."""
    def compute():
        try:
            return 200, json.dumps(payload(srv, sport, snapshot(), record), separators=(",", ":")).encode()
        except Exception:
            return 503, b'{"error":"team_odds_unavailable"}'
    try:                                   # a slow read never parks a crowd of cards: they ask again a minute later
        return srv.shared(("ws_team_odds", sport), compute, ttl=TTL, wait=8, stale=90)
    except Exception:
        return 503, b'{"error":"team_odds_unavailable"}'
