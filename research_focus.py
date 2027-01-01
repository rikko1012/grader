"""On-demand, revision-bound opponent and series evidence for the member card.

One optional tab request, never on the board or the initial /line path. The
source readers live in the separate research package. A failed, old, or absent
package cannot change the grade, the price or the player's normal data.
"""
import importlib.util
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import thread_time

_ALLOW = {"cs2": {"similar", "matchup", "role"}, "lol": {"similar", "matchup", "role"}, "dota": {"role"}}
_BUDGET = 125 * 1024
_LOAD = threading.BoundedSemaphore(2)
_PEER_IO = threading.BoundedSemaphore(1)
_HITS = {}
_PROVENANCE = re.compile(r"^hltv-([1-9][0-9]{0,14})$")
_HLTV_START = datetime(2026, 12, 5, tzinfo=timezone.utc)  # archive_cs2.SOURCE_SWITCH, pre-cutover IDs can be BO3.gg
_BOARD_BOOKS = ("prizepicks", "underdog")


def enabled():
    return (os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("RESEARCH_TABS_1220") != "0"
            and os.getenv("SCOUT_RESEARCH_FOCUS") != "0" and importlib.util.find_spec("research_api") is not None)


def _num(x):
    return type(x) in (float, int) and -1e8 < x < 1e8 and math.isfinite(x)


def _utc(value):
    if not isinstance(value, str):
        return None
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _tag(rec, q):
    """Return only fields already visible on the offer. Ignore member-supplied player or team names."""
    o, p, m, ev = (rec[k] for k in ("offer", "player", "market", "event"))
    tag = dict(sport=rec["sport"], book=o.get("platform"), id=o.get("offer_id"), revision=o.get("revision"),
               event=ev.get("id"), player=p.get("key"), stat=m.get("stat"), period=m.get("period"), line=o.get("line"),
               team=p.get("team"), opponent=p.get("opponent"), start=ev.get("start_utc"), lock=ev.get("lock_utc") or ev.get("start_utc"))
    if not _num(tag["line"]) or any(not tag[k] for k in ("event", "player", "stat", "period", "revision", "start")):
        return None
    if any(str(tag[k]) != q.get(k) for k in ("sport", "book", "id", "revision")):
        return None
    return tag


def _picks(ids, *, market=None, player_ids=(), peer_started=None, recheck_until=None):
    """Read one complete indexed board sample. Keep timeouts distinct from a valid empty sample."""
    if not ids:
        return []
    keys = ["hltv-" + x for x in sorted({str(i) for i in ids if re.fullmatch(r"[1-9][0-9]{0,14}", str(i))},
                                       key=int, reverse=True)[:150]]
    if not keys:
        return []
    params = list(keys)
    filters = ""
    if market is not None:
        stat, scope = market
        if stat not in ("kills", "hs") or str(scope) not in ("1", "12", "123"):
            return []
        # Reject unrelated rows before reading the larger settlement fields on a cold disk.
        filters = "AND prop=? "
        params.append(stat)
        players = sorted({int(pid) for pid in player_ids if re.fullmatch(r"[1-9][0-9]{0,14}", str(pid))})
        # Stay below SQLite's legacy 999-variable limit (150 + 2 + 750).
        # A larger roster still gets verified in full after the indexed lookup.
        if 0 < len(players) <= 750:
            filters += "AND player_id IN (" + ",".join("?" for _ in players) + ") "
            params.extend(players)
        filters += "AND scope=? "
        params.append(str(scope))
    import picklog
    path = Path(picklog.DB).resolve()
    if not path.is_file():
        if recheck_until is not None:
            raise sqlite3.OperationalError("CS2 recheck unavailable")
        return []
    if recheck_until is not None and (market is None or not 2 <= len(keys) <= 10
            or not 2 <= len(players) <= 50 or time.monotonic() >= recheck_until):
        raise sqlite3.OperationalError("CS2 recheck out of bounds")
    extended = False
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.08)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        started = time.monotonic()
        deadline = started + (.8 if market is not None else .35)
        # Only a quickly opened, small Similar sample may finish the same
        # productive SELECT on slow storage. Never spend extra time after a
        # slow opponent lookup, on the general archive, or on a stalled scan.
        small = (market is not None and peer_started is not None and 0 <= started - peer_started <= .25
                 and 2 <= len(keys) <= 10 and 2 <= len(players) <= 50
                 and os.getenv("SCOUT_CS2_PEER_IO_1231", "1") == "1")
        rows, size = [], 0
        cpu = thread_time() if small or recheck_until is not None else None
        last = started

        def expired():
            nonlocal extended
            tick = time.monotonic()
            if recheck_until is not None:
                return (tick >= recheck_until or tick - started >= 5 or thread_time() - cpu >= .25
                        or len(rows) > 200 or size > 512 * 1024)
            if tick < deadline:
                return False
            if (not small or not 2 <= len(rows) <= 200 or size > 512 * 1024
                    or tick - last > .4 or tick - started >= 2.0 or thread_time() - cpu >= .15):
                return True
            if not extended:
                extended = _PEER_IO.acquire(blocking=False)
            return not extended

        db.set_progress_handler(lambda: int(expired()), 1500)
        # A member opening a published grade sets test=0 but preserves recorded board provenance.
        # Inferred (on_board=2), private and owner test entries are not public evidence.
        names = ",CASE WHEN length(CAST(actual_maps AS BLOB)) BETWEEN 2 AND 1024 THEN actual_maps END AS actual_maps"
        sql = ("SELECT id,player_id,player,team,opponent,match_slug,match_start,logged_at,book,prop,scope,"
               "line,line_type,lambda,actual,status,test,on_board,result" + names + " FROM picks INDEXED BY picks_match "
               "WHERE match_slug IN (" + ",".join("?" for _ in keys) + ") "
               "AND line_type='standard' AND status IN ('settled','push') " + filters +
               "AND (test=2 OR (test=0 AND on_board=1)) AND book IN ('prizepicks','underdog') "
               "AND prop IN ('kills','hs') AND scope IN ('1','12','123') "
               "AND length(CAST(result AS BLOB)) BETWEEN 2 AND 8192 LIMIT 5001")
        try:
            records = db.execute(sql, params)
        except sqlite3.OperationalError as exc:
            # Older read-only archives contain only full per-map settlements.
            if str(exc) != "no such column: actual_maps":
                raise
            records = db.execute(sql.replace(names, ""), params)
        for r in records:
            size += len(r["result"]) + (len(str(r["actual_maps"])) if "actual_maps" in r.keys() else 0)
            if len(rows) == 5000 or size > 4 * 1024 * 1024:
                return []   # Never report a clipped sample.
            if expired():
                raise sqlite3.OperationalError("CS2 picks archive timed out")
            rows.append(dict(r))
            if small:
                last = time.monotonic()
        if expired():
            raise sqlite3.OperationalError("CS2 picks archive timed out")
        return rows
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT or str(exc) == "interrupted":
            raise sqlite3.OperationalError("CS2 picks archive timed out") from exc
        raise
    finally:
        if extended:
            _PEER_IO.release()
        db.close()


def _settled(p, event, scope, stat):
    """Require the saved HLTV identity and per-map evidence, as for past public calls."""
    from scope import scope_total
    try:
        evidence = json.loads(p.get("result"))
    except (TypeError, ValueError, RecursionError):
        return False
    if (not isinstance(evidence, dict) or evidence.get("source") != "hltv" or evidence.get("identity") != "hltv id"
            or str(evidence.get("hltv_match")) != event or evidence.get("rule_pending") or evidence.get("forfeited_maps")):
        return False
    pairs = evidence.get("per_map")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 5:
        return False
    maps = []
    for i, pair in enumerate(pairs, 1):
        if not isinstance(pair, list) or len(pair) != 2:
            return False
        k, hs = pair
        if type(k) is not int or not 0 <= k < 10**8 or (hs is not None and (type(hs) is not int or not 0 <= hs <= k)):
            return False
        maps.append({"number": i, "kills": k, "headshots": hs})
    value, positions = scope_total(maps, scope, stat)
    return value is not None and value == p["actual"] and evidence.get("maps_used") == positions


def _pair_evidence(R, p, event, v, stat, start):
    """The native Maps 1-2 settler writes schedule + ordered actual_maps.

    Re-prove both native formats against completed, non-forfeit HLTV
    scoreboards. Never replace conflicting or incomplete per-map proof.
    The caller already checked public provenance, identity, scope and total.
    """
    if str(p.get("scope")) != "12" or p.get("on_board") != 1 or not p.get("actual_maps"):
        return False
    from archive_cs2_pairs import pair_receipt
    evidence = pair_receipt(p.get("result"), stat, event)
    try:
        names = json.loads(p["actual_maps"])
    except (TypeError, ValueError, RecursionError, KeyError):
        return False
    if (evidence is None
            or not isinstance(names, list) or len(names) != 2 or not all(isinstance(n, str) for n in names)):
        return False
    s = evidence["schedule"]
    if (not isinstance(s, dict) or s.get("source") != f"HLTV schedule time of match {event}"
            or _utc(s.get("start_lo")) != start or _utc(s.get("start_hi")) != start):
        return False
    from platform_rules import reschedule_decision
    original = _utc(s.get("original"))
    logged = _utc(p.get("logged_at"))
    if not original or not logged or (original - logged).total_seconds() < 1800:
        return False
    policy = reschedule_decision(p["book"], original, start, start, s["source"])
    if policy["action"] != s.get("decision") or policy["verified"] is not s.get("rule_verified"):
        return False
    # PrizePicks records "unchanged" for an on-time series without a published
    # reschedule policy. Do not infer that decision for a moved series.
    if s.get("decision") == "unchanged":
        if (p["book"] != "prizepicks" or s.get("rule_verified") is not False
                or original != start or s.get("relisted") != []):
            return False
    elif s.get("decision") != "grade" or s.get("rule_verified") is not True:
        return False
    maps = [m for m in v["maps"] if isinstance(m, (list, tuple)) and len(m) >= 8 and m[0] in (1, 2)]
    if len(maps) != 2 or len(set(map(R.map_key, names))) != 2:
        return False
    for i, m in enumerate(sorted(maps, key=lambda m: m[0]), 1):
        if (type(m[0]) is not int or m[0] != i or not m[1] or m[1] in ("unknown", "default", "tbd", "forfeit")
                or R.map_key(names[i - 1]) != m[1]
                or not R._final_score(m[6], m[7]) or type(m[2]) is not int or m[2] < 0
                or (stat == "hs" and (type(m[5]) is not int or not 0 <= m[5] <= m[2] or R.verified_hs(m[2], m[5]) is None))):
            return False
        if "per_map" in evidence and evidence["per_map"][i - 1] != [m[2], m[5]]:
            return False
    return True


def _verified(R, x, od, rows, now):
    """One pregame offer per opposing player-series. Reject colliding aliases, wrong teams and legacy IDs."""
    scope, stat = str(x.get("scope")), x.get("prop")
    if scope not in ("1", "12", "123") or stat not in ("kills", "hs"):
        return {}
    opp = x.get("opp_name") or x.get("opponent")
    by = defaultdict(list)
    for v in od.get("series", []):
        if v.get("player_id") and v.get("player"):
            by[str(v["id"]), R._norm(v["player"])].append(v)
    chosen = {}
    for p in rows:
        ref = _PROVENANCE.fullmatch(str(p.get("match_slug")))
        board = p.get("test") == 2 or (p.get("test") == 0 and p.get("on_board") == 1)
        if (not board or not ref or not re.fullmatch(r"[1-9][0-9]{0,14}", str(p.get("player_id")))
                or not p.get("player") or p.get("line_type") != "standard"
                or str(p.get("scope")) != scope or p.get("prop") != stat or p.get("book") not in _BOARD_BOOKS
                or p.get("status") not in ("settled", "push") or not _num(p.get("actual"))
                or not _num(p.get("line")) or p["line"] <= 0 or not _num(p.get("lambda")) or p["lambda"] < 0
                or (p["status"] == "push") != (p["actual"] == p["line"])):
            continue
        key = (ref[1], R._norm(p["player"]))
        cohort = by.get(key)
        if not cohort or len(cohort) != 1:
            continue
        v = cohort[0]
        logged, start = _utc(p.get("logged_at")), _utc(p.get("match_start"))
        if (not start or not logged or not _HLTV_START <= logged < start < now or not v.get("date")
                or (start - logged).total_seconds() < 1800
                or start.date().isoformat() != str(v["date"])[:10] or str(v["player_id"]) != str(p["player_id"])
                or not p.get("team") or not p.get("opponent") or not R._same_team(p.get("team"), v.get("team"))
                or not R._same_team(p.get("opponent"), opp) or R._same_team(p.get("team"), opp)):
            continue
        value = R.scope_value(v["maps"], stat, scope)
        if value is None or value != p["actual"]:
            continue
        if not _settled(p, ref[1], scope, stat) and not _pair_evidence(R, p, ref[1], v, stat, start):
            continue
        order = (logged, str(p.get("id") or ""))
        if key not in chosen or order > chosen[key][0]:
            chosen[key] = (order, p)
    return {k: item[1] for k, item in chosen.items()}


def _peer_evidence(R, x, data, started, *, until=None):
    """Same evidence gates for a member read and one delayed read. No grade or offer writes."""
    pending = False
    archive_started = time.monotonic()
    archive_deadline = archive_started + .8
    try:
        # Keep the whole performance history. Only search the archive for
        # matches which can actually pass the pregame and identity checks.
        since = _HLTV_START.date().isoformat()
        eligible = [v for v in data["series"] if v.get("player_id") and str(v.get("date") or "")[:10] >= since]
        ids = {str(v["id"]) for v in eligible}
        players = {v["player_id"] for v in eligible}
        options = {"peer_started": started} if 2 <= len(ids) <= 10 and 2 <= len(players) <= 50 else {}
        if until is not None:
            if not options:
                return {}, True
            options = {"recheck_until": min(until, started + 5)}
        rows = _picks(ids, market=(x.get("prop"), str(x.get("scope"))),
                      player_ids=players, **options) if eligible else []
        now = datetime.now(timezone.utc)
        verified = _verified(R, x, data, rows, now)
    except (sqlite3.OperationalError, OSError):
        # A transient disk/lock timeout is not proof that no book listed a prop.
        # Render the official results immediately and let a visible tab retry.
        pending, verified = True, {}
    except (ValueError, OverflowError, TypeError, KeyError, sqlite3.Error):
        if until is not None:
            return {}, True
        verified = {}
    else:
        # The ordinary resolver must never accept pre-switch IDs. Only check
        # independent historical references with time left on this read.
        if data.get("team_id") and any(str(v.get("date") or "")[:10] < since for v in data["series"]):
            try:
                import cs2_peer_legacy
                # A productive small read may already have spent the original
                # 800 ms. Preserve the independent 320 ms receipt check only
                # within the request budget, including anchor and team lookup.
                if (options and verified and len(rows) <= 200 and 0 <= archive_started - started <= .25
                        and os.getenv("SCOUT_CS2_PEER_IO_1231", "1") == "1"):
                    archive_deadline = max(archive_deadline, min(started + 2.35, time.monotonic() + .32))
                if until is not None:
                    extras, pending = cs2_peer_legacy.restore(R, x, data, now, until, recheck=True)
                else:
                    extras, pending = cs2_peer_legacy.restore(R, x, data, now, archive_deadline)
                for key, pick in extras.items():
                    verified.setdefault(key, pick)
            except ImportError:
                pending = until is not None
    return verified, pending


def _peer_doc(api, srv, x, started=None):
    if started is None:
        started = time.monotonic()
    import research_cs2 as R
    opponent = x.get("opp_name") or x.get("opponent")
    data = R.opponent_rows(opponent) if opponent else {}
    if not data or not data.get("series"):
        return None
    # Cache only previously proved lines for the exact same past games.
    # Player, offer, revision and current opponent are revalidated on every
    # request in get_focus. No handler, membership or live price enters the job.
    cache, token = None, None
    if srv is not None and data.get("team_id"):
        try:
            import cs2_peer_recheck as cache
            token = cache.identity(opponent, x, data, _HLTV_START.date().isoformat())
        except (ImportError, OSError, TypeError, ValueError, KeyError, AttributeError):
            pass
    recent = cache.lookup(token) if token else None
    if recent is None:
        verified, pending = _peer_evidence(R, x, data, started)
        if token and pending:
            cache.submit(token, verified, _peer_evidence)
    else:
        verified, pending = recent
    # This tab publishes historical row prices only. Tonight's separate team
    # price feeds a top-level field discarded by _public, never these rows.
    prices = R.peer_prices()
    doc = R.similar(x, data, prices, list(verified.values()))
    if recent is not None:
        doc["_rechecked"] = True
    if pending or isinstance(prices, R.PendingPrices):
        doc["archive_pending"] = True
    import hltv_maps
    names = {}
    want = sorted(R.SCOPES[str(x["scope"])])
    for v in data["series"]:
        key = (str(v["id"]), R._norm(v.get("player") or ""))
        by_number = {m[0]: m[1] for m in v["maps"] if m[0] in want and m[1]}
        names[key] = ([hltv_maps.display(by_number[i]) for i in want]
                      if key not in names and len(by_number) == len(want) else None)
    # Number the verified series locally so that a phone can group the five
    # appearances without exposing HLTV IDs or merging same-day rematches.
    groups = {}
    for r in doc.get("rows") or []:
        key = (str(r.get("id")), R._norm(r.get("player") or ""))
        if names.get(key):
            r["maps"] = names[key]
            if key[0].isdecimal() and r.get("team"):
                r["series_group"] = groups.setdefault((key[0], r["team"]), len(groups) + 1)
        p = verified.get(key)
        if p:
            r.update(book=p["book"], at=p["logged_at"])
    return doc


def _source(api, srv, sport, tab, x, rec, entry, started=None):
    if sport == "cs2":
        return _peer_doc(api, srv, x, started) if tab == "similar" else api._cs2_tab(srv, x, tab)
    if sport == "lol":
        return api._lol_tab(srv, x, tab)
    import research_dota as dt
    if tab == "role" and not dt.gate(rec, entry):
        return dt.role(rec, entry)
    return None


def _public(doc, sport, tab, tag):
    """Do not surface internal series/player IDs or errors in a browser payload."""
    if not isinstance(doc, dict) or doc.get("sport") != sport or doc.get("available") is False:
        return None
    if tab == "similar":
        fields = ("date", "player", "team", "value", "role", "awper", "spot", "win_p", "line", "projection", "book", "at")
        if sport == "cs2":
            fields += ("maps", "series_group")
        samples = [{k: r[k] for k in fields if k in r} | ({"result": r["result"]} if r.get("result") in ("W", "L") else {})
                   for r in doc.get("rows", [])
                   if r.get("player") and _num(r.get("value")) and r.get("date")]
        if not samples:
            return None
        pending = sport == "cs2" and doc.get("archive_pending") is True
        doc = {"rows": samples[:300], "trimmed": len(samples) >= 300, "days": doc.get("window_days")}
        if pending:
            doc["archive_pending"] = True
    elif tab == "matchup":
        money, matches = doc.get("moneyline"), doc.get("record_at_odds") or {}
        if not money or not _num(money.get("p_team")) or not 0 < money["p_team"] < 1:
            return None
        if sport == "cs2":
            teams = money.get("teams")
            sides = {tag["team"], tag["opponent"]}
            if (not isinstance(teams, list) or len(teams) != 2 or len(sides) != 2 or not all(sides)
                    or set(teams) != sides or not money.get("source")):
                return None
            seen, expires = _utc(money.get("seen_at")), _utc(money.get("expires_at"))
            if not seen or not expires or not seen <= datetime.now(timezone.utc) < expires:
                return None
        history = [{k: row.get(k) for k in ("win_p", "date", "opp", "result", "score")}
                   for row in (matches.get("series") or ())[:20]]
        doc = dict(bo=doc.get("bo"), price={k: money.get(k) for k in ("source", "seen_at", "expires_at", "p_team")},
                   score=doc.get("derived_scores"), recent=history, n=matches.get("n"), won=matches.get("won"),
                   band=matches.get("band"))
    else:
        fields = ("role", "role_change", "champions", "heroes", "games", "kd", "kda", "gpm", "maps",
                  "kill_participation", "kill_share", "cs_per_min", "spot", "of", "stand_in", "wins_losses")
        doc = {k: doc[k] for k in fields if k in doc}
    return {"tab": tab, "anchor": tag, "data": doc}


def _anchor_source(h, srv, q, api, wa):
    sport = q["sport"]
    if sport == "cs2":
        x = api._cs2_row(srv, q)
        if x and str(x.get("scope")) in ("1", "12", "123") and x.get("prop") in ("kills", "hs"):
            return x, wa.record_of(x), None
    elif sport == "lol":
        x = api._lol_row(h, srv, q)
        if x and x.get("rec") and x.get("pid") and x.get("scope") in ("Map 1", "Maps 1-2", "Maps 1-3"):
            return x, x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"]), None
    elif sport == "dota":
        data = api._dota_row(h, srv, q)
        if data:
            return None, data[0], data[1]
    return None


def get_focus(h, srv, q, member, scratch, name):
    started = time.monotonic()
    import workspace_api as wa
    import research_api as api

    sport, tab = q.get("sport"), q.get("tab")
    if (not api.on() or sport not in _ALLOW or tab not in _ALLOW[sport] or wa._sport_q(h, srv, q) != sport
            or not all(isinstance(q.get(k), str) and 0 < len(q[k]) <= 200 for k in ("id", "book", "revision"))):
        return h.send(404, {"error": "not found"})
    if not srv.studio_rate_ok(member, None, bucket=_HITS, limit=60):
        return h.send(429, {"error": "card_limit"}, headers={"Retry-After": "5"})
    try:
        source = _anchor_source(h, srv, q, api, wa)
        if not source:
            return h.send(404, {"error": "not found"})
        x, rec, entry = source
        tag = _tag(rec, q)
        if not tag:
            return h.send(409, {"error": "offer_changed"})
        key = ("ws_research_focus", tab, tuple(tag.values()), rec.get("scout", {}).get("read_rev"))
        if sport == "cs2" and tab == "similar":
            x = dict(x, _archive_binding=key)

        def compute():
            if not _LOAD.acquire(blocking=False):
                return 503, b'{"error":"busy"}'
            try:
                raw = _source(api, srv, sport, tab, x, rec, entry, started)
                doc = _public(raw, sport, tab, tag)
                if not doc:
                    return 200, b'{"available":false}'
                body = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
                while len(body) > _BUDGET and tab == "similar" and len(doc["data"]["rows"]) > 10:
                    doc["data"]["rows"] = doc["data"]["rows"][:-10]
                    doc["data"]["trimmed"] = True
                    body = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
                if len(body) > _BUDGET:
                    return 503, b'{"error":"over_budget"}'
                # Never stack a fresh 40 seconds of page cache on top of a
                # delayed receipt. On the next read check its ledger stamp.
                if sport == "cs2" and tab == "similar" and (doc["data"].get("archive_pending") or raw.get("_rechecked")):
                    return 200, body, 1
                return 200, body
            finally:
                _LOAD.release()

        status, body = srv.shared(key, compute, ttl=40 if tab == "similar" else 20, wait=3)
        if status == 200 and tab == "matchup":
            now = datetime.now(timezone.utc)
            expires = _utc(json.loads(body).get("data", {}).get("price", {}).get("expires_at"))
            lock = _utc(tag["lock"])
            if not lock or lock <= now or sport == "cs2" and (not expires or expires <= now):
                body = b'{"available":false}'
    except Exception:  # optional readers may be unavailable while the two services are deploying
        return h.send(503, {"error": "research_unavailable"}, headers={"Retry-After": "5"})
    return h.send(status, body, headers={"Cache-Control": "private, no-store"})
