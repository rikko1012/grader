"""research-1220 routes (members only; workspace_api.handle delegates here while RESEARCH_TABS_1220 is on - off, every route below
is the unknown-route answer). Contracts: cs2_scout_ops/logs/upgrade_1220/research_api.md.

  GET research?sport=&book=&id=&tab=gamelog|role|defense|form|similar|odds|matchup|maps
  GET research-split?sport=&book=&id=&line=&<filters: research_core.parse_filters>
  GET defense-rankings?sport=&stat=

The player is always the board row's own (book + id of a current board row, never a name from the request), like player-series.
Every answer is one shared computation per row / tab (srv.shared, bounded) over the sport module's own cached reads; a failed read
is a 503 with Retry-After, never data. Display / research only: no grade, chance, stake or log is written or changed."""
import json
import threading

import research_core as rc

TABS = ("gamelog", "role", "defense", "form", "similar", "odds", "matchup", "maps")
TAB_TTL = 90
SPLIT_TTL = 120
RANK_TTL = 300
SPLIT_PER_MIN = 120                    # one member's split requests a minute (each is CPU only, but a slider can fire fast)
_SPLIT_HITS = {}
_ODDS = {"body": None, "doc": None, "lock": threading.Lock()}


def on():
    return rc.on()


def _bytes(doc):
    return json.dumps(doc, separators=(",", ":"), default=str, allow_nan=False).encode()


def _unavailable(h, why="research_unavailable"):
    return h.send(503, {"error": why}, headers={"Retry-After": "5"})


def _send(h, srv, key, compute, ttl):
    import research_cache as cache
    try:
        st, body = srv.shared(key, compute, ttl=ttl, wait=20)
    except (cache.Unavailable, cache.Busy):
        return _unavailable(h)
    except Exception as e:                           # noqa: BLE001 - SharedWaitTimeout, a failed read: retry, never data
        if type(e).__name__ in ("SharedWaitTimeout", "Unavailable", "Busy"):
            return _unavailable(h)
        raise
    if st == 503:
        return h.send(st, body, headers={"Retry-After": "5"})
    return h.send(st, body)


def _compute(fn):
    """A shared compute: fn() -> doc | (status, doc). A read that failed with no good answer is a 503 kept FAIL_KEEP."""
    def run():
        import research_cache as cache
        try:
            out = fn()
        except (cache.Unavailable, cache.Busy):
            return 503, b'{"error":"research_unavailable"}'
        if isinstance(out, tuple):
            return out[0], _bytes(out[1])
        return 200, _bytes(out)
    return run


# ============================================================================================================ CS2

def _cs2_row(srv, q):
    import workspace_api as wa
    book, rid = q.get("book"), q.get("id")
    if book not in wa.BOOKS or not isinstance(rid, str) or not wa._ID_RE.match(rid):
        return None
    if wa.snapshot(srv) is None:
        return None
    return wa._SNAP["index"].get((book, rid))


def _odds_doc(srv):
    """team_odds' shared CS2 body, parsed once per body (the body is one object while it is cached)."""
    import team_odds
    import workspace_api as wa
    if not team_odds.on():
        return None
    st, body = team_odds.shared(srv, "cs2", lambda: wa.snapshot(srv), wa.record_of)
    if st != 200:
        return None
    with _ODDS["lock"]:
        if _ODDS["body"] is body:
            return _ODDS["doc"]
    try:
        doc = json.loads(body)
    except ValueError:
        return None
    with _ODDS["lock"]:
        _ODDS.update(body=body, doc=doc)
    return doc


def team_price(entry, team, norm=rc.norm):
    """{"teams", "prices", "kind", "source", "seen_at", "expires_at", "no_vig", "p_team"} for the player's team, or None."""
    if not entry or not team:
        return None
    nv = rc.no_vig(entry.get("prices"), entry.get("kind"))
    teams = entry.get("teams") or []
    if not nv or len(teams) != 2:
        return None
    hit = [i for i, t in enumerate(teams) if norm(t) == norm(team)]
    if len(hit) != 1:
        return None
    return {"teams": teams, "prices": entry.get("prices"), "kind": entry.get("kind"), "source": entry.get("source"),
            "seen_at": entry.get("seen_at"), "expires_at": entry.get("expires_at"), "no_vig": nv, "p_team": nv[hit[0]]}


def _cs2_tonight(srv, x):
    import workspace_api as wa
    try:
        doc = _odds_doc(srv) or {}
        e = (doc.get("events") or {}).get(wa.event_id(x)[0])
        return team_price(e, x.get("team_name") or x.get("team"))
    except Exception:                                # noqa: BLE001 - no price is "no price", never an error
        return None


def _cs2_rec(x):
    import workspace_api as wa
    try:
        return wa.record_of(x)
    except Exception:                                # noqa: BLE001
        return None


def _cs2_tab(srv, x, tab):
    import research_cs2 as R
    import workspace_api as wa
    nick, team = wa._nick(x), x.get("team_name") or x.get("team")
    line = x.get("line")
    price = _cs2_tonight(srv, x)
    p = (price or {}).get("p_team")
    if tab == "defense":
        lg = R.league()
        if lg is None:
            return 503, {"error": "research_pending"}
        d = R.defense_for(lg, x.get("opp_name") or x.get("opponent"), x.get("prop"))
        return {"sport": "cs2", "opponent": x.get("opp_name") or x.get("opponent"), "defense": d, "league": lg["defense"]["league"],
                "window_days": R.DEF_DAYS, "as_of": lg.get("as_of"), "rule": R.DEFENSE_RULE}
    if tab == "form":
        lg = R.league()
        out = {"sport": "cs2"}
        for side, name in (("team", team), ("opp", x.get("opp_name") or x.get("opponent"))):
            try:
                out[side] = R.team_form(name, lg)
            except Exception:                        # noqa: BLE001 - one side missing never hides the other
                out[side] = None
        if out["team"] is None and out["opp"] is None:
            return 503, {"error": "research_unavailable"}
        return out
    if tab == "maps":
        base = _cs2_base(nick, team)
        return R.maps_merged(x, base)
    base = _cs2_base(nick, team)
    lg = R.league() or {}
    tiers = lg.get("tiers")
    if tab == "gamelog":
        return R.gamelog(base, x, line, p, R.prices(), tiers)
    if tab == "role":
        return R.role(base, x, line, p)
    if tab == "odds":
        return R.by_odds(base, x, p, R.prices())
    if tab == "matchup":
        return R.matchup(x, base, price, R.prices())
    if tab == "similar":
        opp = x.get("opp_name") or x.get("opponent")
        od = R.opponent_rows(opp)
        slugs = {f"hltv-{s['id']}" for s in od.get("series") or ()}
        try:
            picks_rows = (R.PICKS_LOADER or R._load_picks)(slugs)
        except Exception:                            # noqa: BLE001 - no past lines: the rows stand without them
            picks_rows = []
        return R.similar(x, od, R.prices(), picks_rows, p)
    return 404, {"error": "not found"}


def _cs2_base(nick, team):
    import research_cs2 as R
    b = R.player_base(nick, team)
    return b if b.get("state") == "ok" else {"series": [], "mates": {}, "state": b.get("state")}


# ============================================================================================================ routes

def _sport(q):
    return str(q.get("sport") or "cs2").strip().lower()


def get_research(h, srv, q, member, scratch, name):
    sport, tab = _sport(q), str(q.get("tab") or "").strip().lower()
    if tab not in TABS:
        return h.send(404, {"error": "not found"})
    if sport == "cs2":
        x = _cs2_row(srv, q)
        if x is None:
            return h.send(404, {"error": "not found"})
        key = ("ws_research", "cs2", tab, q["book"], q["id"], x.get("line"), x.get("prop"), str(x.get("scope") or "12"))
        return _send(h, srv, key, _compute(lambda: _cs2_tab(srv, x, tab)), TAB_TTL)
    other = _OTHER.get(sport)
    if other is None:
        return h.send(404, {"error": "not found"})
    return other(h, srv, q, tab)


def get_split(h, srv, q, member, scratch, name):
    sport = _sport(q)
    if not srv.studio_rate_ok(member, None, bucket=_SPLIT_HITS, limit=SPLIT_PER_MIN):
        return h.send(429, {"error": f"Too many requests. The limit is {SPLIT_PER_MIN} a minute."})
    if sport == "cs2":
        import research_cs2 as R
        import workspace_api as wa
        x = _cs2_row(srv, q)
        if x is None:
            return h.send(404, {"error": "not found"})
        f = rc.parse_filters(q, R.MARKETS)
        line = rc.num(q.get("line"))
        key = ("ws_research_split", "cs2", q["book"], q["id"], x.get("line"), rc.filter_key(f), line)

        def fn():
            base = _cs2_base(wa._nick(x), x.get("team_name") or x.get("team"))
            price = _cs2_tonight(srv, x)
            lg = R.league() or {}
            qq = dict(q)
            return R.split(base, x, qq, (price or {}).get("p_team"), R.prices(), lg.get("tiers"))
        return _send(h, srv, key, _compute(fn), SPLIT_TTL)
    other = _OTHER_SPLIT.get(sport)
    if other is None:
        return h.send(404, {"error": "not found"})
    return other(h, srv, q)


def get_rankings(h, srv, q, member, scratch, name):
    sport = _sport(q)
    if sport == "cs2":
        import research_cs2 as R
        stat = str(q.get("stat") or "kills")
        if stat not in R.STATS:
            return h.send(404, {"error": "not found"})

        def fn():
            lg = R.league()
            if lg is None:
                return 503, {"error": "research_pending"}
            out = R.rankings(lg, stat)
            out["softest_tonight"] = R.softest_tonight(lg, _cs2_board(srv))
            return out
        return _send(h, srv, ("ws_research_def", "cs2", stat), _compute(fn), RANK_TTL)
    other = _OTHER_RANK.get(sport)
    if other is None:
        return h.send(404, {"error": "not found"})
    return other(h, srv, q)


def _cs2_board(srv):
    import workspace_api as wa
    if wa.snapshot(srv) is None:
        return []
    out = []
    for (book, rid), x in list(wa._SNAP["index"].items()):
        rec = _cs2_rec(x)
        if rec is None or not (rec.get("scout") or {}).get("side"):
            continue
        out.append((book, rid, x, rec))
    return out


ROUTES = {"research": get_research, "research-split": get_split, "defense-rankings": get_rankings}
_OTHER = {}            # sport -> fn(h, srv, q, tab): LoL / Dota / sports register below
_OTHER_SPLIT = {}
_OTHER_RANK = {}
