"""tp-props-1 (A3 coverage 2026-12-20, owner PDF "Pull Thunderpick player kills/HS props into the CS2 ... boards so esports props
get a real price"): Thunderpick's per-map PLAYER kill Over/Under markets as priced rows on the CS2 board's Thunderpick tab.

Read-only, no new request: every row comes from the Thunderpick poller's latest answer already in memory
(thunderpick.POLLER.data - the same answer the Moneylines block reads). Nothing here calls the provider, writes a file or persists a
market row (the 38 MB/h lesson in thunderpick.py). One parse per answer (keyed by the answer's sha), never per member.

What is read (exact rules - anything else is skipped and counted by reason, never guessed):
  label     exactly "Player <nick> - Total Kills Over/Under (Incl. Overtime) - Map N" (case-insensitive; the feed's double space
            after "Player" and trailing tab are whitespace). This is the feed's only player-kills shape: the 2026-12-20 market
            catalogue (/admin/thunderpick.json market_types, 64,833 labels) holds 2,616 of them. The look-alike player markets
            "- Total Headshot Kills", "- Total Opening Kills", "- Total AWP Kills" and "- Total Deaths" are skipped, each with its
            own reason, and never fall through to kills (headshot kills are a separate stat: no rule reads them yet). Team
            totals, duels, round markets and any label naming a first / opening kill: skipped.
  sides     exactly two selections, "Over" and "Under", both valid decimal odds (> 1.0: the feed's 1.0 / 1.0 is a suspended rung)
  line      baseLine a finite number
  match     the event must be linked to a canonical match by thunderpick's own matcher (POLLER.matched: exact HLTV names and maintained
            aliases, never fuzzy); the player is a board player of THAT match (exact normalised name); two board players with that
            name in one match = left out.
  scope     Map N. Only Map 1 has a board scope (CS2 board "map1" rows); Map 2 / Map 3 lines have no board line to read a Grader
            chance from and are skipped ("no board scope for map N"). A Map 1 + Map 2 price is NEVER combined into a Maps 1-2 row.
  ladder    Thunderpick lists several baseLines per player and map: the rung marked isMainLine, else the rung priced nearest even
            (smallest |de-vigged Over - 50%|) is the row; the others are counted as "alternate rung".
  fresh     the endpoint's latest successful answer is nonempty and <= thunderpick.QUOTE_MAX_AGE_S old (endpoint_eligible - the
            owner's 75-minute quote life), and the match has not started (canonical start in the future; a match with no
            readable start is skipped as "no match start" - the feed also lists in-play events).

The rows then go through workspace_books.derive like every extra sportsbook: the Grader chance at THAT line from the same saved
distribution as the board's Map 1 row (line_chance), cap-3's near-even price hold (own two prices de-vigged), no stake, never on a
slip, never a grading input (market_odds.select is untouched: THUNDERPICK.md - player markets as an input need their own
chronological test). Kill switch: SCOUT_BOOK_THUNDERPICK=0 (server.DEFAULT_ON turns it on).

LoL / Dota / Valorant: thunderpick.PATHS polls esport/csgo only (2026-10-15 owner decision: no extra endpoint probes; the shared
4/min budget already meets 429s), so no other game's player markets reach this server - not added here."""
import hashlib
import re
import threading
import time

VERSION = "tp-props-1"
SOURCE = "thunderpick"
# The one label shape read (checked first; nothing else can reach a kills row).
_LABEL = re.compile(r"^\s*player\s+(?P<who>\S.*?)\s+-\s+total\s+kills\s+over/under\s+\(incl\.\s*overtime\)\s+-\s+map\s+(?P<n>\d)\s*$",
                    re.I)
_KILLISH = re.compile(r"\bkills?\b|\bdeaths?\b|\bheadshots?\b", re.I)
# Look-alike markets, each skipped under its own reason (order matters: the most specific word first).
_SKIP = (("headshot kills market", re.compile(r"\bhead\s*shots?\b", re.I)),
         ("opening / first kills market", re.compile(r"\bopening\b|\bfirst\b", re.I)),
         ("AWP kills market", re.compile(r"\bawp\b", re.I)),
         ("deaths market", re.compile(r"\bdeaths?\b", re.I)),
         ("team / round / duel kills market", re.compile(r"\bteam\b|\bduel\b|\brace\s+to\b|\bround\b|\bhandicap\b", re.I)),
         ("overtime not stated", re.compile(r"^\s*player\s+.+?\s+-\s+total\s+kills\b(?!.*\(incl\.\s*overtime\))", re.I)))
PERIOD = {1: "map1"}                        # Thunderpick map number -> CS2 board period (only Map 1 has a board scope)
_LOCK = threading.Lock()
_CACHE = {"sha": None, "at": None, "parsed": None}


def norm(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _dec(v):
    try:
        x = float(v[0] if isinstance(v, (list, tuple)) else v)
    except (TypeError, ValueError, IndexError):
        return None
    return x if x == x and 1.0 < x < 1000.0 else None


def _line(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x and abs(x) != float("inf") else None


def classify(label):
    """-> (player label, map number) for a player-kills label this module reads, else (None, skip reason)."""
    lab = str(label or "")
    m = _LABEL.match(lab)
    if m and " - " not in m.group("who"):           # one name segment only: never a "<x> - Total Headshot - ..." compound
        return re.sub(r"\s+", " ", m.group("who")).strip(), int(m.group("n"))
    if not _KILLISH.search(lab):
        return None, "not a kills market"
    for why, rx in _SKIP:
        if rx.search(lab):
            return None, why
    return None, "kills label not read"


def de_vig(over, under):
    """P(Over) from two decimal prices, proportional margin removal (= workspace_books.own_po), with the margin."""
    io, iu = 1.0 / over, 1.0 / under
    return io / (io + iu), io + iu - 1.0


SAMPLE_LABELS = 3


def parse_event(e, samples=None):
    """One normalized Thunderpick event (thunderpick.normalize) -> ([candidate rung], {skip reason: n}). A candidate is
    {who, map, line, over, under, main, p_over, margin}. samples (optional dict): up to SAMPLE_LABELS market labels per skip
    reason (and the selection names when those were the reason) - so one server read shows what a real answer looks like."""
    out, skip = [], {}
    m = None

    def miss(why):
        skip[why] = skip.get(why, 0) + 1
        if samples is not None and m is not None:
            lst = samples.setdefault(why, [])
            if len(lst) < SAMPLE_LABELS:
                lab = str(m.get("name") or "")[:120]
                if why == "selections are not exactly Over / Under":
                    lab += " | selections: " + ", ".join(str(k)[:40] for k in list((m.get("selections") or {}))[:4])
                lst.append(lab)
    for m in e.get("markets") or ():
        who, n = classify(m.get("name"))
        if who is None:
            if n != "not a kills market":
                miss(n)
            continue
        sel = m.get("selections") or {}
        keys = {str(k).strip().lower(): v for k, v in sel.items()}
        if set(keys) != {"over", "under"}:
            miss("selections are not exactly Over / Under")
            continue
        o, u = _dec(keys["over"]), _dec(keys["under"])
        if o is None or u is None:
            miss("suspended or invalid price")
            continue
        ln = _line(m.get("base_line"))
        if ln is None:
            miss("no numeric line")
            continue
        po, margin = de_vig(o, u)
        out.append({"who": who, "map": n, "line": ln, "over": o, "under": u, "main": m.get("is_main_line") is True,
                    "p_over": round(po, 6), "margin": round(margin, 6), "label": str(m.get("name") or "").strip()})
    return out, skip


def pick_rungs(cands):
    """{(player norm, map): chosen rung} + number of alternate rungs left out. isMainLine first, else nearest even."""
    by = {}
    for c in cands:
        by.setdefault((norm(c["who"]), c["map"]), []).append(c)
    chosen, alts = {}, 0
    for k, cs in by.items():
        mains = [c for c in cs if c["main"]]
        pool = mains or cs
        best = sorted(pool, key=lambda c: (abs(c["p_over"] - 0.5), c["line"]))[0]
        chosen[k] = dict(best, rungs=len(cs))
        alts += len(cs) - 1
    return chosen, alts


def _iso(t):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds") if isinstance(t, (int, float)) else None


def snapshot(poller=None, now=None):
    """(offers, coverage) from the poller's current answer. offers: one per (match, player, map) rung chosen, with the linked
    canonical match id. coverage: counts by reason. Cached per answer (sha + retrieval time)."""
    import thunderpick as T
    p = poller or T.POLLER
    now = p.clock() if now is None else now
    ep = p.carrying_endpoint() if hasattr(p, "carrying_endpoint") else "csgo"
    if not ep or not p.endpoint_eligible(ep, now):
        return [], {"state": "stale_or_empty", "endpoint": ep}
    with p.lock:
        d = p.data.get(ep) or {}
        matched = dict(p.matched)
    # the parse is per answer AND per linking: a relink that keeps the count but moves an event to another match is a new key
    links = sorted((str(mid), str((rec.get("event") or {}).get("source_event_id"))) for mid, rec in matched.items())
    key = (d.get("sha"), d.get("at"), hashlib.sha1(repr(links).encode()).hexdigest())
    with _LOCK:
        if _CACHE["sha"] == key and _CACHE["parsed"] is not None:
            offers, cov = _CACHE["parsed"]
            return [o for o in offers if o["start_ts"] > now], dict(cov)
    by_sid = {}
    for mid, rec in matched.items():
        sid = (rec.get("event") or {}).get("source_event_id")
        if sid:
            by_sid.setdefault(sid, []).append((mid, rec))
    offers, cov = [], {"state": "ok", "endpoint": ep, "answer_at": _iso(d.get("at")), "events": 0, "player_markets": 0,
                       "rungs_read": 0, "alternate_rungs": 0, "skipped": {}, "unlinked_events_with_player_markets": 0,
                       "by_map": {}, "version": VERSION}

    def skipped(why, n=1):
        cov["skipped"][why] = cov["skipped"].get(why, 0) + n
    samples = {}
    cov["skip_samples"] = samples
    for e in d.get("events") or ():
        if e.get("problem") and not set(str(e["problem"]).split("; ")) <= T._ODDS_PROBLEMS:
            continue                                   # thunderpick links an event whose only problem is its team odds: so do we
        cov["events"] += 1
        cands, sk = parse_event(e, samples)
        for k, v in sk.items():
            skipped(k, v)
        if not cands:
            continue
        cov["player_markets"] += len(cands)
        links = by_sid.get(e.get("source_event_id")) or []
        if len(links) != 1:
            cov["unlinked_events_with_player_markets"] += 1
            skipped("event not linked to one canonical match", len(cands))
            continue
        mid, rec = links[0]
        chosen, alts = pick_rungs(cands)
        cov["rungs_read"] += len(cands)
        cov["alternate_rungs"] += alts
        start = None
        try:
            start = T._ts(rec.get("canonical_start") or rec.get("hltv_start"))
        except Exception:                          # noqa: BLE001 - unreadable start: skipped below, never priced
            start = None
        if start is None:                          # fail closed: the feed carries in-play events; no start = no row
            skipped("no match start", len(chosen))
            continue
        for (pn, n), c in chosen.items():
            cov["by_map"][str(n)] = cov["by_map"].get(str(n), 0) + 1
            period = PERIOD.get(n)
            if period is None:
                skipped(f"no board scope for map {n}")
                lst = samples.setdefault(f"no board scope for map {n}", [])
                if len(lst) < SAMPLE_LABELS:
                    lst.append(c["label"][:120])
                continue
            offers.append({"sport": "cs2", "match_id": mid, "player": c["who"], "player_norm": pn, "stat": "kills",
                           "period": period, "line": c["line"],
                           "over": {"offered": True, "payout": c["over"], "price": c["over"]},
                           "under": {"offered": True, "payout": c["under"], "price": c["under"]},
                           "p_over_market": c["p_over"], "margin": c["margin"], "rungs": c["rungs"], "main_line": c["main"],
                           "label": c["label"], "source_at": None, "observed_at": d.get("at"), "start_ts": start,
                           "source_event_id": e.get("source_event_id"),
                           "event_teams": [e.get("team1"), e.get("team2")], "url": e.get("url")})
    with _LOCK:
        _CACHE.update(sha=key, parsed=(offers, cov))
    return [o for o in offers if o["start_ts"] > now], dict(cov)


def match_board(subj, o, name_key=None):
    """(board records, None) or (None, reason): the board player of this exact canonical match, stat and period.
    subj = workspace_books.subjects(records)."""
    nk = name_key or (lambda n, s: n)
    found = subj.get((nk(o["player_norm"], "cs2"), o["stat"], o["period"]))
    if not found:
        return None, "player has no Map 1 board line"
    same = [v for (eid, _team), v in found.items() if eid == o["match_id"]]
    if not same:
        return None, "board line is another match"
    if len(same) > 1:
        return None, "two board players share this name"
    return same[0], None


def reset():
    with _LOCK:
        _CACHE.update(sha=None, at=None, parsed=None)


def feed_state(poller=None, now=None):
    """'ok' when the carrying endpoint's answer is current, else the poller's public state word (never a request)."""
    import thunderpick as T
    p = poller or T.POLLER
    try:
        now = p.clock() if now is None else now
        ep = p.carrying_endpoint()
        if ep and p.endpoint_eligible(ep, now):
            with p.lock:
                at = (p.data.get(ep) or {}).get("at")
            return "ok", at
        return ("stale", None) if ep else ("starting", None)
    except Exception:                              # noqa: BLE001 - a poller not started reads as starting
        return "starting", None


def admin(poller=None, now=None):
    """Read-only smoke view: counts only (no prices of unlinked events, no key, no request)."""
    offers, cov = snapshot(poller, now)
    return {"version": VERSION, "coverage": cov, "offers": len(offers),
            "sample": [{k: o[k] for k in ("match_id", "player", "period", "line", "p_over_market", "margin", "rungs", "main_line")}
                       for o in offers[:10]]}
