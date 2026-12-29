"""Soccer / tennis slip legs: each tracked leg's result from its own saved forecast, and the settled chance-band record that
Auto-build ranks soccer / tennis legs by (owner 2026-11-26: "add soccer & tennis to the auto builder").

Read only. Every route reads forecasts.db (expansion_forecasts.connect's store) and writes nothing. No correlated subqueries:
each read is a keyed lookup or one scan joined here (review 2026-11-27: a grouped EXISTS plan took minutes on 8,000 rows).
- /api/sports/expansion/settle?sport=&ids=<forecast ids>: the latest review of each forecast (expansion_forecasts.settle
  appends a correction as a new review, so the last one wins). An actual -> the leg settles at its own line. No actual: a review
  that says every source reported the player did not play -> "void" (the apps void a DNP pick); anything else (no review yet,
  retired, conflicting sources) has no answer and the leg stays pending, never a miss.
- /api/sports/expansion/record?sport=: settled lettered forecasts by stated chance band, one per prop (event, player, stat,
  period: its last forecast), so a moved line or a second platform counts once.
  Denominator (Codex F, 2026-12-03): the bands Auto-build ranks by count UNIQUE PROPS - one real outcome per (event, player,
  stat, period) - because quotes of one prop on two platforms share that outcome and would inflate n with perfectly
  correlated results. Every band also reports its QUOTE count (one per platform + prop + line, its last forecast, with
  that quote's own side), and the totals carry both ("forecasts" = unique props, "quotes"); a PrizePicks and an Underdog
  quote at one line stay two quotes and keep their own offered side.
  Tennis identity corrections (expansion_record_links, appended by the worker, never deleted): a relinked offer (same
  platform offer id graded under two identities) counts once, keyed to the identity it was graded under last; one real
  match listed by both tennis stores is keyed by the tour store's (event, player) when exact evidence links them.
  A link only removes a double count, never a pick (review of 00794510): each stored identity first keeps its own last
  forecast exactly as on main; when a link joins two identities' entries into one prop, the prop is represented by the
  newest entry the band can count (lettered, a stated chance in a band, settled), else the newest. The choice is by
  made_at and letter only, never by the result. Linked quotes at different lines (or a Lean on one store and a letter on
  the other) are therefore one unique-prop entry - the newest countable one - and both stay in the quote counts.
  A prop with one stored identity (all of soccer, every unlinked tennis prop) keeps main's rule unchanged.
  Rollback SOCCER_TENNIS_RECORD_DEDUPE=0 (the corrections are ignored, the table stays).
"""
from __future__ import annotations
from pathlib import Path

import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from offer_contracts import expansion_results

from . import expansion_board as boards, soccer_rank_scope as starter_rank

MAX_IDS = 120                               # workspace_sports.SETTLE_PAGE: one settler page per read
_ID = re.compile(r"^[A-Za-z0-9:_-]{1,128}$")
BANDS = ((0.50, 0.55, "50-55%"), (0.55, 0.60, "55-60%"), (0.60, 0.65, "60-65%"), (0.65, 1.0001, "65%+"))   # slip_quality.SPORT_BANDS
NO_LETTER = (None, "Lean")
RECORD_TTL = 600
# audit_1128 expsettle (record): publish() letters every board row, but members only see PrizePicks standard / Underdog
# balanced lines (workspace_expansion._eligible). A PrizePicks demon / goblin forecast (its payout is not published:
# letter_basis 'chance_payout_unknown') is never a member leg, yet as the newest forecast of a prop it displaced the
# standard line's forecast in these bands (export 1127: 35 of 635 lettered reviewed rows; every one of the 5,956
# chance_payout_unknown rows in that export is PrizePicks, and the filter is limited to PrizePicks). Underdog alternates carry a
# published multiplier and no variant in the forecast, so they cannot be told apart here (see the audit notes).
# Was default OFF (owner preview first, audit_1128): these bands feed the member expansion record and Auto-build
# ranked_chance, so the filter changes slip ranking. Codex F (2026-12-03, owner-delegated) approved it for TENNIS: default
# ON for tennis, rollback SOCCER_TENNIS_RECORD_VISIBLE=0. unpark-3-1220 (owner 2026-12-20 "No more shadow tests. I want
# actual results."): soccer default ON too - record correctness (35 of 635 lettered soccer rows were payout-unknown
# PrizePicks rows no member could take). Rollbacks: SOCCER_RECORD_VISIBLE=0 (soccer only) or SOCCER_TENNIS_RECORD_VISIBLE=0
# (both sports). Raw rows are untouched: the filter only leaves them out of the bands.
# Before/after: cs2_scout_ops/logs/repairs_1203b/tennis/PREVIEW.md (and scripts/replay_record_visible_1128.py for 1127).
MEMBER_HIDDEN_BASIS = frozenset({"chance_payout_unknown"})


def record_visible_only_on(sport="tennis"):
    """SOCCER_TENNIS_RECORD_VISIBLE '0' = old population for every sport (rollback); '1' = filter for every sport; unset /
    anything else = the per-sport default: tennis ON, soccer ON (unpark-3-1220) unless SOCCER_RECORD_VISIBLE=0."""
    v = os.environ.get("SOCCER_TENNIS_RECORD_VISIBLE")
    if v == "0":
        return False
    if v == "1":
        return True
    if sport == "soccer":
        return os.environ.get("SOCCER_RECORD_VISIBLE", "1") != "0"
    return sport == "tennis"


_RECORD = {}
_RECORD_SOURCE = {}
_RECORD_REV = {}
_REV_LOCK = threading.Lock()
_RECORD_BUSY = set()
_RECORD_LOCK = threading.Lock()
_RECORD_DONE = {}          # audit-1215 #43: sport -> Event set when the running computation ends (cold-cache waiters)
RECORD_WAIT_S = 4.0        # a cold-cache waiter's limit, under the hub's 5 s call timeout


def _reader(sport):
    """forecasts.db read-only, or None while the store does not exist yet."""
    path = boards.root(sport) / "forecasts.db"
    if not path.exists():
        return None
    c = sqlite3.connect(Path(path.as_posix()).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    c.row_factory = sqlite3.Row
    return c


def _sport(req):
    sport = req.query.get("sport")
    return sport if sport in boards.SPORTS and boards.enabled(sport) else None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _latest_reviews(c, ids, *, max_rowid=None):
    """{forecast_id: (review id, payload dict)} - the last-inserted review of each of these forecasts."""
    best = {}
    end = "" if max_rowid is None else " AND rowid<=?"
    args = ids if max_rowid is None else [*ids,max_rowid]
    for r in c.execute(f"SELECT rowid AS rid, id, forecast_id, payload FROM reviews WHERE forecast_id IN ({','.join('?' * len(ids))}){end}", args):
        b = best.get(r["forecast_id"])
        if b is None or r["rid"] > b[0]:
            best[r["forecast_id"]] = (r["rid"], r["id"], r["payload"])
    return {k: (v[1], json.loads(v[2])) for k, v in best.items()}


def results(sport, ids):
    """{forecast_id: {"actual", "void", "line", "side", "review_id", "known_at"}} for the ids with an answer (see the module note)."""
    out = {}
    c = _reader(sport)
    if c is None or not ids:
        return out
    with closing(c):
        lines = {r["id"]: json.loads(r["payload"]) for r in c.execute(f"SELECT id, payload FROM forecasts WHERE id IN ({','.join('?' * len(ids))})", ids)}
        reviews = _latest_reviews(c, ids)
    for fid, (rid, rv) in reviews.items():
        f = lines.get(fid)
        if f is None:
            continue
        actual = rv.get("actual")
        dnp = actual is None and rv.get("participation") == ["did_not_play"]
        if not _num(actual) and not dnp:
            continue
        proof = None
        if expansion_results.required(f) or "result_evidence" in rv:
            proof = expansion_results.evidence(f)
            if (not proof or proof["sport"] != sport or proof["forecast_id"] != fid
                    or rv.get("forecast_id") != fid or proof != rv.get("result_evidence")
                    or not rv.get("result_ids") or (not dnp and rv.get("participation") != ["played"])):
                continue
        out[fid] = {"actual": actual if _num(actual) else None, "void": dnp, "line": f.get("line"), "side": f.get("side"),
                    "review_id": rid, "known_at": rv.get("known_at")}
        if proof:
            out[fid]["result_evidence"] = proof
    return out


def _new_tally():
    return {name: {"wins": 0, "losses": 0, "pushes": 0, "_p": 0.0} for _, _, name in BANDS}


def _tally_add(tally, f, o, p_sink=None):
    """One row of _tally (settle-mem-1220: shared by the streamed record). 1 when it counted, else 0. p_sink(band, p),
    when given, receives a win / loss chance instead of adding it to the band's _p here (the streamed record adds them
    later in first-seen prop order, the order the in-memory scan adds them in)."""
    p = f["p"]
    if f["grade"] in NO_LETTER or not _num(p) or o not in ("over", "under", "push"):
        return 0
    band = next((name for lo, hi, name in BANDS if lo <= p < hi), None)
    if band is None:
        return 0
    t = tally[band]
    if o == "push":
        t["pushes"] += 1
        return 1
    t["wins" if o == f["side"] else "losses"] += 1
    if p_sink is None:
        t["_p"] += p
    else:
        p_sink(band, p)
    return 1


def _tally(rows, outcome):
    """{band: {wins, losses, pushes, _p}}, n counted - rows are forecast dicts (p, grade, side, id)."""
    tally = _new_tally()
    n = 0
    for f in rows:
        n += _tally_add(tally, f, outcome[f["id"]])
    return tally, n


def _countable(f, outcome):
    """_tally would count this forecast (lettered, a stated chance inside a band, settled over / under / push). Never
    looks at which side won."""
    p = f["p"]
    return (f["grade"] not in NO_LETTER and _num(p) and outcome.get(f["id"]) in ("over", "under", "push")
            and any(lo <= p < hi for lo, hi, _ in BANDS))


_SLIM = ("id", "grade", "p", "side", "made")


def _slim(f):
    """svc-1220 (SVC-1): only the fields _tally / _countable / the newest-entry rule read (id, grade, p, side, made) -
    the record scan kept a 13-field dict per unique prop AND per quote inside the web process."""
    return {k: f[k] for k in _SLIM}


# settle-mem-1220: record() used to hold the latest outcome of EVERY reviewed forecast, every unique prop and every quote in
# Python dicts inside the sports web process (0.38-1.1 KB per stored row; a ~300k-row soccer store would cross the 500 MB
# restart line). The streamed path keeps the same rules and the same numbers with memory independent of the store size:
#   1. one SQL pass, forecasts in rowid order joined to their latest review (max rowid per forecast_id, an index seek on
#      reviews_forecast), runs the same hidden / relink / link keying in Python a batch at a time and writes the slim row
#      plus its key columns to a TEMP table (temp_store=FILE: spills to a temp file, bounded page cache);
#   2. props: read back through a covering temp index (prop key, rowid), so one prop's rows arrive together in scan order -
#      the newest-entry rule and max(counted or cands) run per group exactly as before. Each counted win / loss chance is
#      parked in a second temp table under its prop's first rowid and summed per band in that order afterwards: the same
#      float additions in the same order as the in-memory scan (byte-identical "printed", not just after rounding);
#   3. quotes: the same through a (quote key, rowid) index (counts only - their chance sum is never returned).
# Key parts stay native SQLite values (never text-serialised), so None == None and 2 == 2.0 group as Python dict keys do.
# Only one batch / one group is in Python memory at a time; the corrections table (small, worker-appended) is still a dict.
# Measured (settle-mem-1220, synthetic 300k-row soccer store, Windows): peak RSS over the import baseline 272 MB -> 9 MB
# (50k rows: 47 -> 9 MB); one computation 4.5 s -> ~7-10 s at 300k (once per RECORD_TTL; others get the cached answer) and
# a transient temp file of ~86 MB. No writable temp dir = the read raises (route 503, nothing cached), never a RAM fallback.
# Rollback SOCCER_TENNIS_RECORD_STREAM=0 (the in-memory scan below, unchanged). A store without the reviews_forecast index
# (every store opened by expansion_forecasts.connect since 2026-11-26 has it) also uses the in-memory scan.
RECORD_TEMP_CACHE_KIB = 2048
_FORECAST_COLS = ("json_extract(f.payload, '$.grade') AS grade, json_extract(f.payload, '$.p_side') AS p, "
                  "json_extract(f.payload, '$.side') AS side, json_extract(f.payload, '$.made_at') AS made, "
                  "json_extract(f.payload, '$.identity.event_id') AS ev, json_extract(f.payload, '$.identity.player_id') AS pl, "
                  "json_extract(f.payload, '$.stat') AS stat, json_extract(f.payload, '$.scope') AS scope, "
                  "json_extract(f.payload, '$.letter_basis') AS basis, json_extract(f.payload, '$.platform') AS platform, "
                  "json_extract(f.payload, '$.offer_id') AS oid, json_extract(f.payload, '$.line') AS line")


def record_stream_on():
    """settle-mem-1220: default ON; SOCCER_TENNIS_RECORD_STREAM=0 = the in-memory scan (rollback)."""
    return os.environ.get("SOCCER_TENNIS_RECORD_STREAM", "1") != "0"


def _review_index(c):
    """The reviews_forecast index (forecast_id first) exists - the streamed latest-review join is a seek per forecast."""
    return c.execute("SELECT 1 FROM pragma_index_info('reviews_forecast') WHERE seqno=0 AND name='forecast_id'").fetchone() is not None


def _starter_check(c, roles, key, f, outcome, left, review_rows=None):
    # Only once the unique prop's own winner is known. Never fall back to
    # an older offer or infer a substitute from the absence of a player.
    proof = roles.get(key[0])
    if not proof or key[1] not in proof[3] or not _countable(f, outcome):
        return
    o = outcome[f["id"]]
    row = review_rows.get(f["id"]) if review_rows is not None else None
    if starter_rank.confirmed(c, proof, key, f, o, row):
        if "_removed" not in left:
            left["_removed"] = _new_tally()
        _tally_add(left["_removed"], f, o)


def _record_streamed(c, hide, links, relinked, left):
    """(tally, n, qtally, nq) with the in-memory scan's rules - see the settle-mem-1220 note. `left` is updated in place."""
    c.execute("PRAGMA temp_store=FILE")
    c.execute(f"PRAGMA temp.cache_size=-{int(RECORD_TEMP_CACHE_KIB)}")
    # rid stands in for the forecast id (unique per row; only used to look a row's outcome up). rev / rpl: the stored
    # identity, NULL when it equals the prop key's (no link moved it) - keeps the temp file small.
    c.execute("CREATE TEMP TABLE rec_rows(rid INTEGER PRIMARY KEY, kev, kpl, stat, scope, moved, rev, rpl, platform, line, "
              "grade, p, side, made, o)")
    src = c.cursor()
    src.row_factory = None
    src.execute(f"SELECT f.rowid, {_FORECAST_COLS}, json_extract(r.payload, '$.outcome') "
                "FROM forecasts f JOIN reviews r ON r.rowid = (SELECT max(x.rowid) FROM reviews x WHERE x.forecast_id = f.id) "
                "ORDER BY f.rowid")
    ins = "INSERT INTO temp.rec_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
    while True:
        batch = src.fetchmany(1000)
        if not batch:
            break
        out = []
        for rid, grade, p, side, made, ev, pl, stat, scope, basis, platform, oid, line, o in batch:
            if hide and basis in MEMBER_HIDDEN_BASIS and platform == "prizepicks":
                left["hidden"] += 1
                continue
            ident = (ev, pl)
            rel = relinked.get((platform, str(oid))) if relinked else None
            if rel and ident in rel[0]:
                ident = rel[1]                          # the same quote, graded later under another identity: one key
                left["relinked"] += 1
            kev, kpl = kk = links.get(ident, ident)
            moved = int(kk != ident)
            out.append((rid, kev, kpl, stat, scope, moved, *(ident if moved else (None, None)), platform, line, grade, p, side,
                        made, o))
        c.executemany(ins, out)
    # Covering indexes: each pass reads its rows grouped by key, rowid order inside a key, with no further sort.
    c.execute("CREATE INDEX temp.rec_prop ON rec_rows(kev, kpl, stat, scope, rid, moved, rev, rpl, grade, p, side, made, o)")
    c.execute("CREATE INDEX temp.rec_quote ON rec_rows(platform, kev, kpl, stat, scope, line, rid, grade, p, side, made, o)")
    c.execute("CREATE TEMP TABLE rec_p(kf INTEGER PRIMARY KEY, band, p)")
    rd = c.cursor()
    rd.row_factory = None

    tally, n = _new_tally(), 0
    sink = []
    roles = left.get("_roles")

    def flush_prop(first, group, gout):
        nonlocal n
        if len(group) == 1:
            f = next(iter(group.values()))
        else:
            left["linked"] += 1                         # identities joined by a link: the newest countable entry
            cands = list(group.values())
            counted = [f for f in cands if _countable(f, gout)]
            f = max(counted or cands, key=lambda f: f["made"] or "")
        if roles:
            _starter_check(c, roles, key, f, gout, left)
        n += _tally_add(tally, f, gout[f["id"]], lambda band, p: sink.append((first, band, p)))
        if len(sink) >= 1000:
            c.executemany("INSERT INTO temp.rec_p VALUES (?,?,?)", sink)
            sink.clear()

    key, first, group, gout = None, None, {}, {}
    for kev, kpl, stat, scope, rid, moved, rev, rpl, grade, p, side, made, o in rd.execute(
            "SELECT kev, kpl, stat, scope, rid, moved, rev, rpl, grade, p, side, made, o FROM temp.rec_rows INDEXED BY rec_prop "
            "ORDER BY kev, kpl, stat, scope, rid"):
        k = (kev, kpl, stat, scope)
        if first is None or k != key:
            if group:
                flush_prop(first, group, gout)
            key, first, group, gout = k, rid, {}, {}    # first: the prop's first row = its place in the scan order
        raw = (rev, rpl, stat, scope) if moved else k   # the stored identity (after a relink re-key)
        gout[rid] = o
        if raw not in group or (made or "") >= (group[raw]["made"] or ""):
            group[raw] = {"id": rid, "grade": grade, "p": p, "side": side, "made": made}
    if group:
        flush_prop(first, group, gout)
    if sink:
        c.executemany("INSERT INTO temp.rec_p VALUES (?,?,?)", sink)
    for t in tally.values():
        t["_p"] = 0.0
    for band, p in rd.execute("SELECT band, p FROM temp.rec_p ORDER BY kf"):     # the in-memory scan's summation order
        tally[band]["_p"] += p

    qtally, nq = _new_tally(), 0
    key, cur, cur_o = None, None, None
    for platform, kev, kpl, stat, scope, line, rid, grade, p, side, made, o in rd.execute(
            "SELECT platform, kev, kpl, stat, scope, line, rid, grade, p, side, made, o FROM temp.rec_rows INDEXED BY rec_quote "
            "ORDER BY platform, kev, kpl, stat, scope, line, rid"):
        k = (platform, kev, kpl, stat, scope, line)
        if cur is None or k != key:
            if cur is not None:
                nq += _tally_add(qtally, cur, cur_o)
            key = k
        elif (made or "") < (cur["made"] or ""):
            continue
        cur, cur_o = {"id": rid, "grade": grade, "p": p, "side": side, "made": made}, o
    if cur is not None:
        nq += _tally_add(qtally, cur, cur_o)
    return tally, n, qtally, nq


def record(sport):
    """{"bands": [{name, wins, losses, pushes, printed, quotes}], "forecasts": unique props, "quotes": n, "basis",
    "corrections"} - see the module note. Streamed with bounded memory by default (settle-mem-1220 note above); the
    in-memory scan below is the rollback and the reference."""
    from . import expansion_record_links as links_mod
    if not record_stream_on():
        return _record_in_memory(sport)
    c = _reader(sport)
    if c is None:
        return {"bands": [], "forecasts": 0}
    with closing(c):
        if not _review_index(c):
            streamed = None
        else:
            hide = record_visible_only_on(sport)
            dedupe = links_mod.dedupe_on()
            left = {"hidden": 0, "relinked": 0, "linked": 0}
            links, relinked, counts = links_mod.load(c) if dedupe else ({}, {}, {"identity_links": 0, "offer_relinks": 0})
            if starter_rank.enabled(sport):
                left["_roles"] = starter_rank.archive()
            streamed = _record_streamed(c, hide, links, relinked, left)
    if streamed is None:
        return _record_in_memory(sport)
    doc = _record_doc(*streamed, counts, dedupe, hide, left)
    return starter_rank.ranking(doc, left.get("_removed"), streamed[0])


def _record_doc(tally, n, qtally, nq, counts, dedupe, hide, left):
    bands = []
    for name, t in tally.items():
        k, qt = t["wins"] + t["losses"], qtally[name]
        bands.append({"name": name, "wins": t["wins"], "losses": t["losses"], "pushes": t["pushes"],
                      "printed": round(t["_p"] / k, 4) if k else None,
                      "quotes": {"wins": qt["wins"], "losses": qt["losses"], "pushes": qt["pushes"]}})
    return {"bands": bands, "forecasts": n, "quotes": nq, "basis": "unique_prop",
            "corrections": {**counts, "applied": dedupe, "hidden_filter": hide,
                            "left_out_hidden": left["hidden"], "relinked_rekeyed": left["relinked"],
                            "linked_props": left["linked"]}}


def _record_in_memory(sport):
    """The pre-settle-mem-1220 scan (rollback SOCCER_TENNIS_RECORD_STREAM=0): every reviewed forecast in Python dicts.
    Three plain scans (reviews, forecasts, the corrections table when present)."""
    from . import expansion_record_links as links_mod
    c = _reader(sport)
    if c is None:
        return {"bands": [], "forecasts": 0}
    hide = record_visible_only_on(sport)
    dedupe = links_mod.dedupe_on()
    left = {"hidden": 0, "relinked": 0, "linked": 0}      # relinked: superseded-identity forecasts keyed to the kept
    #                                                       identity; linked: props whose stored identities a link joined
    with closing(c):
        roles = starter_rank.archive() if starter_rank.enabled(sport) else {}
        # Only a legacy store without the reviews_forecast index lacks
        # cheap keyed lookups. Keep row positions in its existing scan.
        review_rows = {} if roles and not _review_index(c) else None
        outcome = {}
        for r in c.execute("SELECT rowid AS rid, forecast_id, json_extract(payload, '$.outcome') AS o FROM reviews ORDER BY rowid"):
            outcome[r["forecast_id"]] = r["o"]
            if review_rows is not None:
                review_rows[r["forecast_id"]] = r["rid"]
        links, relinked, counts = links_mod.load(c) if dedupe else ({}, {}, {"identity_links": 0, "offer_relinks": 0})
        last, quotes = {}, {}
        for f in c.execute("SELECT id, json_extract(payload, '$.grade') AS grade, json_extract(payload, '$.p_side') AS p, "
                           "json_extract(payload, '$.side') AS side, json_extract(payload, '$.made_at') AS made, "
                           "json_extract(payload, '$.identity.event_id') AS ev, json_extract(payload, '$.identity.player_id') AS pl, "
                           "json_extract(payload, '$.stat') AS stat, json_extract(payload, '$.scope') AS scope, "
                           "json_extract(payload, '$.letter_basis') AS basis, json_extract(payload, '$.platform') AS platform, "
                           "json_extract(payload, '$.offer_id') AS oid, json_extract(payload, '$.line') AS line "
                           "FROM forecasts"):
            if f["id"] not in outcome:
                continue
            if hide and f["basis"] in MEMBER_HIDDEN_BASIS and f["platform"] == "prizepicks":
                left["hidden"] += 1
                continue
            ident = (f["ev"], f["pl"])
            rel = relinked.get((f["platform"], str(f["oid"]))) if relinked else None
            if rel and ident in rel[0]:
                ident = rel[1]                          # the same quote, graded later under another identity: one key
                left["relinked"] += 1
            raw = (*ident, f["stat"], f["scope"])           # the stored identity (after a relink re-key)
            k = (*links.get(ident, ident), f["stat"], f["scope"])
            group = last.setdefault(k, {})
            if raw not in group or (f["made"] or "") >= (group[raw]["made"] or ""):
                group[raw] = slim = _slim(f)            # main's rule inside one stored identity
            else:
                slim = None
            q = (f["platform"], *k, f["line"])
            if q not in quotes or (f["made"] or "") >= (quotes[q]["made"] or ""):
                quotes[q] = slim or _slim(f)
        chosen = []
        for key, group in last.items():
            if len(group) == 1:
                selected = next(iter(group.values()))
            else:
                left["linked"] += 1
                cands = list(group.values())
                counted = [f for f in cands if _countable(f, outcome)]
                selected = max(counted or cands, key=lambda f: f["made"] or "")
            chosen.append(selected)
            if roles:
                _starter_check(c, roles, key, selected, outcome, left, review_rows)
    tally, n = _tally(chosen, outcome)
    qtally, nq = _tally(quotes.values(), outcome)
    doc = _record_doc(tally, n, qtally, nq, counts, dedupe, hide, left)
    return starter_rank.ranking(doc, left.get("_removed"), tally)


def http_settle(req):
    sport = _sport(req)
    if sport is None:
        return 404, {"error": "not found"}
    ids = [x for x in (req.query.get("ids") or "").split(",") if x]
    if not ids or len(ids) > MAX_IDS or any(not _ID.match(x) for x in ids):
        return 400, {"error": "bad ids"}
    return 200, {"sport": sport, "results": results(sport, list(dict.fromkeys(ids)))}


def http_record(req):
    """Share one current record per sport. Callers wait only when no valid answer exists."""
    sport = _sport(req)
    if sport is None:
        return 404, {"error": "not found"}
    try:
        return _record_response(sport)
    except _WrongStore:
        return 503, {"error": "record_wrong_store", "sport": sport}


class _WrongStore(ValueError):
    pass


def _record_source(sport):
    """A replaced store or a different visibility policy cannot reuse an old tally."""
    from . import expansion_record_links
    path = boards.root(sport) / "forecasts.db"
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    # Reviews (including corrected outcomes) and links are append-only. Check
    # their indexed high-water marks once after a DB/WAL change. An unrelated
    # archive or new unsettled quote must not force a large record rebuild.
    try:
        wal = Path(str(path) + "-wal").stat()
        stamp = (wal.st_ino, wal.st_size, wal.st_mtime_ns)
    except FileNotFoundError:
        stamp = None
    store = (str(path), st.st_dev, st.st_ino)
    signature = (store, st.st_size, st.st_mtime_ns, stamp)
    with _REV_LOCK:
        prior, revision = _RECORD_REV.get(sport, (None, None))
        if prior != signature:
            c = _reader(sport)
            if c is None:
                return None
            with closing(c):
                c.execute("BEGIN")
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='owner'").fetchone():
                    if [r[0] for r in c.execute("SELECT sport FROM owner")] != [sport]:
                        raise _WrongStore(sport)
                reviews = c.execute("SELECT max(rowid) FROM reviews").fetchone()[0]
                has_links = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='record_corrections'").fetchone()
                links = c.execute("SELECT max(rowid) FROM record_corrections").fetchone()[0] if has_links else None
                revision = (reviews, links)
            _RECORD_REV[sport] = signature, revision
    return (store, revision, record_visible_only_on(sport), expansion_record_links.dedupe_on(),
            starter_rank.enabled(sport))


def _record_response(sport, warm=False):
    source = _record_source(sport)
    if warm and (source is None or not record_stream_on()):
        return
    with _RECORD_LOCK:
        hit = _RECORD.get(sport) if source == _RECORD_SOURCE.get(sport) else None
        if hit is not None and time.monotonic() - hit[0] <= RECORD_TTL * (.8 if warm else 1):
            return 200, {"sport": sport, **hit[1]}
        if warm and sport in _RECORD_BUSY:
            return
        done = _RECORD_DONE.get(sport) if sport in _RECORD_BUSY else None
        mine = done is None
        if mine:
            _RECORD_BUSY.add(sport)
            done = _RECORD_DONE[sport] = threading.Event()
    if not mine:                # audit-1215 #43: no answer yet and one computing - wait for it, never a second scan
        done.wait(RECORD_WAIT_S)
        source = _record_source(sport)
        with _RECORD_LOCK:
            hit = _RECORD.get(sport) if source == _RECORD_SOURCE.get(sport) else None
        if hit is None or time.monotonic() - hit[0] > RECORD_TTL:  # it failed (nothing cached) or is still running
            return 503, {"error": "record_not_ready", "sport": sport}
        return 200, {"sport": sport, **hit[1]}
    try:
        if warm:
            # Never background-run the memory-heavy legacy fallback on an old store.
            c = _reader(sport)
            if c is None:
                return
            with closing(c):
                if not _review_index(c):
                    return
        hit = (time.monotonic(), record(sport))
        if source != _record_source(sport):
            return 503, {"error": "record_not_ready", "sport": sport}
        with _RECORD_LOCK:
            _RECORD[sport] = hit
            _RECORD_SOURCE[sport] = source
    finally:
        with _RECORD_LOCK:
            if _RECORD_DONE.get(sport) is done:        # only the computing caller clears its own flag
                _RECORD_BUSY.discard(sport)
                del _RECORD_DONE[sport]
        done.set()
    return 200, {"sport": sport, **hit[1]}


# ------------------------------------------------------------------------------------------------ admin export (read only)
# /api/sports/admin/expansion/results?sport=&after=<rowid>&limit=: every published soccer / tennis forecast with its latest review,
# oldest first, one page at a time (owner 2026-11-26 "hows the hit rates been"; audit_1121 SCHEMA.md: no GET export of published
# reviews existed). ADMIN only. Nothing is aggregated here: the reader decides the population and dedupe.
EXPORT_MAX = 2000
EVIDENCE_MAX = 25
EVIDENCE_ROW_BYTES = 32_000
EXPORT_FIELDS = ("platform", "offer_id", "stat", "scope", "line", "side", "p_side", "p_push", "grade", "units", "model_version",
                 "letter_basis", "made_at", "start", "sample")


# PG-05C. Watermarks pin inserts to both append-only ledgers, not a long-running
# SQL transaction spanning HTTP calls. The payload hash is for the stored body at
# export time (including an archive stub when present), never a forecast hash.
PAIR_MAX = 400


def _watermarks(c, through, after):
    c.execute("BEGIN")
    marks = c.execute("SELECT coalesce(max(rowid),0), (SELECT coalesce(max(rowid),0) FROM reviews) FROM forecasts").fetchone()
    if through is None:
        upper = tuple(marks)
    else:
        parts = through.split('-')
        if len(parts) != 2 or not all(p.isascii() and p.isdecimal() and len(p)<=19 for p in parts):
            raise ValueError("bad ledger positions")
        upper = tuple(map(int,parts))
    if after > upper[0] or any(n>hi for n,hi in zip(upper, marks)):
        raise ValueError("bad ledger positions")
    return upper


def _scalar(d,k):
    value = d.get(k) if isinstance(d,dict) else None
    if isinstance(value, (float,int)) or isinstance(value,str) and len(value)<=256:
        return value
    return None


def _tennis_comparison(record):
    """Only original over probabilities and side multipliers. Never export the input vector here."""
    import math

    if not isinstance(record, dict) or record.get('version') != 'tennis-sides-1':
        return
    fields = ('version', 'artifact', 'mode', 'c3', 'c6', 'live')
    payload = {k: record.get(k) for k in fields}
    artifact = payload['artifact']
    if (payload['mode'] not in ('shadow', 'c3', 'c6') or not isinstance(artifact, str)
            or len(artifact) != 12 or any(c not in '0123456789abcdef' for c in artifact)):
        return
    for field in ('c3', 'c6', 'live'):
        value = payload[field]
        if type(value) not in (int, float) or not 0 <= value <= 1:
            return
    payout = record.get('payout')
    if not isinstance(payout, dict) or not {'over', 'under'} <= payout.keys():
        return
    payload['payout'] = {k: payout[k] for k in ('over', 'under')}
    for m in payload['payout'].values():
        if m is not None and (type(m) not in (int, float) or not 0 < m < math.inf):
            return
    return payload


def _pair(g, f, review_id):
    import hashlib
    identity = f.get('identity')
    context = f.get('context_used')
    rule = f.get('scope_rule')
    player = _scalar(identity,'player_id')
    good = (isinstance(player,str) and bool(player.strip()) and _scalar(identity,'event_id') == g['event_id']
            and _scalar(identity,'competition') == g['competition'] and f.get('id') == g['id'])
    pair = {k: _scalar(f,k) for k in ('history_scope','offer_revision','projection','p_over','p_under',
        'distribution','probability_basis','grade_policy','calibrated','sport')}
    pair.update(pos=g['rid'], player_id=player, identity_ok=good, review_id=review_id,
                best_of=_scalar(context,'best_of'), surface=_scalar(context,'surface'),
                format_basis=_scalar(f.get('format_rule'),'basis'),
                extra_time=_scalar(rule,'extra_time'), scope_version=_scalar(rule,'version'),
                archived=bool(f.get('archived')), payload_sha256=hashlib.sha256(g['payload'].encode('utf-8')).hexdigest())
    return pair


def export(sport, after=0, limit=EXPORT_MAX, *, evidence=False, paired=False, through=None):
    if paired:
        if evidence or limit < 1 or after < 0:
            raise ValueError("bad paired request")
        limit = min(limit, PAIR_MAX)
    # Detailed evidence is an explicit owner-only opt-in. Bound the page before
    # reading payloads, rather than multiplying normal export traffic/memory.
    if evidence:
        limit = min(limit, EVIDENCE_MAX)
    c = _reader(sport)
    if c is None:
        if paired:
            if through not in (None, "0-0") or after:
                raise ValueError("ledger unavailable at requested position")
            return {"sport": sport, "version": "expansion-pairs-1", "through": "0-0",
                    "review_basis": "model review, book settlement unverified", "rows": [], "next": None}
        return {"sport": sport, "rows": [], "next": None}
    with closing(c):
        end, args, rev_max = "", (after, limit), None
        if paired:
            forecast_max, rev_max = _watermarks(c,through,after)
            end, args = " AND rowid<=?", (after,forecast_max,limit)
        got = c.execute(f"SELECT rowid AS rid, id, offer_key, competition, event_id, payload FROM forecasts WHERE rowid > ?{end} ORDER BY rowid LIMIT ?",
                        args).fetchall()
        reviews = {}
        ids = [g["id"] for g in got]
        for i in range(0, len(ids), 500):
            reviews.update(_latest_reviews(c, ids[i:i + 500],max_rowid=rev_max))
    rows = []
    for g in got:
        f = json.loads(g["payload"])
        rv = reviews.get(g["id"], (None, {}))[1]
        row = {k: f.get(k) for k in EXPORT_FIELDS}
        row.update(id=g["id"], offer_key=g["offer_key"], competition=g["competition"], event_id=g["event_id"],
                   thin=bool(f.get("thin_model")), lean_cap=bool(f.get("lean_cap")),
                   actual=rv.get("actual"), outcome=rv.get("outcome"), known_at=rv.get("known_at"), reviewed=bool(rv),
                   participation=rv.get("participation"), settlement_scope=f.get("settlement_scope"))
        if "offered_payout" in f:
            # tpay-1 (tennis-sample-1210): the graded side's real payout / line type saved with the forecast (a forward test
            # of letters at the payout members get); rows saved before tpay-1 carry neither key
            row.update(offered_payout=f["offered_payout"], offer_revision=f.get("offer_revision"))
        if paired:
            row.update(_pair(g,f,reviews.get(g['id'], (None, {}))[0]))
            if sport == 'tennis' and row.get('sport') == sport and row['identity_ok']:
                comparison = _tennis_comparison(f.get('tennis_sides'))
                if comparison is not None:
                    row['tennis_sides'] = comparison
        if evidence:
            import hashlib
            raw = g['payload'].encode('utf-8')
            row['evidence'] = {
                'version': 'expansion-evidence-1',
                'payload_sha256': hashlib.sha256(raw).hexdigest(),
                'missing_fields': [k for k in ('projection', 'identity', 'inputs', 'p_over', 'p_under')
                                   if k not in f or f[k] is None],
                'review_id': reviews.get(g['id'], (None, {}))[0],
                'review_basis': 'latest saved model review; not verified book settlement',
            }
            if len(raw) <= EVIDENCE_ROW_BYTES:
                # Original saved values only: no current names, odds, contexts,
                # reconstructed inputs or backdated timestamps are substituted.
                row['evidence']['forecast'] = f
            else:
                row['evidence']['omitted'] = 'saved payload exceeds evidence row byte limit'
        rows.append(row)
    if paired:
        return {"sport":sport,"version":"expansion-pairs-1","through":f"{forecast_max}-{rev_max}",
                "review_basis":"model review, book settlement unverified","rows":rows,
                "next":got[-1]["rid"] if got and got[-1]["rid"]<forecast_max else None}
    return {"sport": sport, "rows": rows, "next": got[-1]["rid"] if len(got) == limit else None}


def http_admin_results(req):
    sport = req.query.get("sport")
    if sport not in boards.SPORTS:
        return 404, {"error": "not found"}
    try:
        after, limit = int(req.query.get("after") or 0), int(req.query.get("limit") or EXPORT_MAX)
    except ValueError:
        return 400, {"error": "bad page"}
    if after < 0 or not 1 <= limit <= EXPORT_MAX:
        return 400, {"error": "bad page"}
    evidence = req.query.get('evidence', '0')
    if evidence not in ('0', '1'):
        return 400, {'error': 'bad evidence option'}
    paired = req.query.get("paired","0")
    through = req.query.get("through")
    if paired not in ('0','1') or (paired == '0' and through is not None) or (paired == '1' and evidence == '1'):
        return 400, {"error": "bad paired option"}
    if paired == '1':
        try:
            return 200, export(sport,after,limit,paired=True,through=through)
        except ValueError:
            return 400, {"error":"bad paired page"}
    return 200, export(sport, after, limit, evidence=evidence == '1')
