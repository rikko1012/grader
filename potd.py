"""POTD - Pick of the Day, one per sport per Central-time day (owner 2026-12-09: "Add a POTD tab to each sport like how we post
POTD's on x and TikTok"). Display + a frozen record only: nothing here grades, stakes, logs a forecast or settles anything of its own.

How a POTD is chosen (a FIXED rule, never hand-picked; RULE below is the member wording):
  1. The sport's own board, as members see it (the workspace snapshot each adapter already keeps): PrizePicks standard lines only
     (owner 2026-10-20: posts use PrizePicks lines), the board's own side, that side offered now, a letter grade (never Lean or a
     held / withheld / contained row), a stake above 0 on both the model and member record, a chance under 95% (the slip pool's degenerate guard), and a match that
     starts on that Central day and has not started.
  2. Prefer an unrestricted model allocation, then the estimated outright win chance, start and forecast id. A CS2
     leg uses its own settled stat/side/period evidence, when available. The number displayed is the original model estimate.
  3. The first candidate in that order that passes the same saved-forecast check a tracked pick passes (workspace_api._check_one: a
     saved forecast of exactly this line and side, its grade = the board's, the line still offered, not started); for CS2 also
     posts.drafts (the /admin/post_drafts.json rules: the saved letter is the letter its own estimate earns). A candidate whose check
     could not answer (a retry problem: slots busy, forecast still being written, feed stale) or whose row changed under the check
     (moved / gone / read changed) ENDS the pass with nothing frozen - a transient failure never hands the day to a lower line; the
     next pass reads the board again. A lasting "no" moves on to the next candidate and is remembered (per row state, NO_TTL), so a
     pass checks at most CHECK_BUDGET new candidates and the walk resumes on the next pass without skipping any.
  4. Chosen once: the first background pass at or after 2 h before that sport's first match of that Central day (or the first pass
     after it at which a line qualifies), then FROZEN for the day in DATA_DIR/potd.json (+ potd.json.bak, the last good copy). It
     never changes as the board moves; a later line move or pull changes nothing on the card (definite facts only: no "line moved"
     label). The in-memory store changes only after the write succeeds; a store that cannot be read is never replaced blind, and when
     neither copy parses, the current Central day gets no pick (a day's pick is never chosen twice).

Outcome: the same settlement a tracked pick uses (CS2: the pick log row through slip_batches.leg_result_from_picks; LoL / NBA / NFL /
soccer / tennis: that adapter's settle(), the reader the receipt settler uses). Shown once final: W / L / Push / Void. A CS2 result
the pick log takes back (the receipt settler's REOPENED) is cleared here too; the other sports' receipts keep their last result when
the reader has none (workspace_store._settle_sport), and so does the POTD. No units, no
returns, no running record or totals (owner removed the member Results page and hypothetical returns).

Dota: no letters until DOTA-REL-1 passes and no saved-forecast check or settlement reader exists for it, so it has no POTD and is
left out of the answer (no tab, no placeholder promising one) while it has no frozen pick.

Performance: one daemon thread (forever) does every read and the freeze, every TICK_S; a request only reads the in-memory store
through a shared cached body (workspace_api.get_potd). Flag SCOUT_POTD (server.DEFAULT_ON); "0" = no route, no script, no thread work."""
import json
import os
import re
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

import offer_sizing
import posts

VERSION = "potd-1"
SPORTS = ("cs2", "lol", "dota", "nba", "nfl", "soccer", "tennis")
LABEL = {"cs2": "CS2", "lol": "LoL", "dota": "Dota 2", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis"}
BOOK = "prizepicks"
LEAD_S = 2 * 3600                  # chosen 2 h before the sport's first match of the day
START_GAP_S = 120                  # a line starting within 2 minutes is not chosen (slip_quality.LEAD_S)
DEGENERATE_P = 0.95                # slip_quality.DEGENERATE_P
CHECK_BUDGET = 40                  # NEW saved-forecast checks per sport per pass (a lasting "no" is remembered; the walk resumes)
NO_TTL = 900                       # a remembered lasting "no" is checked again after this (same row state)
TRANSIENT = ("moved", "gone", "display_mismatch")    # the row changed between the board read and its check: read the board again
#                                                     ("gone" only when the row left the snapshot: a refusal on a row still there lasts)
TICK_S = 300
FIRST_TICK_S = 90
RECENT_N = 7
KEEP_N = 30                        # frozen picks kept per sport (bounded store)
MOVED_FOR_S = 12 * 3600             # an open pick's start still follows its match this long after the start it was written with
SETTLE_FOR_S = 4 * 86400           # a final result is re-read this long after the start (a corrected settlement follows)
BODY_TTL = 60
CHICAGO = "America/Chicago"
RULE = ("Up to one standard PrizePicks line per sport each day. We check for a saved grade and a positive stake. "
        "Unrestricted picks come first, then the estimated chance of an outright win. CS2 uses settled results for the same "
        "stat, side and map count. We exclude estimates of 95% or more. Picks stay fixed once posted.")
_CLASSIC_RULE = ("The highest graded PrizePicks estimate below 95% with a positive stake. Picks stay fixed once posted.")
_SCAN = {}  # Most recent worker observations for today and tomorrow. Member reads never fetch a board.


def evidence_on():
    return os.environ.get("SCOUT_POTD_EVIDENCE", "1") != "0"


def _clock(sport):
    return "standard-v2-" + sport if evidence_on() else sport

BANNED = re.compile(r"hit rate|unconfirmed|not confirmed|unverified|line moved", re.I)

_LOCK = threading.Lock()
_STORE = {"loaded": False, "doc": None, "gen": 0}
_NO = {}                              # (sport, day) -> {row state: expiry} - lasting check failures, bounded to the open days
STATUS = {"passes": 0, "last_at": None, "errors": 0, "last_error": None, "frozen": 0, "settled": 0, "checks": 0}


def enabled():
    return os.environ.get("SCOUT_POTD", "").strip() == "1"


# ------------------------------------------------------------------------------------------------------------ time

def _tz():
    from zoneinfo import ZoneInfo
    return ZoneInfo(CHICAGO)          # raises when the zone is missing: no POTD rather than a UTC day


def _ts(s):
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def ct_day(t):
    """'2026-12-09': the Central-time date of an aware datetime."""
    return t.astimezone(_tz()).date().isoformat()


def when_ct(start):
    return posts._central(start)


# ------------------------------------------------------------------------------------------------------------ store

def path():
    import workspace_api
    return workspace_api.data_dir() / "potd.json"


def _empty():
    return {"v": 1, "picks": {}, "first": {}, "lost": None}


def _bak():
    return path().with_suffix(".json.bak")


def _parse(p):
    """A store doc from one file -> doc; FileNotFoundError when missing; ValueError when it does not parse as a store."""
    d = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(d, dict) or not isinstance(d.get("picks"), dict):
        raise ValueError("not a POTD store")
    return {"v": 1, "picks": {k: v for k, v in d["picks"].items() if k in SPORTS and isinstance(v, list)},
            "first": d.get("first") if isinstance(d.get("first"), dict) else {}, "lost": d.get("lost")}


def _load():
    """The store. A file that cannot be READ (an I/O error) is not loaded: an empty view is answered and the next call tries again, so
    nothing is chosen over it. A file that does not PARSE is kept aside and the last good copy (.bak) is used; when neither parses,
    the current Central day is marked lost (no pick is chosen for it, since one may already have been posted)."""
    if _STORE["loaded"]:
        return _STORE["doc"]
    p, bad = path(), False
    for f in (p, _bak()):
        try:
            doc = _parse(f)
        except FileNotFoundError:
            continue
        except ValueError:                             # UnicodeDecodeError / JSONDecodeError included
            traceback.print_exc()
            bad = True
            try:
                f.replace(f.with_name(f.name + ".bad-%d" % int(time.time())))
            except OSError:
                pass
            continue
        except OSError:
            traceback.print_exc()
            return _empty()                            # not loaded: no choice is made over an unread store
        if f != p:
            _try_write(p, doc)                         # the last good copy becomes the store file again
        _STORE.update(loaded=True, doc=doc)
        return doc
    doc = _empty()
    if bad:
        try:
            doc["lost"] = ct_day(datetime.now(timezone.utc))
        except Exception:                              # noqa: BLE001 - no time zone: tick() chooses nothing anyway
            pass
        _try_write(p, doc)
    _STORE.update(loaded=True, doc=doc)
    return doc


def _write(p, raw):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(raw, encoding="utf-8")
    os.replace(tmp, p)


def _try_write(p, doc):
    try:
        _write(p, json.dumps(doc, separators=(",", ":"), default=str))
    except OSError:
        traceback.print_exc()


def _save(doc):
    """Write doc (the store file, then its .bak copy) and only then make it the in-memory store. A failed write raises and leaves the
    in-memory store as it was, so nothing unsaved is ever shown or treated as frozen."""
    raw = json.dumps(doc, separators=(",", ":"), default=str)
    _write(path(), raw)
    try:
        _write(_bak(), raw)
    except OSError:
        traceback.print_exc()                          # the main file is written; the copy follows on the next save
    _STORE["doc"] = doc
    _STORE["gen"] += 1


def _copy(doc):
    return json.loads(json.dumps(doc, default=str))


def reset():
    """Tests: forget the in-memory copy (the file is the truth) and the remembered check answers."""
    with _LOCK:
        _STORE.update(loaded=False, doc=None, gen=_STORE["gen"] + 1)
        _NO.clear()
        _SCAN.clear()


def gen():
    return _STORE["gen"]


def picks(sport):
    with _LOCK:
        return [dict(p) for p in (_load()["picks"].get(sport) or [])]


def _frozen(doc, sport, day):
    return next((p for p in doc["picks"].get(sport) or [] if p.get("day") == day), None)


def _closed(doc, day):
    return bool(doc.get("lost")) and day <= doc["lost"]


def can_choose(day):
    """False while the store is not loaded, or for a day whose pick may have been lost with an unparseable store."""
    with _LOCK:
        doc = _load()
        return bool(_STORE["loaded"]) and not _closed(doc, day)


def freeze(sport, pick):
    """Write one POTD for (sport, day) unless that day already has one (first write wins: the day's pick never changes). The pick is
    in the store only once it is on disk."""
    with _LOCK:
        doc = _load()
        if not _STORE["loaded"] or _frozen(doc, sport, pick["day"]) or _closed(doc, pick["day"]):
            return False
        new = _copy(doc)
        rows = (new["picks"].get(sport) or []) + [pick]
        rows.sort(key=lambda p: p["day"])
        new["picks"][sport] = rows[-KEEP_N:]
        _save(new)
        STATUS["frozen"] += 1
        return True


def _update(sport, day, **fields):
    with _LOCK:
        doc = _load()
        p = _frozen(doc, sport, day)
        if not _STORE["loaded"] or p is None or all(p.get(k) == v for k, v in fields.items()):
            return False
        new = _copy(doc)
        _frozen(new, sport, day).update(fields)
        _save(new)
        return True


def _first_start(sport, day, seen):
    """The earliest start seen for this sport's day (kept, so a started match leaving the board never moves the window later)."""
    with _LOCK:
        doc = _load()
        old = (doc["first"].get(sport) or {}).get(day)
        if _STORE["loaded"] and seen is not None and (old is None or seen < old):
            new = _copy(doc)
            f = new["first"].setdefault(sport, {})
            f[day] = seen
            for d in sorted(f)[:-6]:                    # bounded: the last few days only
                f.pop(d, None)
            _save(new)
            return seen
        return old


# ------------------------------------------------------------------------------------------------------------ the board

def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def printed_p(rec):
    """The chance members see on the board's side (pb-2: an NBA whole line's chance excluding pushes where the board prints it)."""
    sc = rec.get("scout") or {}
    sh = sc.get("shown")
    if isinstance(sh, dict) and sh.get("basis") == "excl_push" and _num(sh.get("p_side")):
        return sh["p_side"]
    side = sc.get("side")
    p = sc.get("p_over") if side == "over" else sc.get("p_under") if side == "under" else None
    return p if _num(p) else sc.get("p_side") if _num(sc.get("p_side")) else None


def raw_p(rec, side):
    sc = rec.get("scout") or {}
    return sc.get("p_over") if side == "over" else sc.get("p_under")


def _letter(g):
    return isinstance(g, str) and bool(g) and g.strip().lower() not in ("lean", "held", "no lean")


def staked(sport, sc):
    # Every sport has the same binding minimum. A legacy display floor cannot authorize a post.
    import units_all
    return units_all.approved(sc)


def exclusion(sport, rec, now, day):
    """None when this board record can be the sport's POTD for Central day `day`, else the reason it cannot."""
    sc, offer, m, ev = rec.get("scout") or {}, rec.get("offer") or {}, rec.get("market") or {}, rec.get("event") or {}
    if offer.get("platform") != BOOK:
        return "platform"
    if (m.get("line_type") or "standard") != "standard":
        return "line_type"
    if (rec.get("state") or {}).get("kind", "ok") != "ok" or sc.get("hold") or sc.get("letter_held") or sc.get("chance_withheld"):
        return "held"
    if __import__("self_audit").held_record(sport, rec):
        return "held"                                  # sa-1221: the self-audit holds this line (no hold = no change)
    if sc.get("ga"):                                # ga-1 (owner 2026-12-21, letters only): an opened letter is never a POTD
        return "stake"
    if rec.get("research_only") and sport == "dota":
        return "grade"
    if not _letter(sc.get("grade")):
        return "grade"
    if sport == "cs2" and (sc.get("validation") or {}).get("kind") != "live":
        return "grade"
    if (sc.get("offer_fact") or {}).get("actionable") is False:
        return "side"
    side = sc.get("side")
    if side not in ("over", "under") or not (offer.get(side) or {}).get("offered"):
        return "side"
    if sport in ("soccer", "tennis") and not rec.get("slip_ok"):
        return "settle"
    if not staked(sport, sc):
        return "stake"
    p = printed_p(rec)
    if not _num(p) or not 0 < p < DEGENERATE_P:
        return "chance"
    push = sc.get("p_push")
    if push is not None and (not _num(push) or not 0 <= push < 1):
        return "chance"
    start = _ts(ev.get("lock_utc")) or _ts(ev.get("start_utc"))
    if ev.get("status") == "started" or start is None or (start - now).total_seconds() < START_GAP_S:
        return "started"
    if ct_day(start) != day:
        return "day"
    if offer_sizing.selection_enabled():
        import workspace_api
        # This snapshot predates the member view. Check the same offer and
        # side before ranking, while preserving the saved forecast verbatim.
        seen = workspace_api._recommendation_scout(sport, rec, side, now)
        if not staked(sport, seen):
            return "stake"
    return None


def board(srv, sport):
    """(snapshot, [(index key, record)]) of the sport's PrizePicks rows, read from the snapshot the board already keeps."""
    import workspace_api
    if sport == "cs2":
        snap = workspace_api.snapshot(srv)
    elif sport == "lol":
        snap = workspace_api._adapter("lol").snapshot(srv)
    elif sport in ("soccer", "tennis") and os.environ.get(f"SCOUT_{sport.upper()}_ENABLED") != "1":
        return None, []
    else:
        snap = workspace_api._adapter(sport).snapshot(srv, sport)
    if not snap or not snap.get("index"):
        return snap, []
    out = []
    for (book, rid), x in list(snap["index"].items()):
        if book != BOOK:
            continue
        try:
            rec = workspace_api.record_of(x) if sport == "cs2" else x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append(((book, rid), rec))
    return snap, out


def _fid(sport, srv, x):
    """The saved forecast id of an index row (the tie-break after start time), '' when it has none, or None when it could not be
    read just now (a CS2 forecast read that is busy or still being written): the tie cannot be ordered on this pass."""
    try:
        if sport == "cs2":
            import workspace_api
            fc = workspace_api.forecast_for(srv, x) or {}
            if fc.get("state") not in ("ok", "none"):
                return None
            return str(fc.get("id") or "")
        if sport in ("soccer", "tennis"):
            return str((x.get("forecast") or {}).get("id") or "")
        return str(x.get("fid") or "")
    except Exception:                                  # noqa: BLE001
        return None


def fid_key(f):
    """Forecast ids in numeric order ('999' before '1000'); a non-numeric id after every numeric one, an unknown id last."""
    f = str(f or "")
    return (0, int(f), "") if f.isdigit() else (1, 0, f) if f else (2, 0, "")


def _start_of(rec):
    ev = rec.get("event") or {}
    return _ts(ev.get("lock_utc")) or _ts(ev.get("start_utc"))


def _rank_details(rec, table):
    """Return outright win mass and the matching record. Never turn a team price into a player probability."""
    import slip_quality as sq
    sc, m = rec["scout"], rec["market"]
    p = printed_p(rec)
    push = sc.get("p_push") or 0.0
    if sq.cs2_decided(rec):
        # P1 is fitted on the original no-push forecasts, before any display correction.
        group = ((table or {}).get("cs2_periods") or {}).get(m.get("period"))
        prior = sc.get("p_raw")
        if not (_num(prior) and 0 < prior < 1):
            prior = p
        if group:
            adjusted, band = sq.ranked_chance("cs2", m.get("stat"), sc["side"], prior, 0, False, group, exact_anchor=p)
            return adjusted * (1 - push), band
        return p * (1 - push), None
    if rec["sport"] in ("soccer", "tennis", "dota"):
        return p * (1 - push), None
    raw = raw_p(rec, sc["side"])
    return (raw if _num(raw) else p), None


def selection_evidence(rec, table, eligible, rank):
    sc = rec["scout"]
    win, band = _rank_details(rec, table)
    details = {"policy": "potd-evidence-2", "eligible": eligible, "rank": rank,
               "restricted": bool(sc.get("stake_reason")), "ranking_p": round(win, 6),
               "p_push": sc.get("p_push"), "model_version": sc.get("model_version"),
               "read_rev": sc.get("read_rev"), "revision": rec["offer"].get("revision")}
    if band:
        details.update(group_n=band["n"], group_hits=band.get("observed"), group_events=band.get("matches"))
    h = (rec.get("history") or {}).get("l10") or {}
    if isinstance(h, dict):
        counts = [h.get(k) for k in ("over", "under", "push")]
        if (all(type(n) is int and n >= 0 for n in counts) and 0 < sum(counts) <= 10
                and sum(counts) == h.get("n") and counts[0] + counts[1]):
            details.update(support=h[sc["side"]], decisions=counts[0] + counts[1], pushes=counts[2])
    return details


def _tie(rec, table=None):
    if not evidence_on():
        return (-printed_p(rec), _start_of(rec))
    win, _ = _rank_details(rec, table)
    return (bool(rec["scout"].get("stake_reason")), -win, _start_of(rec))


def ranked(sport, items, now, day, table=None):
    """A stable order that never changes the member's grade, probability or allocation."""
    out = []
    for key, rec in items:
        try:
            if exclusion(sport, rec, now, day) is not None:
                continue
            if evidence_on() and offer_sizing.selection_enabled():
                # The offer check already vets the original forecast. The
                # adjusted ranking must also clear the same price on a
                # decided result, even when only one candidate remains.
                ref = offer_sizing.reference(rec, rec["scout"]["side"])
                win, _ = _rank_details(rec, table)
                mass = 1 - (rec["scout"].get("p_push") or 0.0)
                if not ref or not _num(win) or win > mass + 1e-6 or win <= mass * (ref[0] + 5e-7):
                    continue
            out.append((key, rec))
        except (KeyError, TypeError, AttributeError, ValueError):
            continue
    out.sort(key=lambda kr: _tie(kr[1], table) + (str(kr[1]["offer"].get("offer_id")),))     # exclusion() guarantees a parsed start
    return out


def in_order(srv, sport, snap, cands, table=None):
    """The candidates in the rule's full order, then forecast id (numerically) inside an exact tie.
    Forecast ids are read lazily, for a tie group only when the walk reaches it. A tie whose ids could not be read yields None (the
    caller ends the pass: the order is not known)."""
    idx = (snap or {}).get("index") or {}
    i = 0
    while i < len(cands):
        j = i + 1
        while j < len(cands) and _tie(cands[j][1], table) == _tie(cands[i][1], table):
            j += 1
        group = cands[i:j]
        if len(group) > 1:
            ids = [_fid(sport, srv, idx.get(k) or {}) for k, _ in group]
            if any(f is None for f in ids):
                yield None
                return
            group = [kr for _, _, kr in sorted(((fid_key(f), str(kr[1]["offer"].get("offer_id")), kr) for f, kr in zip(ids, group)),
                                               key=lambda t: t[:2])]
        yield from group
        i = j


def leg_of(rec):
    side = rec["scout"]["side"]
    return {"id": "potd", "sport": rec["sport"], "book": rec["offer"]["platform"], "row_id": str(rec["offer"]["offer_id"]), "side": side,
            "line": rec["offer"]["line"], "rev": rec["offer"].get("revision"), "read_rev": rec["scout"].get("read_rev"),
            "shown_p": raw_p(rec, side), "team": rec["player"].get("team"), "player": rec["player"].get("name"), "event": str(rec["event"]["id"])}


def failure(res):
    """'retry' when the check could not answer or the row changed between the board read and the check (read the board again next
    pass), 'no' for a lasting reason (no saved forecast of this exact line, pick closed, side not offered, ...)."""
    probs = (res or {}).get("problems") or []
    if not probs:
        return "retry"
    for p in probs:
        if p.get("retry") or p.get("code") in ("moved", "display_mismatch"):
            return "retry"
        if p.get("code") == "gone" and res.get("current") is None:
            return "retry"                             # the row left the snapshot after the board read
    return "no"


def verify(srv, sport, rec, now, snap=None):
    """The same saved-forecast check a tracked pick passes -> (state, check result, CS2 draft or None); state is 'ok', 'no' (a lasting
    reason: the next candidate is checked) or 'retry' (the check could not answer: the pass ends with nothing chosen). CS2 checks
    against `snap`, the same board the candidates were ranked from."""
    import workspace_api
    if sport == "dota" or (sport != "cs2" and not hasattr(workspace_api._adapter(sport), "check_leg")):
        return "no", None, None
    leg = leg_of(rec)
    if sport == "cs2":
        snap = snap if snap is not None else workspace_api.snapshot(srv)
        if snap is None:
            return "retry", None, None
    else:
        snap = None
    STATUS["checks"] += 1
    res = workspace_api._check_one(srv, leg, snap, {}, now, None, automated=True)     # ga-guards-1221: Grader's own pick
    if not res or not res.get("ok"):
        return failure(res), res, None
    if offer_sizing.selection_enabled():
        import units_all
        # The adapter may have read a newer snapshot. A research leg can
        # still qualify for Auto-build at 0U but can never be the daily pick.
        if not staked(sport, rec.get("scout")) or not units_all.positive(res.get("_recommendation_units")):
            return "no", res, None
    if sport != "cs2":
        return "ok", res, None
    import picklog
    x, fc = res["_x"], res["_fc"]
    # Slip revisions omit the cap, projection and push mass. A concurrent
    # snapshot refresh can change them after the board was ranked.
    checked = workspace_api.record_of(x)
    if any(checked.get(k) != rec.get(k) for k in ("key", "event", "player", "scout", "history", "state")):
        return "retry", res, None
    # The schedule fallback leaves match_slug empty. The saved check and
    # settlement use the exact HLTV key. Give the draft reader that key too,
    # without changing the board or matching a rematch by team or start.
    slug = workspace_api._slug_of(x)
    if not x.get("match_slug"):
        mid = re.fullmatch(r"hltv-([0-9]+)", slug or "")
        if not mid or rec["event"]["id"] != "hltv:" + mid.group(1):
            return "no", res, None
        x = dict(x, match_slug=slug)
    drafts = posts.drafts([x], BOOK, picklog.DB, now=now).get("drafts") or []
    if len(drafts) == 1 and drafts[0]["pick_id"] == fc["pick_id"]:
        draft = drafts[0]
        if draft["forecast_id"] != fc["id"]:
            return "retry", res, None
        if draft["side"] == x.get("side") and float(draft["line"]) == float(rec["offer"]["line"]):
            return "ok", res, draft
        return "no", res, None
    # The draft is a second, uncached read. A changed side or letter can
    # leave it empty. Only remember a rejection if the checked forecast
    # is still current. This also keeps a different owner test out.
    fresh = workspace_api._fc_read(srv, x)[1]
    if (fresh.get("state") != "ok" or fresh.get("pick_status") != "open"
            or fresh.get("pick_id") != fc["pick_id"] or fresh.get("id") != fc["id"]):
        return "retry", res, None
    return "no", res, None


def settle_ref(sport, rec, res):
    """What the existing settlement reader needs for this exact pick (the same fields Track saves on a receipt)."""
    import workspace_api
    x = res["_x"]
    leg = leg_of(rec)
    if sport == "cs2":
        fc = res.get("_fc") or {}
        return {"kind": "picklog", "pick_id": fc.get("pick_id"), "forecast_id": fc.get("id"), "nick": workspace_api._nick(x),
                "prop": x.get("prop"), "scope": x.get("scope") or "12", "match_slug": workspace_api._slug_of(x), "line": x.get("line"),
                "side": "More" if leg["side"] == "over" else "Less"}
    mod = workspace_api._adapter(sport)
    f = mod.receipt_fields(x, leg, res, {}) if sport == "lol" else mod.receipt_fields(x, leg, sport, res, {})
    return {"kind": "reader", "settle_key": f["settle_key"], "ref": f["settle_ref"], "start_utc": f.get("start_utc"),
            "forecast_id": f.get("forecast_id")}


# ------------------------------------------------------------------------------------------------------------ card text

def _fmt(x):
    if not _num(x):
        return None
    return f"{x:g}" if float(x).is_integer() else f"{x:.1f}"


def _clean(s):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return "" if not s or BANNED.search(s) else s


def read_line(rec, doc):
    """One line from the grader's own saved numbers: its projection against the line, and (where the forecast's saved inputs carry
    effects) the input that moved the projection most. Never a hit rate, a chosen window or an H2H record."""
    sc, line = rec.get("scout") or {}, rec["offer"].get("line")
    gi = (doc or {}).get("grade_inputs") if isinstance(doc, dict) else None
    proj = sc.get("projection")
    if not _num(proj) and isinstance(gi, dict):
        proj = gi.get("projection")
    out = f"Projection {_fmt(proj)} against the {_fmt(line)} line" if _num(proj) and _num(line) else ""
    best = None
    for f in ((gi or {}).get("factors") or []) if isinstance(gi, dict) else []:
        if isinstance(f, dict) and f.get("live") and _num(f.get("effect")) and _clean(f.get("label")):
            if best is None or abs(f["effect"]) > abs(best["effect"]):
                best = f
    if best is not None:
        val = _clean(best.get("value"))
        bit = f"biggest input: {_clean(best['label'])}" + (f" ({val})" if val else "")
        out = f"{out}; {bit}" if out else bit[0].upper() + bit[1:]
    return (out + ".") if out else None


def maps_of(sport, rec, x):
    """CS2 only: the map names once the veto is confirmed for every map the line counts (Map 1 / Maps 1-2), else None."""
    if sport != "cs2":
        return None
    try:
        import workspace_api
        v = workspace_api._veto(x)
    except Exception:
        return None
    if not isinstance(v, dict) or not v.get("confirmed"):
        return None
    need = {"map1": ("map1",), "maps12": ("map1", "map2"), "maps13": ("map1", "map2", "map3")}.get(rec["market"].get("period"))
    if not need:
        return None
    by = {c.get("key"): c.get("name") for c in v["confirmed"] if isinstance(c, dict)}
    names = [by.get(k) for k in need]
    return names if all(names) else None


def stat_words(p):
    stat = p.get("stat_label") or p.get("stat") or ""
    per = p.get("period_label") or ""
    return f"{stat} ({per})" if per and p.get("period") not in ("full_game",) and per.lower() not in ("full game", "full match") else stat


def post_text(p):
    """The X post (the POTD template with posts.py's rules: 'model estimate', never a hit rate, posts.FOOTER, X's 280 weighted)."""
    side = "Over" if p["side"] == "over" else "Under"
    head = f"POTD: {p['player']} {side} {_fmt(p['line'])} {stat_words(p)}"
    maps = f"Maps: {' / '.join(p['maps'])}" if p.get("maps") else ""
    proj = f" · proj {_fmt(p['projection'])}" if _num(p.get("projection")) else ""
    grader = f"Grader: {p['grade']} · {p['p'] * 100:.1f}% model estimate{proj}"
    read = f"Read: {p['read']}" if p.get("read") else ""
    # too long for X with its biggest input: the projection-against-the-line half alone, never cut mid-thought
    short = f"Read: {p['read'].split(';', 1)[0].rstrip('.')}." if p.get("read") and ";" in p["read"] else ""
    game = f"{p['team']} vs {p['opponent']}" if p.get("team") and p.get("opponent") else p.get("matchup")    # the card's order
    who = ", ".join(x for x in (game, when_ct(p.get("start_utc"))) if x)
    tail = f"{who} (PrizePicks)." if who else ""
    for parts in ((head, maps, grader, read, tail), (head, maps, grader, read), (head, maps, grader, short, tail), (head, maps, grader, short),
                  (head, maps, grader, tail), (head, maps, grader), (head, grader)):
        t = "\n".join(x for x in parts if x) + "\n" + posts.FOOTER
        if posts.x_len(t) <= posts.X_LIMIT:
            return t
    return "\n".join((head, grader)) + "\n" + posts.FOOTER


def build_pick(srv, sport, day, rec, res, draft, now):
    import workspace_api
    x = res["_x"]
    ref = settle_ref(sport, rec, res)
    doc = None
    try:
        got = workspace_api._line_for(srv, sport, BOOK, str(rec["offer"]["offer_id"]))
        if got and got[0] == 200:
            # Optional line details have their own cache. A new or stale
            # explanation must never ride along with the checked projection.
            detail = json.loads(got[1])
            row = detail["record"]
            if (ref.get("forecast_id") and detail["forecast"]["id"] == ref["forecast_id"]
                    and row["key"] == rec["key"] and _row_state(row) == _row_state(rec)):
                doc = detail
    except Exception:                                  # the read line is optional; the pick is not
        doc = None
    sc, side = rec["scout"], rec["scout"]["side"]
    p = draft["chance"] if draft else printed_p(rec)
    units = sc.get("units")
    if "_recommendation_units" in res:
        import units_all
        units = min(units, units_all.model_units(sc), res["_recommendation_units"])
    pick = {"v": VERSION, "sport": sport, "day": day, "frozen_at": now.isoformat(timespec="seconds"), "platform": BOOK,
            "player": rec["player"].get("name"), "player_id": rec["player"].get("id"), "player_key": rec["player"].get("key"),
            "team": rec["player"].get("team") or "", "opponent": rec["player"].get("opponent") or "", "matchup": rec["event"].get("label") or "",
            "competition": rec["event"].get("competition_label") or rec["event"].get("competition") or "",
            "stat": rec["market"].get("stat"), "stat_label": rec["market"].get("stat_label"), "period": rec["market"].get("period"),
            "period_label": rec["market"].get("period_label"), "line": rec["offer"].get("line"), "side": side,
            "grade": draft["grade"] if draft else sc.get("grade"), "p": p, "projection": sc.get("projection"),
            "units": units, "start_utc": rec["event"].get("lock_utc") or rec["event"].get("start_utc"),
            "offer_id": str(rec["offer"]["offer_id"]), "forecast_id": (draft or {}).get("forecast_id") or ref.get("forecast_id"),
            "model_version": sc.get("model_version"), "match_id": x.get("match_id") if sport == "cs2" else None,
            "event_id": rec["event"].get("id"),
            "read": read_line(rec, doc), "maps": maps_of(sport, rec, x), "settle": ref,
            "result": None, "actual": None, "settled_at": None}
    if res.get("_selection"):
        pick["selection"] = res["_selection"]
    pick["post"] = post_text(pick)
    return pick


# ------------------------------------------------------------------------------------------------------------ the pass

def _row_state(rec):
    sc, of = rec.get("scout") or {}, rec.get("offer") or {}
    return (str(of.get("offer_id")), of.get("revision"), of.get("line"), sc.get("side"), sc.get("read_rev"), printed_p(rec), sc.get("grade"))


def choose(srv, sport, day, now, snap=None, items=None):
    """The day's POTD for one sport, or None (nothing is written here). Walks the WHOLE eligible list in the rule's order: the first
    candidate that passes is the pick; a lasting "no" moves on (and is remembered, so the next pass resumes past it); a check that
    could not answer ends the pass with None, so a transient failure never makes a lower line the day's pick. At most CHECK_BUDGET
    new checks per pass: when it runs out, None, and the next pass continues from the remembered answers."""
    if items is None:
        snap, items = board(srv, sport)
    table = None
    if sport == "cs2" and evidence_on() and hasattr(srv, "shared"):
        import workspace_api
        table = workspace_api._slip_table(srv)
    cands = ranked(sport, items, now, day, table)
    if not cands:
        return None
    t = now.timestamp()
    for k in [k for k in _NO if k[1] < _days(now)[0]]:
        _NO.pop(k, None)                               # bounded: the open days only (today and tomorrow, Central time)
    no = _NO.setdefault((sport, day), {})
    budget = CHECK_BUDGET
    # A slate above 120 refusals used to restart at row 1 on the fourth pass.
    # Keep a refusal through a complete bounded walk. A changed revision is always new.
    ttl = max(NO_TTL, (2 + len(cands) // max(1, budget)) * TICK_S)
    for position, item in enumerate(in_order(srv, sport, snap, cands, table), 1):
        if item is None:
            return None                                # a tie's forecast ids could not be read just now
        rec = item[1]
        state_key = _row_state(rec)
        if no.get(state_key, 0) > t:
            continue                                   # a lasting "no" for exactly this row state, recently
        if budget <= 0:
            return None
        budget -= 1
        state, res, draft = verify(srv, sport, rec, now, snap)
        if state == "ok":
            if evidence_on():
                res = dict(res or {}, _selection=selection_evidence(rec, table, len(cands), position))
            return build_pick(srv, sport, day, rec, res, draft, now)
        if state == "retry":
            return None
        no[state_key] = t + ttl
        if len(no) > max(5000, len(cands)):
            present = {_row_state(r) for _, r in cands}
            for stale in [k for k, until in no.items() if k not in present or until <= t]:
                del no[stale]
    return None


def _days(now):
    t = now.astimezone(_tz()).date()
    return [t.isoformat(), (t + timedelta(days=1)).isoformat()]


def _first_of(items, day):
    best = None
    for _, rec in items:
        if evidence_on() and ((rec.get("offer") or {}).get("platform") != BOOK
                               or ((rec.get("market") or {}).get("line_type") or "standard") != "standard"):
            continue
        ev = rec.get("event") or {}
        s = _ts(ev.get("lock_utc")) or _ts(ev.get("start_utc"))
        if s is not None and ct_day(s) == day and (best is None or s < best):
            best = s
    return best


def _observe(sport, items, days, now):
    """Record inventory as part of the worker pass, never on a page read."""
    reasons = {}
    for day in days:
        seen = set()
        for _, rec in items:
            try:
                if (rec.get("offer") or {}).get("platform") != BOOK:
                    continue
                start = _start_of(rec)
                if start is None or ct_day(start) != day or (start - now).total_seconds() < START_GAP_S:
                    continue
                seen.add(exclusion(sport, rec, now, day))
                if None in seen:
                    break
            except (KeyError, TypeError, AttributeError, ValueError):
                continue
        reasons[day] = ("ready" if None in seen else "stake" if "stake" in seen
                        else "none" if not seen else "standard" if seen == {"line_type"} else "checks")
    with _LOCK:
        if _SCAN.get(sport, (None, {}))[1] != reasons:
            _STORE["gen"] += 1
        _SCAN[sport] = (now, reasons)


def _observation(sport, now):
    if not evidence_on():
        return {}
    with _LOCK:
        at, reasons = _SCAN.get(sport, (None, {}))
    if at is None or not 0 <= (now - at).total_seconds() <= 3 * TICK_S:
        return {}
    return {d: why for d, why in reasons.items() if d >= ct_day(now)}


def tick_sport(srv, sport, now):
    if sport == "dota":
        return                                         # no letters / check / settlement reader yet (DOTA-REL-1)
    with _LOCK:
        doc = _load()
        if not _STORE["loaded"]:
            return                                     # the store could not be read: nothing is chosen or settled over it
        todo = [d for d in _days(now) if not _frozen(doc, sport, d) and not _closed(doc, d)]
    items = None
    if todo:
        snap, items = board(srv, sport)
        if evidence_on() and snap is not None:
            _observe(sport, items, todo, now)
        for day in todo:
            first = _first_of(items, day)
            first_iso = _first_start(_clock(sport), day, first.isoformat() if first else None)
            if not first_iso or now < _ts(first_iso) - timedelta(seconds=LEAD_S):
                continue
            pick = choose(srv, sport, day, now, snap, items)
            if pick:
                freeze(sport, pick)
    refresh_starts(srv, sport, now, items)
    refresh_maps(srv, sport, now)
    settle(srv, sport, now)


def refresh_starts(srv, sport, now, items=None):
    """A frozen pick's start follows its match (Dec 24, 2026: Elimai vs WW moved from 3 to 4 AM CT; the board said 4, the bell and
    the Pick of the Day 3). Only the time moves, never the pick, and only to a start still ahead on a line the board holds now:
    a match that left the board keeps its last time. Matched by the event's own id, never by team names."""
    due = {}
    for p in picks(sport):
        st = _ts(p.get("start_utc"))
        eid = p.get("event_id") or (f"hltv:{p['match_id']}" if sport == "cs2" and p.get("match_id") else None)
        if eid and st is not None and not p.get("result") and (now - st).total_seconds() < MOVED_FOR_S:
            due.setdefault(eid, []).append(p)
    if not due:
        return
    at = {}
    for _, rec in (board(srv, sport)[1] if items is None else items):
        ev = rec.get("event") or {}
        if ev.get("id") in due and (_start_of(rec) or now) > now:
            at.setdefault(ev["id"], ev.get("lock_utc") or ev.get("start_utc"))
    for eid, start in at.items():
        for p in due[eid]:
            if _ts(start) != _ts(p["start_utc"]):
                _update(sport, p["day"], start_utc=start, post=post_text(dict(p, start_utc=start)))


def refresh_maps(srv, sport, now):
    """CS2: a frozen pick's Maps line once the veto is confirmed (a definite fact; the pick itself never changes)."""
    if sport != "cs2":
        return
    for p in picks(sport):
        st = _ts(p.get("start_utc"))
        if p.get("maps") or not p.get("match_id") or st is None or now >= st:
            continue
        x = {"match_id": p["match_id"]}
        m = maps_of(sport, {"market": {"period": p.get("period")}}, x)
        if m:
            q = dict(p, maps=m)
            _update(sport, p["day"], maps=m, post=post_text(q))


def _cs2_results(refs):
    import picklog
    import slip_batches
    ids = sorted({r["pick_id"] for r in refs if r.get("pick_id")})
    if not ids:
        return {}
    rows = []
    con = picklog._read_db()
    try:
        for i in range(0, len(ids), 200):
            part = ids[i:i + 200]
            rows += [dict(r) for r in con.execute("SELECT id, player, prop, scope, match_slug, status, actual, settled_at, result FROM picks "
                                                  f"WHERE id IN ({','.join('?' * len(part))})", part)]
    finally:
        con.close()
    out = {}
    for r in refs:
        row = next((x for x in rows if x["id"] == r.get("pick_id")), None)
        if row is None:
            continue                                   # not read: the last result stays
        # A sibling receipt in this read cannot settle the frozen card's exact pick.
        f = slip_batches.leg_result_from_picks([row])
        res = f({"nick": r["nick"], "prop": r["prop"], "scope": r["scope"], "match_slug": r["match_slug"], "line": r["line"], "side": r["side"]})
        if res:
            out[r["pick_id"]] = {"result": res, "actual": None if res == "void" else row.get("actual"), "settled_at": row.get("settled_at")}
        else:                                          # read and not final: open, or a result the pick log took back (REOPENED)
            out[r["pick_id"]] = {"result": None, "actual": None, "settled_at": None}
    return out


def settle(srv, sport, now):
    due = []
    for p in picks(sport):
        st = _ts(p.get("start_utc"))
        if st is None or now < st or (p.get("result") and (now - st).total_seconds() > SETTLE_FOR_S):
            continue
        due.append(p)
    if not due:
        return
    import workspace_api
    if sport == "cs2":
        got = _cs2_results([p["settle"] for p in due if (p.get("settle") or {}).get("kind") == "picklog"])
        for p in due:
            a = got.get((p.get("settle") or {}).get("pick_id"))
            if a and _update(sport, p["day"], result=a["result"], actual=a["actual"], settled_at=a["settled_at"]):
                STATUS["settled"] += 1
        return
    rows = [{"settle_key": p["settle"]["settle_key"], "sport": sport, "ref": p["settle"]["ref"], "start_utc": p["settle"].get("start_utc") or p.get("start_utc")}
            for p in due if (p.get("settle") or {}).get("kind") == "reader"]
    if not rows:
        return
    mod = workspace_api._adapter(sport)
    ans = mod.settle(srv, rows) if sport == "lol" else mod.settle(srv, sport, rows, now=now)
    for p in due:
        a = (ans or {}).get(p["settle"]["settle_key"]) if (p.get("settle") or {}).get("kind") == "reader" else None
        if a and a.get("result"):
            if _update(sport, p["day"], result=a["result"], actual=None if a["result"] == "void" else a.get("actual"), settled_at=a.get("settled_at")):
                STATUS["settled"] += 1


def tick(srv, now=None):
    """One background pass over every sport. A failing sport costs that sport this pass only."""
    if not enabled():
        return
    now = now or datetime.now(timezone.utc)
    try:
        _tz()
    except Exception:
        STATUS["last_error"] = "no America/Chicago time zone"
        return
    for sport in SPORTS:
        try:
            tick_sport(srv, sport, now)
        except Exception as e:                         # noqa: BLE001
            STATUS["errors"] += 1
            STATUS["last_error"] = f"{sport}: {type(e).__name__}: {str(e)[:160]}"
            traceback.print_exc()
    STATUS["passes"] += 1
    STATUS["last_at"] = now.isoformat(timespec="seconds")


def forever(srv, ready=lambda: True, sleep=time.sleep):
    sleep(FIRST_TICK_S)
    while True:
        try:
            if enabled() and ready():
                tick(srv)
        except Exception:
            traceback.print_exc()
        sleep(TICK_S)


def start(srv, ready=lambda: True):
    threading.Thread(target=forever, args=(srv,), kwargs={"ready": ready}, daemon=True, name="potd").start()


# ------------------------------------------------------------------------------------------------------------ member body

RESULT_WORD = {"hit": "W", "miss": "L", "push": "Push", "void": "Void"}


def card(p, owner):
    """What a member sees of one frozen pick (the values at posting time). The X text only for the owner (Copy post)."""
    out = {k: p.get(k) for k in ("day", "player", "player_id", "player_key", "team", "opponent", "matchup", "competition", "stat", "stat_label",
                                 "period", "period_label", "line", "side", "grade", "p", "projection", "start_utc", "read", "maps")}
    details = p.get("selection")
    if isinstance(details, dict) and details.get("policy") == "potd-evidence-2":
        out["selection"] = {k: details[k] for k in (
            "eligible", "rank", "restricted", "group_n", "group_events",
            "support", "decisions", "pushes", "p_push") if k in details}
    out["stat_words"] = stat_words(p)
    out["start_ct"] = when_ct(p.get("start_utc"))
    out["platform_label"] = "PrizePicks"
    out["result"] = RESULT_WORD.get(p.get("result"))
    if out["result"] and _num(p.get("actual")):
        out["actual"] = p["actual"]
    if owner:
        out["post"] = p.get("post")
        out["post_chars"] = posts.x_len(p.get("post") or "")
    return out


def sport_doc(sport, owner, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        today = ct_day(now)
    except Exception:
        return {"sport": sport, "label": LABEL[sport], "today": None, "recent": []}
    rows = [p for p in picks(sport) if p.get("day")]
    if sport in ("tennis", "soccer"):
        # The freeze predates the hold. Do not promote it while it can still
        # be played, and never remove it from the log or its settlement.
        from offer_contracts import expansion_reliability as rel
        if rel.enabled():
            rows = [p for p in rows if p.get("result") or (_ts(p.get("start_utc")) or now) <= now
                    or not rel.failed_band(sport, p.get("model_version"), p.get("p"),
                                           p.get("platform"), p.get("stat"), p.get("period"))]
    cur = [p for p in rows if p["day"] >= today]
    # the pick on screen: the earliest frozen day from today whose match has not started; once it has started and a later day is
    # already frozen (a first match between 00:00 and 02:00 CT is chosen the evening before), the later one, with this one listed
    main = next((p for p in cur if (_ts(p.get("start_utc")) or now) > now), cur[-1] if cur else None)
    past = [p for p in rows if p is not main and (main is None or p["day"] <= main["day"])][-RECENT_N:][::-1]
    out = {"sport": sport, "label": LABEL[sport], "today": card(main, owner) if main else None,
           "recent": [card(p, False) for p in past]}
    if main is None:
        observation = _observation(sport, now)
        waiting = next((r for d, r in sorted(observation.items()) if r not in ("none", "standard")), None)
        if observation and waiting != "ready":
            out["waiting"] = waiting or ("standard" if "standard" in observation.values() else "none")
        else:
            nxt = next_pick_at(sport, now, today, {p["day"] for p in rows})
            if nxt:
                out["next_pick_at"] = nxt
    return out


def next_pick_at(sport, now, today, frozen_days):
    """qa-1210 tools-9: when the next pick is chosen (ISO, UTC) for a sport with nothing on screen - the first start the background
    pass recorded for the next open Central day (doc["first"], kept by _first_start) less LEAD_S - or None: no start recorded, or
    that time has passed (the window is open and no line has qualified yet; the page then states the rule alone). Read only: the
    store is never written from a member request."""
    with _LOCK:
        doc = _load()
        # A stored early clock may have been seeded solely by a special line.
        # Use the new standard window after the first worker read. Earlier records are immutable.
        first = dict(doc["first"].get(_clock(sport), doc["first"].get(sport)) or {}) if _STORE["loaded"] else {}
    observation = _observation(sport, now)
    for day in sorted(first):
        if day < today or day in frozen_days or _closed(doc, day) or observation.get(day, "ready") != "ready":
            continue
        t = _ts(first[day])
        if t is None:
            continue
        at = t - timedelta(seconds=LEAD_S)
        if at > now:
            return at.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        return None                                    # the window for the earliest open day is already open
    return None


def listed(sport, now=None):
    """Keep existing picks visible. Never hide a sport based on a stale inventory scan."""
    seen = _observation(sport, now or datetime.now(timezone.utc))
    if sport == "dota" or (seen and all(s in ("none", "standard") for s in seen.values())):
        return bool(picks(sport))
    return True


def body(sports, owner, now=None):
    return json.dumps({"v": VERSION, "rule": RULE if evidence_on() else _CLASSIC_RULE, "sports": [sport_doc(s, owner, now) for s in sports if listed(s, now)]},
                      separators=(",", ":"), default=str).encode()
