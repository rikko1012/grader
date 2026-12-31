"""arch-1 route (PLAN B5, SCOUT_ARCHIVE_1220, on unless "0"; off = the unknown-route answer byte for byte). Members only:
workspace_api.handle checks identity before calling here. Contract: cs2_scout_ops/logs/upgrade_1220/archive_api.md.

  GET /api/upgrade/archive?sport=&book=&id=&tab=line|calls|odds

The prop / player / match is always the board row's own (book + id of a current board row; names in the request are ignored).
Every answer is one shared computation per key (srv.shared single flight, bounded bytes, `wait`): 700 members opening the same
card cost one build. A failed read is a 503 with Retry-After, never data, and is never kept beyond the server's FAIL_KEEP.
Display / research only: nothing here writes or changes a grade, chance, stake, log, /line doc or doc.history.series.

Sports: cs2 (archive_cs2), nba / nfl (sports service /api/sports/archive, through workspace_sports' authenticated call -
sports/api_archive.py). Any other sport answers {"available": false, "reason"} with a 200 so the page can say so plainly."""
import json
import os

FLAG = "SCOUT_ARCHIVE_1220"      # the umbrella: "0" = every tab off (the unknown-route answer byte for byte)
# review #12: the spec's per-surface flags (WAVE_B_SPEC 6.2), each on unless "0", under the umbrella. Code defaults, not server.py
# DEFAULT_ON, so the same names also work on the sports service (which has no DEFAULT_ON) - rollback = "=0" on BOTH Render
# services (the sports service answers /api/sports/archive from its own env).
TAB_FLAGS = {"line": "SCOUT_WB_MOVEMENT", "calls": "SCOUT_WB_CALLS"}
TABS = ("line", "calls", "odds")
TTL = {"line": 60, "calls": 300, "odds": 120}
WAIT_S = 20
BUDGET = 96 * 1024              # bytes per answer (spec 1.2 #14: <= 96 KB; the series caps keep a real answer far under this)
SPORTS = ("nba", "nfl")
SPORT_TABS = {"cs2": ("line", "calls", "odds"), "nba": ("line",), "nfl": ("line",)}


def _off(name):
    return os.environ.get(name, "1").strip().lower() in ("0", "off", "false", "no")


def on():
    return not _off(FLAG)


def tab_on(tab):
    return on() and tab in TABS and not (TAB_FLAGS.get(tab) and _off(TAB_FLAGS[tab]))


def features():
    """The member /me features entry: the page asks for a tab only when the server lists it for that sport (review #13: NBA /
    NFL list the line tab only). tabs / sports stay the union lists the page already reads."""
    if not on():
        return {}
    by_sport = {sp: [t for t in tabs if tab_on(t)] for sp, tabs in SPORT_TABS.items()}
    by_sport = {sp: tabs for sp, tabs in by_sport.items() if tabs}
    if not by_sport:
        return {}
    return {"archive_1220": {"tabs": [t for t in TABS if any(t in v for v in by_sport.values())], "sports": list(by_sport),
                             "by_sport": by_sport}}


def _dump(doc):
    return json.dumps(doc, separators=(",", ":"), default=str, allow_nan=False).encode()


def _halve(doc):
    """One trimming pass: the oldest half of each long list goes (said so). False when nothing was left to trim."""
    cut = False
    for k in ("calls", "events"):
        if isinstance(doc.get(k), list) and len(doc[k]) > 20:
            doc[k] = doc[k][: len(doc[k]) // 2]
            cut = True
    series = list(doc.get("apps") or []) + list(((doc.get("books") or {}).get("series")) or [])
    for k in ("series", "baseline"):
        if isinstance(doc.get(k), list):
            series += [s for s in doc[k] if isinstance(s, dict) and "points" in s]
    for a in series:
        for k in ("points", "chance"):
            if len(a.get(k) or []) > 10:
                a[k] = a[k][-(len(a[k]) // 2):]
                cut = True
    if isinstance(doc.get("baseline"), list) and len(doc["baseline"]) > 10:
        doc["baseline"] = doc["baseline"][-(len(doc["baseline"]) // 2):]
        cut = True
    if cut:
        doc["trimmed_for_size"] = True
    return cut


def _bytes(doc):
    b = _dump(doc)
    if len(b) <= BUDGET:
        return b
    doc = json.loads(b)                              # a deep copy: the trimming never touches a shared structure
    while len(b) > BUDGET and _halve(doc):           # review #9: trimmed until it fits (books.series included), re-checked
        b = _dump(doc)
    if len(b) > BUDGET:
        raise ValueError("archive payload exceeds budget")
    return b


def _unavailable(h):
    return h.send(503, {"error": "archive_unavailable"}, headers={"Retry-After": "5"})


def _serve(h, srv, key, fn, ttl):
    def compute():
        try:
            out = fn()
        except Exception:                            # noqa: BLE001 - a failed read is a retry, never data
            return 503, b'{"error":"archive_unavailable"}'
        if isinstance(out, tuple):
            return out[0], _bytes(out[1])
        return 200, _bytes(out)
    try:
        st, body = srv.shared(key, compute, ttl=ttl, wait=WAIT_S)
    except Exception:                                # noqa: BLE001 - SharedWaitTimeout and the like
        return _unavailable(h)
    if st == 202:
        # A transient read is never stored as a five-minute result or ETag.
        return h.send(st, body, headers={"Retry-After": "3", "Cache-Control": "no-store"})
    if st == 503:
        return h.send(st, body, headers={"Retry-After": "5"})
    # review #8: the shared body goes with its once-made ETag + compressed copy (304 on If-None-Match), as the board does
    return h.send_shared(("arch",) + tuple(key), st, body, keep=ttl)


# ----------------------------------------------------------------------------------------------------------------- CS2

def _cs2_lookup(srv, q):
    import workspace_api as wa
    book, rid = q.get("book"), q.get("id")
    if book not in wa.BOOKS or not isinstance(rid, str) or not wa._ID_RE.match(rid):
        return {}, None
    # snapshot() returns a mutable publication slot. A new board can replace
    # the index and prop map between any two lookups. Pin their references.
    snap = dict(wa.snapshot(srv) or {})
    return snap, (snap.get("index") or {}).get((book, rid))


def _cs2_row(srv, q):
    return _cs2_lookup(srv, q)[1]


def _cs2_line_state(wa, row, rec=None):
    if row is None:
        return None
    # Role/letter holds can change independently of a platform's offered line.
    scout = (rec or wa.record_of(row)).get("scout") or {}
    # The global generation increments even for byte-identical rebuilds.
    # Fingerprint only the identities and evidence that can change this trace.
    return (wa.offer_rev(row), bool(scout.get("hold") or scout.get("chance_withheld")),
            scout.get("grade"), scout.get("side"), scout.get("p_side"),
            str(row.get("player_id")), str(row.get("match_id")), wa._nick(row),
            str(row.get("state")), str(row.get("graded_model")), str(row.get("graded_at")), str(row.get("lock_at")),
            str(row.get("price_higher")), str(row.get("price_lower")), str(row.get("open_line")))


def _cs2(h, srv, q, tab):
    import archive_cs2 as A
    import workspace_api as wa
    if tab == "line":
        snap, x = _cs2_lookup(srv, q)
    else:
        x = _cs2_row(srv, q)
    if x is None:
        return h.send(404, {"error": "not found"})
    rec = wa.record_of(x)
    if tab == "line":
        prop_key = (rec["event"]["id"], rec["player"]["key"], x.get("prop"), x.get("scope") or "12")
        sib_keys = tuple(snap["props"].get(prop_key, []))
        sib = [snap["index"].get(k) for k in sib_keys]
        key = ("arch_line", wa._book(x), str(x.get("id")), prop_key,
               _cs2_line_state(wa, x, rec),
               tuple((k, _cs2_line_state(wa, r, rec if r is x else None)) for k, r in zip(sib_keys, sib)))
        return _serve(h, srv, key,
                      lambda: A.line_doc(srv, x, sib), TTL["line"])
    if tab == "calls":
        deferred = q.get("defer") == "1"
        generation = A.calls_generation(x)

        def calls():
            try:
                doc = A.calls_doc(srv, x, bounded=True)
                if generation[:1] == ("ready",) and generation != A.calls_generation(x):
                    raise A.CallsPending("changed while serving")
                # The first board can arrive before its verified HLTV player
                # and event keys. Never cache a cold miss as a finished sample.
                warm = getattr(srv, "WARM_START", None)
                linking = (isinstance(warm, dict) and warm.get("finished") is False
                           and x.get("prop") in ("kills", "hs") and str(x.get("scope") or "12") in ("1", "12", "123")
                           and wa.line_type_of(x) == "standard")
                if deferred and not doc.get("as_of") and (doc.get("available") is not False or linking):
                    return 202, {"sport": "cs2", "tab": "calls", "pending": True}
                return doc
            except A.CallsPending:
                if not deferred:
                    raise
                return 202, {"sport": "cs2", "tab": "calls", "pending": True}

        return _serve(h, srv, ("arch_calls", str(x.get("player_id")), wa._nick(x), x.get("book"), str(x.get("id")),
                               str(x.get("match_id")), str(x.get("start")), x.get("prop"), x.get("scope"), wa.line_type_of(x),
                               wa.offer_rev(x), deferred, generation), calls, TTL["calls"])
    mid, _ = wa.event_id(x)
    return _serve(h, srv, ("arch_odds", mid, tuple(rec["event"]["teams"] or ())), lambda: A.odds_doc(srv, x), TTL["odds"])


# ----------------------------------------------------------------------------------------------------------------- NBA / NFL

def _sports(h, srv, q, sport, tab):
    import archive_sports as S
    return S.handle(h, srv, q, sport, tab, _serve, TTL)


def get_archive(h, srv, q, member, scratch, name):
    tab = q.get("tab") or "line"
    if not tab_on(tab):                              # umbrella or this tab's flag off, or an unknown tab: not found
        return h.send(404, {"error": "not found"})
    import workspace_api as wa
    sport = wa._sport_q(h, srv, q)
    if sport is None:
        return h.send(404, {"error": "not found"})
    if sport == "cs2":
        return _cs2(h, srv, q, tab)
    if sport in SPORTS:
        return _sports(h, srv, q, sport, tab)
    return h.send(200, {"sport": sport, "tab": tab, "available": False,
                        "reason": "The line archive covers CS2, NBA and NFL."})
