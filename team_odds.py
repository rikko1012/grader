"""to-1 (owner 2026-12-16: "Add team odds here too on player cards"): each match's team prices for the player card's match banner.

Display only: no grade, chance, stake, projection or side reads this. Nothing is requested from a book or an exchange here: every
price comes from the answers the Moneylines page already shares (server.moneylines_payload, workspace_game_books). One small body per
sport, {board event id: prices}, shared by every member.

A price is left out, never guessed, when:
- the match is not tied to the board's own event (CS2: the canonical hltv: id; NBA / NFL: the exact ESPN event id; soccer / tennis:
  both exact names - a club with or without its "FC" - and the start; LoL: both teams by identity and the start) or two listings fit the same event;
- the two teams cannot be placed by name, or (CS2) a draw is possible;
- it is older than its limit, or the match has started. `expires_at` lets an open card drop a price by itself.
SCOUT_TEAM_ODDS=0 turns it off (the route is then the unknown route and the card shows no odds)."""
import json
import os
from datetime import datetime, timedelta, timezone

SPORTS = ("cs2", "lol", "nba", "nfl", "soccer", "tennis")
TTL = 30
EXCHANGE_MAX_S = 180                       # the Moneylines page's own limits (web/v3/views.js EX_MAX_AGE_S, LIMIT_S)
LIMIT_S = {"lol": 600, "soccer": 300, "tennis": 300}
GAME_NEAR_S, GAME_FAR_S = 75 * 60, 6 * 3600   # NBA / NFL: read hourly near a game, a few times a day before; the card prints the age
SAME_START_S = {"lol": 3 * 3600, "soccer": 3 * 3600, "tennis": 12 * 3600}
# a club's legal-form words, which one feed prints and the other drops ("Arsenal FC" / "Arsenal"). Used only when BOTH teams and the start
# fit, and never for a word that names another side (Women, U21, B, II stay)
CLUB_FORM = {"fc", "afc", "cf", "sc", "ssc", "bc", "ac", "rc", "cd", "sv", "1907"}
EXCHANGE = {"polymarket": "Polymarket", "kalshi": "Kalshi"}


def on():
    return os.environ.get("SCOUT_TEAM_ODDS", "1").strip().lower() not in ("0", "false", "off", "no")


def _ts(s):
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def club(name, norm):
    words = str(name or "").split()
    return norm(" ".join(w for w in words if w.strip(".").lower() not in CLUB_FORM)) or norm(name)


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
    out = {"teams": teams, "prices": prices, "kind": kind, "source": source, "seen_at": _iso(seen),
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


def games(sport, events, doc, same, now):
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
            hits, limit = [], LIMIT_S[sport]
            for eid, (teams, st) in events.items():
                if st is None or abs((st - start).total_seconds()) > SAME_START_S[sport]:
                    continue
                straight = same(teams[0], names[0]) and same(teams[1], names[1])
                crossed = same(teams[0], names[1]) and same(teams[1], names[0])
                if straight != crossed:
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


def payload(srv, sport, snap, record, now=None):
    now = now or datetime.now(timezone.utc)
    events = events_of(sport, snap, record)
    if not events:
        return {"sport": sport, "events": {}}
    norm = srv._norm_team()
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
        from lol.teams import same_team as same
    else:
        key = (lambda x: club(x, norm)) if sport == "soccer" else norm

        def same(a, b):
            return bool(key(a)) and key(a) == key(b)
    return {"sport": sport, "events": games(sport, events, doc, same, now)}


def shared(srv, sport, snapshot, record):
    """(status, body): one build per sport per TTL however many cards are open. A failed read is a 503 the card ignores."""
    def compute():
        try:
            return 200, json.dumps(payload(srv, sport, snapshot(), record), separators=(",", ":")).encode()
        except Exception:
            return 503, b'{"error":"team_odds_unavailable"}'
    return srv.shared(("ws_team_odds", sport), compute, ttl=TTL)
