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
from datetime import datetime, timezone

import research_core as rc

TABS = ("gamelog", "role", "defense", "form", "similar", "odds", "matchup", "maps")
TAB_TTL = 90
SPLIT_TTL = 120
RANK_TTL = 300
SPLIT_PER_MIN = 30                     # one member's split requests a minute (CPU only; the client debounces its slider)
_SPLIT_HITS = {}
_ODDS = {"body": None, "doc": None, "lock": threading.Lock()}


def on():
    return rc.on()


def _public_lol(value):
    """Match the board's opaque IDs even in nested form, roster and odds results."""
    if isinstance(value, str) and value.startswith("lol:"):
        import workspace_lol
        kind = value.split(":", 2)[1]
        return {"player": "p", "team": "t", "series": "lol-"}.get(kind, "l-") + workspace_lol._hash(value)
    if isinstance(value, (tuple, list)):
        return [_public_lol(v) for v in value]
    if isinstance(value, dict):
        return {_public_lol(k): _public_lol(v) for k, v in value.items()}
    return value


def _bytes(doc):
    if isinstance(doc, dict) and doc.get("sport") == "lol":
        doc = _public_lol(doc)
    return json.dumps(doc, separators=(",", ":"), default=str, allow_nan=False).encode()


def _unavailable(h, why="research_unavailable"):
    return h.send(503, {"error": why}, headers={"Retry-After": "5"})


class NoBoard(Exception):
    """The sport's board snapshot could not be read (none built yet, or too old): a 503 with Retry-After, never "not found"."""


def _guard(fn):
    def run(h, srv, q, member, scratch, name):
        try:
            return fn(h, srv, q, member, scratch, name)
        except NoBoard:
            return _unavailable(h)
    run.__name__ = fn.__name__
    return run


def _send(h, srv, key, compute, ttl, price=None):
    import research_cache as cache
    try:
        if price:
            key += (_bytes(price),)
        st, body = srv.shared(key, compute, ttl=ttl, wait=1.25)
        if price and datetime.now(timezone.utc) >= _stamp(price["expires_at"]):
            return _unavailable(h)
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
        raise NoBoard("cs2")
    x = wa._SNAP["index"].get((book, rid))
    if x and str(x.get("scope")) in ("1", "12", "123") and x.get("prop") in ("kills", "hs"):
        return x
    return None


def _cs2_identity(x):
    return _bytes([x.get(k) for k in ("player_id", "nick", "player", "match_id", "settle_slug", "match_slug",
                                       "matchup", "team_name", "team", "opp_name", "opponent", "start", "lock_at",
                                       "prop", "scope", "bo")])


def _cs2_rev(srv, x):
    """The identity of what the split chance reads from the grade: the saved distribution (srv.BOARD), the row's outcomes and
    the role hold. A regrade that changes them is a new split key, never the old answer; a regrade that changes nothing keeps
    the key (the tabs never read the grade, so their keys carry none of this)."""
    import hashlib
    import workspace_api as wa
    g = (getattr(srv, "BOARD", None) or {}).get(x.get("id")) or {}
    raw = json.dumps([g.get("dist"), x.get("model_outcomes"), x.get("cal_v"), x.get("p_raw"), x.get("p"), bool(wa._role_held(x))], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _cs2_graded(srv, x):
    """The row with the grade's saved distribution, read where workspace_books reads it (srv.BOARD: board rows never carry
    "dist"); a role-held headshot line (workspace_api._role_held) gets none, so it never shows a chance."""
    import workspace_api as wa
    if wa._role_held(x):
        return dict(x, dist=None, perf_on=None)
    g = (getattr(srv, "BOARD", None) or {}).get(x.get("id")) or {}
    return dict(x, dist=g.get("dist"), perf_on=g.get("perf_on"))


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


def _stamp(raw):
    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return value.astimezone(timezone.utc) if value.tzinfo else None


def _before_offer(base, x, sport):
    """Cut shared player results per offer. A date-only HLTV row cannot
    establish that it finished earlier on the day of a past offer.
    """
    now = datetime.now(timezone.utc)
    try:
        start = _stamp(x.get("start"))
    except (TypeError, ValueError, AttributeError, OverflowError):
        start = None
    if not start:
        return dict(base, series=[], mates={})
    if sport == "lol":
        rows = [r for r in base.get("series", ()) if r["id"] != x.get("sid")
                and r.get("_ended") and _stamp(r["_ended"]) < min(start, now)]
    else:
        ids = {str(x.get(k)) for k in ("match_id", "match_slug", "settle_slug")}
        cut = start.date().isoformat() if start <= now else None
        rows = [r for r in base.get("series", ()) if r.get("date") and (not cut or r["date"] < cut)
                and not ids.intersection((f'hltv:{r["id"]}', f'hltv-{r["id"]}'))]
    # Teammate totals span the original sample and must not survive a cut.
    return base if len(rows) == len(base.get("series", ())) else dict(base, series=rows, mates={})


def _cs2_tonight(srv, x):
    import workspace_api as wa
    try:
        doc = _odds_doc(srv) or {}
        e = (doc.get("events") or {}).get(wa.event_id(x)[0])
        team, opp = x.get("team_name") or x.get("team"), x.get("opp_name") or x.get("opponent")
        if (not e or not team or not opp or not e.get("source") or e.get("kind") not in ("decimal", "chance")
                or rc.norm(team) == rc.norm(opp)
                or {rc.norm(t) for t in e["teams"]} != {rc.norm(team), rc.norm(opp)}
                or any(type(v) not in (float, int) or not (0 < v < 1 if e["kind"] == "chance" else v > 1)
                       for v in e["prices"])):
            return None
        expiry = min(_stamp(e["expires_at"]), _stamp(x["start"]), _stamp(x.get("lock_at") or x["start"]))
        if _stamp(e["seen_at"]) <= datetime.now(timezone.utc) < expiry:
            return team_price(dict(e, expires_at=expiry.isoformat()), team)
    except Exception:                                # noqa: BLE001 - no price is "no price", never an error
        return None


def _cs2_rec(x):
    import workspace_api as wa
    try:
        return wa.record_of(x)
    except Exception:                                # noqa: BLE001
        return None


_ABSENT = object()


def _cs2_tab(srv, x, tab, price=_ABSENT):
    import research_cs2 as R
    import workspace_api as wa
    nick, team = wa._nick(x), x.get("team_name") or x.get("team")
    line = x.get("line")
    if price is _ABSENT:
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
        import research_cache as cache
        for side, name in (("team", team), ("opp", x.get("opp_name") or x.get("opponent"))):
            try:
                out[side] = R.team_form(name, lg)
            except cache.Busy:
                raise                                # no free read slot: a retry (503), never a half-empty tab kept 90 s
            except Exception:                        # noqa: BLE001 - one side missing never hides the other
                out[side] = None
        if out["team"] is None and out["opp"] is None:
            return 503, {"error": "research_unavailable"}
        return out
    if tab == "maps":
        base = _before_offer(_cs2_base(nick, team), x, "cs2")
        return R.maps_merged(x, base)
    if tab == "similar":
        opp = x.get("opp_name") or x.get("opponent")
        od = R.opponent_rows(opp) if opp else {}
        ids = {str(s["id"]) for s in od.get("series") or ()}
        try:
            from research_focus import _picks, _verified
            raw = R.PICKS_LOADER({"hltv-" + k for k in ids}) if R.PICKS_LOADER else _picks(ids)
            picks_rows = list(_verified(R, x, od, raw, datetime.now(timezone.utc)).values())
        except Exception:                          # The result can stand without any unverified line.
            picks_rows = []
        return R.similar(x, od, R.prices(), picks_rows, p)
    base = _before_offer(_cs2_base(nick, team), x, "cs2")
    if tab == "gamelog":
        tiers = (R.league() or {}).get("tiers")
        return R.gamelog(base, x, line, p, R.prices(), tiers)
    if tab == "role":
        return R.role(base, x, line, p)
    if tab == "odds":
        return R.by_odds(base, x, p, R.prices())
    if tab == "matchup":
        return R.matchup(x, base, price, R.prices())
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
        key = ("ws_research", "cs2", tab, q["book"], q["id"], x.get("line"), _cs2_identity(x))
        price = _cs2_tonight(srv, x) if tab not in ("defense", "form", "maps") else None
        return _send(h, srv, key, _compute(lambda: _cs2_tab(srv, x, tab, price)), TAB_TTL, price)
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
        cq = rc.canon_split_query(q, 1.0)          # CS2 values are whole numbers: one answer per settling line / range
        f = rc.parse_filters(cq, R.MARKETS)
        key = ("ws_research_split", "cs2", q["book"], q["id"], x.get("line"), _cs2_identity(x),
               _cs2_rev(srv, x), rc.filter_key(f), cq.get("line"))
        price = _cs2_tonight(srv, x)

        def fn():
            base = _cs2_base(wa._nick(x), x.get("team_name") or x.get("team"))
            lg = R.league() or {}
            return R.split(_before_offer(base, x, "cs2"), _cs2_graded(srv, x), cq, (price or {}).get("p_team"), R.prices(), lg.get("tiers"))
        return _send(h, srv, key, _compute(fn), SPLIT_TTL, price)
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
            try:
                board = _cs2_board(srv)
            except NoBoard:
                return 503, {"error": "research_unavailable"}   # no board read: retry, never an empty list
            out = R.rankings(lg, stat)
            out["softest_tonight"] = R.softest_tonight(lg, board)
            return out
        return _send(h, srv, ("ws_research_def", "cs2", stat), _compute(fn), RANK_TTL)
    other = _OTHER_RANK.get(sport)
    if other is None:
        return h.send(404, {"error": "not found"})
    return other(h, srv, q)


def _cs2_board(srv):
    import workspace_api as wa
    if wa.snapshot(srv) is None:
        raise NoBoard("cs2")
    out = []
    for (book, rid), x in list(wa._SNAP["index"].items()):
        rec = _cs2_rec(x)
        if rec is None or not (rec.get("scout") or {}).get("side"):
            continue
        out.append((book, rid, x, rec))
    return _as_read("cs2", out)


def _as_read(sport, rows):
    """std-1: the same rows with the letters members read on the board (none on a side line, a lower one where the side pays less)."""
    import grade_every
    return [r[:3] + (rec,) for r, rec in zip(rows, grade_every.for_slips(sport, [r[3] for r in rows]))]


# ============================================================================================================ LoL

def _lol_row(h, srv, q):
    import workspace_api as wa
    if wa._sport_q(h, srv, q) != "lol":
        return None
    import workspace_lol as wl
    book, rid = q.get("book"), q.get("id")
    if not isinstance(book, str) or not book or len(book) > 40 or not isinstance(rid, str) or not wa._ID_RE.match(rid):
        return None
    if wl.snapshot(srv) is None:
        raise NoBoard("lol")
    x = wl._SNAP["index"].get((book, rid))
    import research_lol as L
    if x is None or x.get("scope") not in L.SCOPES or x.get("stat") not in L.STATS:
        return None
    m = x.get("member") or {}
    return dict(x, bo=m.get("best_of"))


def _lol_tab(srv, x, tab):
    import research_lol as L
    if not x.get("pid"):
        return 404, {"error": "not found"}
    base = _before_offer(L.player_base(srv, x["pid"]), x, "lol")
    lg = L.league(srv) or {}
    win_ps = lg.get("win_ps") or {}
    p, elo = L.tonight_of(x)
    if tab == "gamelog":
        return L.gamelog(base, x, p, win_ps)
    if tab == "role":
        return L.role(base, x, p)
    if tab == "odds":
        return L.by_odds(base, x, p, win_ps)
    if tab == "matchup":
        return L.matchup(x, base, p, elo, win_ps)
    if tab == "maps":
        return {"sport": "lol", "available": False, "reason": "LoL has no map pool; the champion pool is on the Role tab."}
    tid, opp = L.tonight_teams(srv, x, base)
    if tab == "defense":
        if not lg:
            return 503, {"error": "research_pending"}
        rl = L.role(base, x, p).get("role")
        return {"sport": "lol", "opponent": (x.get("member") or {}).get("opponent"),
                "defense": L.defense_for(lg, (x.get("member") or {}).get("opponent"), x.get("stat"), rl),
                "league": (lg.get("defense") or {}).get("league"), "window_days": L.DEF_DAYS, "as_of": lg.get("as_of"), "rule": L.DEFENSE_RULE}
    if tab == "form":
        if not tid and not opp:
            return {"sport": "lol", "team": None, "opp": None, "reason": "Tonight's teams are not linked in the LoL data center."}
        out, failed = {"sport": "lol"}, 0
        for side, t in (("team", tid), ("opp", opp)):
            try:
                out[side] = L.team_form(srv, t)
            except Exception:                        # noqa: BLE001 - one side missing never hides the other
                out[side] = None
                failed += 1
        if failed == 2:
            return 503, {"error": "research_unavailable"}
        return out
    if tab == "similar":
        if not opp:
            return {"sport": "lol", "rows": [], "coverage": {"series": 0, "with_line": 0, "with_price": 0},
                    "model_vs_team": {"n": 0, "avg_miss": None, "direction": None}, "reason": "Tonight's opponent is not linked."}
        rl = L.role(base, x, p).get("role")
        return L.similar(x, L.opponent_rows(srv, opp), lg, win_ps, p, rl)
    return 404, {"error": "not found"}


def _lol_research(h, srv, q, tab):
    x = _lol_row(h, srv, q)
    if x is None:
        return h.send(404, {"error": "not found"})
    key = ("ws_research", "lol", tab, q["book"], q["id"], x.get("line"), x.get("stat"), x.get("scope"),
           x.get("fid"), x.get("pid"), x.get("sid"), x.get("rev"), x.get("read_rev"), x.get("bo"),
           x.get("start"), x.get("team"), x.get("at"), (x.get("member") or {}).get("opponent"))
    return _send(h, srv, key, _compute(lambda: _lol_tab(srv, x, tab)), TAB_TTL)


def _lol_split(h, srv, q):
    import research_lol as L
    x = _lol_row(h, srv, q)
    if x is None or not x.get("pid"):
        return h.send(404, {"error": "not found"})
    fantasy = str(x.get("stat") or "").startswith("fantasy") or str(q.get("stat") or "").startswith("fantasy")
    cq = rc.canon_split_query(q, 0.01 if fantasy else 1.0)     # fantasy points sit on a 0.02 grid, the rest are counts
    f = rc.parse_filters(cq, L.MARKETS)
    key = ("ws_research_split", "lol", q["book"], q["id"], x.get("line"), x.get("fid"), x.get("pid"),
           x.get("sid"), x.get("rev"), x.get("read_rev"), x.get("bo"), x.get("stat"), x.get("scope"),
           x.get("start"), x.get("team"), x.get("at"), rc.filter_key(f), cq.get("line"))

    def fn():
        base = _before_offer(L.player_base(srv, x["pid"]), x, "lol")
        lg = L.league(srv) or {}
        return L.split(base, x, cq, L.tonight_of(x)[0], lg.get("win_ps") or {})
    return _send(h, srv, key, _compute(fn), SPLIT_TTL)


def _lol_rankings(h, srv, q):
    import research_lol as L
    import workspace_api as wa
    if wa._sport_q(h, srv, q) != "lol":
        return h.send(404, {"error": "not found"})
    stat = str(q.get("stat") or "kills")
    role_ = str(q.get("role") or "").strip().lower() or None
    if stat not in L.STATS or (role_ is not None and not role_.isalpha()):
        return h.send(404, {"error": "not found"})

    def fn():
        lg = L.league(srv)
        if lg is None:
            return 503, {"error": "research_pending"}
        out = L.rankings(lg, stat, role_)
        import workspace_lol as wl
        rows = []
        if wl.snapshot(srv) is None:
            return 503, {"error": "research_unavailable"}        # no board read: retry, never an empty list
        for (book, rid), x in list(wl._SNAP["index"].items()):
            rec = json.loads(x["rec"])
            if (rec.get("scout") or {}).get("side"):
                rows.append((book, rid, x, rec))
        out["softest_tonight"] = L.softest_tonight(lg, _as_read("lol", rows))
        return out
    return _send(h, srv, ("ws_research_def", "lol", stat, role_), _compute(fn), RANK_TTL)


# ============================================================================================================ Dota

def _dota_row(h, srv, q):
    """(record, history entry) of a current Dota board row, from the board snapshot in memory (no database read), or None."""
    import time
    import workspace_api as wa
    if wa._sport_q(h, srv, q) != "dota":
        return None
    import workspace_dota as wd
    book, rid = q.get("book"), q.get("id")
    if not isinstance(book, str) or not book or len(book) > 40 or not isinstance(rid, str) or not wa._ID_RE.match(rid):
        return None
    snap = wd.snapshot(srv, "dota")
    if snap is None or time.time() - snap["at"] > 120:
        raise NoBoard("dota")                      # no fresh board read: retry, never "not found"
    rec = snap.get("index", {}).get((book, rid))
    if not rec:
        return None
    import dota_history
    try:
        entry = dota_history.entry_for(rec, snap.get("player_src", {}).get((book, rid)))
    except Exception:                                # noqa: BLE001
        entry = None
    return rec, entry, snap


def _dota_identity(rec, entry, snap):
    import dota_history
    o, m, p, e = (rec.get(k) or {} for k in ("offer", "market", "player", "event"))
    return (o.get("revision"), o.get("line"), m.get("period"), m.get("stat"), p.get("key") or p.get("id"),
            e.get("id"), e.get("start_utc"), (entry or {}).get("id"), snap.get("at"), dota_history.card_data_enabled())


def _dota_research(h, srv, q, tab):
    import research_dota as D
    got = _dota_row(h, srv, q)
    if got is None:
        return h.send(404, {"error": "not found"})
    rec, entry, snap = got
    key = ("ws_research", "dota", tab, q["book"], q["id"], _dota_identity(rec, entry, snap))

    def fn():
        if tab in D.UNAVAILABLE:
            return {"sport": "dota", "available": False, "reason": D.UNAVAILABLE[tab]}
        why = D.gate(rec, entry)
        if why:
            return {"sport": "dota", "available": False, "reason": why}
        return D.gamelog(rec, entry) if tab == "gamelog" else D.role(rec, entry)
    return _send(h, srv, key, _compute(fn), TAB_TTL)


def _dota_split(h, srv, q):
    import research_dota as D
    got = _dota_row(h, srv, q)
    if got is None:
        return h.send(404, {"error": "not found"})
    rec, entry, snap = got
    cq = rc.canon_split_query(q, 0.01)            # fantasy points are not whole numbers; counts sit on this grid too
    f = rc.parse_filters(cq, D.MARKETS)
    key = ("ws_research_split", "dota", q["book"], q["id"], _dota_identity(rec, entry, snap),
           rc.filter_key(f), cq.get("line"))

    def fn():
        why = D.gate(rec, entry)
        if why:
            return {"sport": "dota", "available": False, "reason": why}
        return D.split(rec, entry, cq)
    return _send(h, srv, key, _compute(fn), SPLIT_TTL)


# ============================================================================================================ NBA / NFL

def _sports_row(h, srv, q):
    """(row, league) of a current NBA / NFL board row, or None. The player's file is read through the card's own shared read."""
    import workspace_api as wa
    lg = wa._sport_q(h, srv, q)
    if lg not in ("nba", "nfl"):
        return None
    import workspace_sports as ws
    book, rid = q.get("book"), q.get("id")
    if not isinstance(book, str) or not book or len(book) > 40 or not isinstance(rid, str) or not wa._ID_RE.match(rid):
        return None
    if ws.snapshot(srv, lg) is None:
        raise NoBoard(lg)
    x = ws._SNAP[lg]["index"].get((book, rid))
    if x is None or not ws._PID_RE.match(str(x.get("pid") or "")):
        return None
    return x, lg


def _sports_hist(srv, lg, x):
    import workspace_sports as ws
    hist = ws._player(srv, lg, x["pid"], "/api/sports/history")
    if hist is None:
        import research_cache
        raise research_cache.Unavailable("sports history")
    return hist


def _sports_identity(x):
    return tuple(x.get(k) for k in ("pid", "e", "start", "team", "st", "scope", "l", "rev", "read_rev"))


def _sports_research(h, srv, q, tab):
    import research_sports as S
    got = _sports_row(h, srv, q)
    if got is None:
        return h.send(404, {"error": "not found"})
    x, lg = got
    key = ("ws_research", lg, tab, q["book"], q["id"], _sports_identity(x))

    def fn():
        if tab != "gamelog":
            return {"sport": lg, "available": False, "reason": S.UNAVAILABLE.get(tab, "Not available.")}
        return S.gamelog(x, _sports_hist(srv, lg, x), lg)
    return _send(h, srv, key, _compute(fn), TAB_TTL)


def _sports_split(h, srv, q):
    import research_sports as S
    got = _sports_row(h, srv, q)
    if got is None:
        return h.send(404, {"error": "not found"})
    x, lg = got
    cq = rc.canon_split_query(q, 0.01, keep=S.EXTRA_KEYS)    # only known parameters: the key and the input are one dict
    key = ("ws_research_split", lg, q["book"], q["id"], _sports_identity(x), rc.canon_key(cq))
    return _send(h, srv, key, _compute(lambda: S.split(x, _sports_hist(srv, lg, x), cq, lg)), SPLIT_TTL)


ROUTES = {"research": _guard(get_research), "research-split": _guard(get_split), "defense-rankings": _guard(get_rankings)}
_OTHER = {"lol": _lol_research, "dota": _dota_research, "nba": _sports_research, "nfl": _sports_research}   # sport -> fn(h, srv, q, tab)
_OTHER_SPLIT = {"lol": _lol_split, "dota": _dota_split, "nba": _sports_split, "nfl": _sports_split}
_OTHER_RANK = {"lol": _lol_rankings}
