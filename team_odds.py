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
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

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


def board_events(snap, record, *, selected=None):
    """{event id: ([team, team], start)} of a board snapshot: single two-team matches only (a combo of two matches has no one price)."""
    out = {}
    import team_turn
    known = record is index_record and team_turn.on()      # NBA / NFL keep each record as bytes, with its event's id beside it
    for x in ((snap or {}).get("index") or {}).values():
        if known and isinstance(x["rec"], bytes) and x.get("e") in out:
            continue                                       # one record per match is enough (12,230 were decoded for 16 matches)
        e = (record(x) or {}).get("event") or {}
        teams, eid = e.get("teams") or [], e.get("id")
        if eid and eid not in out and ":combo:" not in str(eid) and len(teams) == 2 and all(teams) and teams[0] != teams[1]:
            out[eid] = (list(teams), _ts(e.get("start_utc")))
            if selected is not None:
                selected[eid] = e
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
        import feedgate
        get = feedgate.wrap_get(_HTTP.get, "web", max_wait=5.0)   # feeds-noblock-1221: the web service's shared gamma gate
        rows = []
        for page in range(POLY_PAGES):
            res = get(POLY_URL, timeout=6, headers={"User-Agent": "prop-grader/1.0"}, params={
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


def _jl(v):
    try:
        v = json.loads(v) if isinstance(v, str) else v
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def winners(events, at):
    """Polymarket events -> winner games: an open listing that has not started, two teams, both sides quoted within 10 points. The same
    rule as the LoL worker's own file (lol/odds.py); the member app never imports lol (lol/tests/test_lol_isolation.py)."""
    seen = datetime.fromtimestamp(at, timezone.utc)
    out, ids = [], set()
    for e in events:
        if any(e.get(k) for k in ("closed", "live", "ended", "archived")):
            continue
        for m in e.get("markets") or []:
            if (m.get("sportsMarketType") != "moneyline" or m.get("closed") is not False or m.get("archived")
                    or m.get("acceptingOrders") is False or m.get("active") is False):
                continue
            start = _ts(re.sub(r"([+-]\d{2})$", r"\1:00", str(m.get("gameStartTime") or "").strip().replace(" ", "T", 1)))
            names, key = _jl(m.get("outcomes")), m.get("id")
            if not start or start <= seen or not key or key in ids or len(names) != 2 or names[0] == names[1]:
                continue
            if not all(isinstance(n, str) and n.strip() for n in names):
                continue
            try:
                bid, ask = float(m.get("bestBid") or 0), float(m.get("bestAsk") or 0)
            except (TypeError, ValueError):
                continue
            if not (0 < bid <= ask < 1 and ask - bid <= 0.10 + 1e-12):
                continue
            mid = (bid + ask) / 2
            ids.add(key)
            out.append({"id": str(key), "teams": names, "start": start.isoformat(), "seen_at": seen.isoformat(),
                        "quotes": [{"source": "Polymarket", "kind": "midpoint", "prices": [mid, 1 - mid]}]})
    return {"observed_at": seen.isoformat(), "games": sorted(out, key=lambda g: g["start"])}


LOL_GENERIC = {"team", "esports", "esport", "gaming", "e", "sports"}
LOL_ALIASES = Path(__file__).resolve().parent / "lol" / "team_aliases.json"
_LOL = {}


def _lol_keys(name):
    """(whole name, name without generic words), as lol/teams.py reads a team."""
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    words = re.sub(r"[^a-z0-9 ]+", " ", s).split()
    return re.sub(r"[^a-z0-9]", "", s), "".join([w for w in words if w not in LOL_GENERIC] or words)


def lol_same(a, b):
    """lol/teams.same_team: equal names, equal without generic words, or one group of lol/team_aliases.json (read as data)."""
    if not a or not b:
        return False
    if not _LOL:
        try:
            groups = json.loads(LOL_ALIASES.read_text(encoding="utf-8")).get("groups") or []
        except (OSError, ValueError):
            groups = []
        for i, names in enumerate(groups):
            for k in {k for n in names for k in _lol_keys(n) if k}:
                _LOL.setdefault(k, set()).add(i)
    (na, ca), (nb, cb) = _lol_keys(a), _lol_keys(b)
    if na == nb or (ca == cb and len(ca) >= 2):
        return True
    ids = lambda *ks: set().union(*(_LOL.get(k, set()) for k in ks))                                                    # noqa: E731
    return bool(ids(na, ca) & ids(nb, cb))


def poly_games(sport, now, hit=None):
    """The read as winner games. A best-of-2 can end level, so its price is not a win chance."""
    at, rows = hit or poly_read(sport, now)
    events = []
    for m in rows:
        e = (m.get("events") or [{}])[0]
        series = POLY[sport][1]
        if (series and e.get("seriesSlug") != series) or "(BO2)" in str(m.get("question")):
            continue
        events.append({k: e.get(k) for k in ("closed", "live", "ended", "archived")} | {"markets": [m]})
    return winners(events, at)


def price_key(sport):
    return ("moneylines",) if sport == "cs2" else ("winner_games", sport)


def price_body(srv, sport):
    """(status, body) of the shared match prices of a sport that is not read from Polymarket's list."""
    if sport == "cs2":
        return srv.shared(("moneylines",), lambda: (200, json.dumps(srv.moneylines_payload(), default=str).encode()), ttl=srv.ML_TTL)
    import workspace_game_books
    return workspace_game_books.moneylines(srv, sport)


def encode(doc):
    return json.dumps(doc, separators=(",", ":")).encode()


def payload(srv, sport, snap, record, now=None, *, prices=None, events=None):
    """prices: what poly_read / price_body gave, when the caller has it already (team_turn.py); events: the board's own matches."""
    now = now or datetime.now(timezone.utc)
    events = events_of(sport, snap, record) if events is None else events
    if not events:
        return {"sport": sport, "events": {}}
    norm = srv._norm_team()
    if sport in POLY:
        return {"sport": sport, "events": games(sport, events, poly_games(sport, now, prices), fits(sport, norm), now, board_names(snap))}
    st, body = prices or price_body(srv, sport)
    if st != 200:
        raise RuntimeError("team prices unavailable")
    doc = json.loads(body)
    if sport == "cs2":
        return {"sport": sport, "events": cs2(events, doc, norm, now)}
    if sport == "lol":
        def fit(names, listed):
            return 2 * any(lol_same(n, listed) for n in names)
    else:
        fit = fits(sport, norm)
    return {"sport": sport, "events": games(sport, events, doc, fit, now, (snap or {}).get("spellings"))}


# A cold CS2 card need not queue behind three full slates if both its inputs
# already exist. One bounded local join, with its own memory admission. Never
# call snapshot(), shared(), moneylines_payload() or a provider from here.
_LOCAL_CS2 = threading.Lock()
_LOCAL_MB = 32
_MAX_PRICES = 512 * 1024


def _local_cs2(srv, record):
    import membudget
    import workspace_api as api
    if record is not api.record_of or not _LOCAL_CS2.acquire(blocking=False):
        return None
    try:
        ua = api.units_all.key()
        board, prices = ("ws_board", ua), ("moneylines",)
        snap = api._SNAP.copy()
        if snap.get("ua") != ua or not 0 < len(snap["index"]) <= 512:
            return None

        def current():
            with srv._RG:
                b, m = srv._RESULTS.get(board), srv._RESULTS.get(prices)
            now = time.time()
            for hit, ttl in ((b, srv.BOARD_TTL), (m, srv.ML_TTL)):
                if not hit or hit[1] != 200 or not hit[0] <= now < min(hit[3], hit[0] + ttl):
                    return None
            if (b[2] is snap["body"] is api._SNAP["body"] and api._SNAP["index"] is snap["index"] and
                    snap["gen"] == api._SNAP["gen"] and
                    0 <= now - snap["at"] < srv.BOARD_TTL and
                    isinstance(m[2], bytes) and 0 < len(m[2]) <= _MAX_PRICES):
                return m[2]

        raw = current()
        if raw is None:
            return None
        with membudget.optional_turn(_LOCAL_MB) as admitted:
            if not admitted:
                return None
            doc = json.loads(raw)
            now = datetime.now(timezone.utc)
            if not isinstance(doc.get("matches"), list) or not 0 <= (now - _ts(doc["at"])).total_seconds() < srv.ML_TTL:
                return None

            def event(x):
                # The three fields consumed from record_of; no alias or grade lookups.
                return {"event": {"id": api.event_id(x)[0], "teams": api._teams(x), "start_utc": x.get("start")}}

            rows = cs2(board_events(snap, event), doc, srv._norm_team(), now)
            body = json.dumps({"sport": "cs2", "events": rows}, separators=(",", ":")).encode()
            if current() is raw and api.units_all.key() == ua:
                return 200, body
    except Exception:
        return None  # no usable local pair; the normal guarded loader decides
    finally:
        _LOCAL_CS2.release()


def index_record(x):
    return x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])


def _local_games(srv, sport):
    """One small join across CS2, NBA, NFL, soccer and tennis. No fetch, stale window or second parsed board."""
    import board_handoff
    import membudget
    import smoke_ns
    import workspace_api as api
    if smoke_ns.active() or not _LOCAL_CS2.acquire(False):
        return None
    try:
        adapter = api._adapter(sport)
        compact = sport in ("nba", "nfl")
        ttl = adapter.BOARD_TTL if compact else 20
        snap = adapter._SNAP.get(sport)
        board = board_handoff.primary_key(sport)
        prices = ("winner_games", sport)
        if not snap or not 0 < len(snap["index"]) <= 16000:
            return None
        index, published, generation = snap["index"], snap["body"], snap.get("gen")

        def current():
            now = time.time()
            if (adapter._SNAP.get(sport) is not snap or snap.get("ua") != api.units_all.key()
                    or snap["index"] is not index or snap["body"] is not published or snap.get("gen") != generation
                    or not 0 <= now - snap["at"] < ttl
                    or any(snap.get(k) is not None and snap[k] <= now for k in ("price_due", "exchange_due"))):
                return None
            with srv._RG:
                if any(k in srv._INFLIGHT or ("!fail", k) in srv._RESULTS for k in (board, prices)):
                    return None
                b, m = srv._RESULTS.get(board), srv._RESULTS.get(prices)
            for hit, age in ((b, ttl), (m, 30)):
                if not hit or hit[1] != 200 or not hit[0] <= now < min(hit[3], hit[0] + age):
                    return None
            if (b[2] is snap["body"] and isinstance(b[2], bytes) and b[2]
                    and isinstance(m[2], bytes) and 0 < len(m[2]) <= _MAX_PRICES):
                return m

        hit = current()
        if hit is None:
            return None
        with membudget.optional_turn(_LOCAL_MB) as admitted:
            if not admitted:
                return None
            doc = json.loads(hit[2])
            if (doc.get("league") != sport or doc.get("pending") or not isinstance(doc.get("games"), list)
                    or not 0 < len(doc["games"]) <= 384):
                return None
            # NBA and NFL store each full record as bytes. The compact e is the
            # record's own event id. Stop after the first valid pair per event.
            selected = {}
            decoded = 0

            def first(x):
                nonlocal decoded
                eid = x["e"] if compact else x["rec"]["event"]["id"]
                if eid in selected or ":combo:" in eid:
                    return None
                if compact:
                    decoded += 1
                    if decoded > 96 or len(x["rec"]) > 32768:
                        raise ValueError("large event set")
                rec = index_record(x)
                if len(selected) >= 96 or rec["sport"] != sport or rec["event"]["id"] != eid:
                    raise ValueError("unsupported event")
                return rec

            events = board_events(snap, first, selected=selected)
            if len(events) * len(doc["games"]) > 4096:
                return None
            now = datetime.now(timezone.utc)
            rows = games(sport, events, doc, fits(sport, srv._norm_team()), now, snap.get("spellings"))
            if not rows:
                return None
            body = json.dumps({"sport": sport, "events": rows}, separators=(",", ":")).encode()
            now = datetime.now(timezone.utc)
            for eid, quote in rows.items():
                event = selected[eid]
                if (event.get("status") != "scheduled" or _ts(event["start_utc"]) <= now
                        or (event.get("lock_utc") and _ts(event["lock_utc"]) <= now)
                        or not _ts(quote["seen_at"]) <= now < _ts(quote["expires_at"])):
                    return None
            if current() is hit:
                return 200, body
    except Exception:
        return None  # The ordinary guarded loader owns every miss.
    finally:
        _LOCAL_CS2.release()


def _published_inputs(srv, sport):
    """Change detector only. Never hold either body through the capacity wait."""
    import board_handoff
    import smoke_ns
    if smoke_ns.active():
        return None
    try:
        keys = board_handoff.primary_key(sport), ("winner_games", sport)
        with srv._RG:
            return tuple((id(srv._RESULTS.get(k)), k in srv._INFLIGHT) for k in keys)
    except (AttributeError, TypeError):
        return None


def _trim(body, now):
    """g10-0101: (the last good answer without the games past their own end, when the next one ends), or None."""
    doc = json.loads(body)
    ends = {eid: _ts(q["expires_at"]).timestamp() for eid, q in doc["events"].items()}
    doc["events"] = {eid: q for eid, q in doc["events"].items() if ends[eid] > now}
    if not doc["events"]:
        return None
    return encode(doc), min(ends[eid] for eid in doc["events"])


def _hard_until(body, now):
    """Strict validity ceiling of a team_odds JSON body: never past any event's expires_at
    (which already bounds start_utc, lock_utc and price age) and capped at +300 s."""
    try:
        events = (json.loads(body) or {}).get("events")
    except Exception:
        return None
    if not isinstance(events, dict):
        return None
    if not events:
        return now + TTL + 90.0
    import tab_trim
    end = first = now + 300.0
    for quote in events.values():
        if not isinstance(quote, dict):
            return None
        exp = _ts(quote.get("expires_at"))
        if exp is None:
            return None
        first = min(first, exp.timestamp())
    if tab_trim.on():
        return end, None, _trim, first
    return first if first > now else None


# A team price is secondary to the player card. One cold read belongs to the
# sport, never to a particular viewer or connection. All board/price checks,
# freshness clocks, admission and provider backoff stay with shared().
_CARD_LOCK = threading.Lock()
_CARD_RUNS = {}
_CARD_WAIT_S = 0.45


def _finish_card(key, run, srv, sport, snapshot, record):
    try:
        run.answer = shared(srv, sport, snapshot, record)
    except Exception:
        pass                                # the original 503, never an empty price list
    finally:
        with _CARD_LOCK:
            _CARD_RUNS.pop(key, None)
            run.set()


def for_card(srv, sport, snapshot, record, prefer):
    """A capable card can release the connection and check back while a real read finishes.
    Old clients and controlled test sessions keep the synchronous contract.
    A completed run is never itself a cache. A new caller rechecks the shared clocks.
    """
    import smoke_ns
    if (prefer != "respond-async" or sport not in SPORTS or smoke_ns.active()
            or not hasattr(srv, "_RG") or os.getenv("SCOUT_CARD_PRICES_0102", "1") != "1"):
        return shared(srv, sport, snapshot, record)
    cache_key = ("ws_team_odds", sport)
    with srv._RG:
        hit = srv._RESULTS.get(cache_key)
    if hit and hit[1] == 200 and 0 <= time.time() - hit[0] < TTL:
        return 200, hit[2]                  # exactly the hot path of server.shared
    key = (id(srv), sport)
    with _CARD_LOCK:
        run = _CARD_RUNS.get(key)
        start = run is None
        if start:
            run = _CARD_RUNS[key] = threading.Event()
            run.answer = (503, b'{"error":"team_odds_unavailable"}')
            try:
                threading.Thread(target=_finish_card, args=(key, run, srv, sport, snapshot, record),
                                 name="card-odds-" + sport, daemon=True).start()
            except RuntimeError:
                _CARD_RUNS.pop(key, None)
                return run.answer
    if run.wait(_CARD_WAIT_S if start else 0):
        return run.answer
    # A member may still have a valid price while the replacement is pending.
    # Use only the current cache entry, with its original expiry and withdrawals.
    if hasattr(srv, "_fallback_body"):
        with srv._RG:
            entry = srv._RESULTS.get(cache_key)
        good = srv._fallback_body(entry, time.time())
        if good is not None:
            return 200, good
    if run.is_set():
        return run.answer
    return 202, encode({"sport": sport, "warming": True})


def shared(srv, sport, snapshot, record):
    """(status, body): one build per sport per TTL however many cards are open. A failed read is a 503 the card ignores."""
    import team_turn
    small = team_turn.on()

    def compute():
        try:
            return 200, encode(payload(srv, sport, snapshot(), record, prices=team_turn.prices_for(srv, sport) if small else None))
        except Exception:
            return 503, b'{"error":"team_odds_unavailable"}'
    if sport == "cs2":
        compute.local_cs2 = lambda: _local_cs2(srv, record)
    elif sport in ("soccer", "tennis", "nba", "nfl") and record is index_record:
        compute.local_games = lambda: _local_games(srv, sport)
        compute.published_inputs = lambda: _published_inputs(srv, sport)
    if small and team_turn.own_reader(sport, record):
        near = getattr(compute, "local_cs2", None) or getattr(compute, "local_games", None)     # not through compute itself: that is a ring
        compute.small_turn = lambda: team_turn.Job(srv, sport, snapshot, record, near)
    try:                                   # a slow read never parks a crowd of cards: they ask again a minute later
        kw = {"hard_until": _hard_until} if getattr(srv, "tab_last_good_on", lambda: False)() else {}
        return srv.shared(("ws_team_odds", sport), compute, ttl=TTL, wait=8, stale=90, **kw)
    except Exception:
        return 503, b'{"error":"team_odds_unavailable"}'
