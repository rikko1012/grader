"""distinct-1220 routes (WAVE_B_SPEC.md section 4: D-N1, D-N5 + K6 slip, D-N6, D-N7, D-N15; D-N9 share card is client only).
Registered by one tagged hunk in workspace_api.handle(): route(method, name) answers None for an unknown name or a switched-off
feature, so a flag at "0" leaves the unknown-route answer (404 GET / 403 POST) byte for byte.

Routes under /api/upgrade/ (members only, the caller's identity and prefix gate):
  POST slip-explain  {legs}            SCOUT_WB_SLIP_CHECK  slip balance check + "Explain this slip" (distinct_core.slip_facts)
  POST genie-slip    {legs, question}  SCOUT_WB_GENIE_SLIP + SCOUT_GENIE=1   Ask the Genie about the slip, daily Genie cap
  GET  pick-events                     SCOUT_WB_TRACK_WATCH tracked-pick watch events (contract: cs2_scout_ops/logs/upgrade_1220/distinct_api.md)
  GET  my-review                       SCOUT_WB_MYPICKS     line seen vs close per receipt + My tendencies + slip check times
Each flag is ON unless set to "0" (read per request; Render "<FLAG>=0" is the rollback, no deploy).

Load (~700 members): no route runs a per-request scan. Board records are the shared parsed board (workspace_books.records), indexed
once per board body. Answers are kept: slip-explain by (legs, board bodies) for every member alike; pick-events and my-review per
member by (receipt revision, a time slot) in a bounded LRU. Receipt reads are one indexed query each (receipts_member), at most
COMPUTE_SLOTS at once (a busy server answers 503 + Retry-After, the page keeps what it shows), and never through Store.mine's single
page slot, so My picks is never starved. Per-member limits: 30 a minute (slip-explain, pick-events, my-review), the Genie's own 10."""
import hashlib
import http.client
import json
import os
import re
import ssl
import threading
import time
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta, timezone

import distinct_core as core

_SLIP_AI_LOCK = threading.Lock()
_SLIP_AI_CACHE: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
_SLIP_AI_INFLIGHT: "dict[tuple, dict]" = {}
_SLIP_AI_SEM = threading.BoundedSemaphore(4)
_SLIP_AI_CACHE_MAX = 256
_SLIP_AI_CACHE_TTL = 600.0
_SLIP_BANNED_RE = re.compile(
    r"\b(?:financial advice|not betting|bet placement|place a bet|no bet|guaranteed|free money|lock of|"
    r"roi|profit|profitable|return on investment|can't lose|cannot lose)\b|/record|#/record",
    re.IGNORECASE,
)
_SLIP_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_SLIP_AI_SYSTEM = (
    "You are Prop Grader's Slip Builder assistant. Answer the member's question about their slip using ONLY the JSON slip facts provided. "
    "Rules: (1) Write 1 to 3 concise, plain sentences with no markdown, bullets, or headers. "
    "(2) Every number you write MUST appear in the JSON data (or as a 1-decimal percentage of a 0-1 probability in the JSON). Never invent numbers. "
    "(3) Use exact card wording only (Over, Under, Lean, Model estimate). "
    "(4) Never make win, payout, ROI, guarantee, or financial advice claims, and never link to /record. "
    "(5) If the question is unrelated to this slip or cannot be answered from the JSON, reply with exactly: UNMATCHED"
)


def reset_slip_ai():
    with _SLIP_AI_LOCK:
        _SLIP_AI_CACHE.clear()
        _SLIP_AI_INFLIGHT.clear()


def _compact_slip_facts(facts):
    """Non-PII slip facts JSON sent to Gemini."""
    return {
        "summary": facts.get("summary") or [],
        "legs": [
            {
                "player": l.get("player"), "sport": l.get("sport"), "side": l.get("side"),
                "line": l.get("line"), "line_now": l.get("line_now"), "stat": l.get("stat_label"),
                "state": l.get("state"), "read": l.get("read"), "chance": l.get("chance"),
                "on_side": l.get("on_side"), "grader_side": l.get("grader_side"),
            }
            for l in (facts.get("legs") or [])
        ],
        "balance": [b.get("text") for b in (facts.get("balance") or []) if b.get("text")],
        "pairs": [{"kind": p.get("kind"), "text": p.get("text")} for p in (facts.get("pairs") or []) if p.get("text")],
        "rechecks": [r.get("text") for r in (facts.get("rechecks") or []) if r.get("text")],
        "strongest": (facts.get("strongest") or {}).get("text"),
        "weakest": (core.weakest_leg(facts) or {}).get("text"),
        "unresolved": facts.get("unresolved") or 0,
    }


def _split_slip_sentences(text):
    clean = re.sub(r"[*_`#]+", "", str(text or ""))
    clean = " ".join(clean.split())
    if not clean or clean.upper().startswith("UNMATCHED"):
        return []
    out = []
    for s in [p.strip() for p in _SLIP_SENT_RE.split(clean) if p.strip()][:4]:
        if _SLIP_BANNED_RE.search(s):
            continue
        if s[-1] not in ".!?":
            s += "."
        out.append(s)
    return out


def _call_gemini_slip(payload_json, question, timeout):
    """Pure stdlib HTTPS call to Gemini API using genie_ai settings; key in header only."""
    import genie_ai
    key = genie_ai._key()
    if not key:
        return None
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": _SLIP_AI_SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": f"Slip facts JSON:\n{payload_json}\n\nMember question: {question}"}]}],
        "generationConfig": {"temperature": 0.15, "maxOutputTokens": 240},
    }).encode("utf-8")
    path = f"/v1beta/models/{genie_ai.model()}:generateContent"
    ctx = ssl.create_default_context()
    with closing(http.client.HTTPSConnection(genie_ai.HOST, 443, timeout=timeout, context=ctx)) as con:
        con.request("POST", path, body=body, headers={"Content-Type": "application/json", "x-goog-api-key": key})
        resp = con.getresponse()
        if resp.status != 200:
            resp.read(4096)
            return None
        raw = resp.read(65536)
    data = json.loads(raw.decode("utf-8", errors="replace"))
    cands = data.get("candidates") or []
    if not cands:
        return None
    parts = ((cands[0].get("content") or {}).get("parts")) or []
    return " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip() or None


def _ai_slip_answer(facts, question, persona=False):
    import genie_ai
    import workspace_genie as genie
    if not genie_ai.active():
        return None
    compact = _compact_slip_facts(facts)
    payload_json = json.dumps(compact, separators=(",", ":"), ensure_ascii=True, sort_keys=True)
    fp = hashlib.blake2b(payload_json.encode("utf-8"), digest_size=12).hexdigest()
    nq = " ".join(str(question or "").strip().lower().split())
    ck = (fp, nq)
    now = time.monotonic()
    with _SLIP_AI_LOCK:
        hit = _SLIP_AI_CACHE.get(ck)
        if hit is not None:
            ts0, cached = hit
            if now - ts0 <= _SLIP_AI_CACHE_TTL:
                _SLIP_AI_CACHE.move_to_end(ck)
                out = dict(cached, sentences=list(cached["sentences"]))
                if persona and not out.get("intro"):
                    out["intro"] = core.GENIE_OPEN.get(out["topics"][0]) if out.get("topics") else core.GENIE_OPEN["overview"]
                return out
            _SLIP_AI_CACHE.pop(ck, None)
        flight = _SLIP_AI_INFLIGHT.get(ck)
        owner = flight is None
        if owner:
            flight = {"ev": threading.Event(), "res": None}
            _SLIP_AI_INFLIGHT[ck] = flight
    if not owner:
        flight["ev"].wait(timeout=genie_ai.timeout_s() + 0.5)
        res = flight["res"]
        return dict(res, sentences=list(res["sentences"])) if res else None

    acquired = _SLIP_AI_SEM.acquire(blocking=False)
    res = None
    try:
        if acquired:
            text = _call_gemini_slip(payload_json, str(question or "").strip()[:genie.QUESTION_MAX], genie_ai.timeout_s())
            if text:
                raw_sents = _split_slip_sentences(text)
                if raw_sents:
                    kept, removed = genie.verify(raw_sents, genie.allowed_numbers(facts))
                    if kept:
                        topics = core.genie_topics(question)
                        res = {"sentences": kept, "topics": topics, "matched": True, "removed_numbers": removed, "source": "ai"}
    except Exception:                                  # noqa: BLE001 - silent fallback to fixed-rule slip Genie
        res = None
    finally:
        if acquired:
            _SLIP_AI_SEM.release()
        with _SLIP_AI_LOCK:
            if res is not None:
                _SLIP_AI_CACHE[ck] = (time.monotonic(), dict(res, sentences=list(res["sentences"])))
                _SLIP_AI_CACHE.move_to_end(ck)
                while len(_SLIP_AI_CACHE) > _SLIP_AI_CACHE_MAX:
                    _SLIP_AI_CACHE.popitem(last=False)
            flight["res"] = res
            flight["ev"].set()
            _SLIP_AI_INFLIGHT.pop(ck, None)
    if res is None:
        return None
    out = dict(res, sentences=list(res["sentences"]))
    if persona:
        out["intro"] = core.GENIE_OPEN.get(out["topics"][0]) if out.get("topics") else core.GENIE_OPEN["overview"]
    return out

FLAGS = {"slip-explain": "SCOUT_WB_SLIP_CHECK", "genie-slip": "SCOUT_WB_GENIE_SLIP", "pick-events": "SCOUT_WB_TRACK_WATCH",
         "my-review": "SCOUT_WB_MYPICKS"}
CLIENT_FLAGS = ("SCOUT_WB_SLIP_CHECK", "SCOUT_WB_GENIE_SLIP", "SCOUT_WB_TRACK_WATCH", "SCOUT_WB_MYPICKS", "SCOUT_WB_SHARE_CARD")
PER_MIN = 30
COMPUTE_SLOTS = 4
COMPUTE_WAIT = 4.0
WATCH_DAYS = 14                 # receipts tracked in the last 14 days can still be before their start
WATCH_ROWS = 300
REVIEW_ROWS = 2000              # My tendencies: the newest 2,000 receipts (the record's own RECORD_SCAN)
CLOSE_ROWS = 200                # line seen vs close: the newest 200 started receipts
EVENTS_TTL = 60                 # pick-events: kept per member for this long (or until the member's receipts change)
REVIEW_TTL = 600                # a closing line saved after the page was kept is read within 10 minutes
EVENTS_MAX = 50
BODY_MAX = 8192

_HITS = {"explain": {}, "events": {}, "review": {}}
_SLOTS = threading.BoundedSemaphore(COMPUTE_SLOTS)
_BOARDS = {}                    # sport -> (records list object, core.Board, generation)
_BOARDS_LOCK = threading.Lock()
_BOARD_GEN = [0]                # review-1220: rises by one per new core.Board, never reset (an answer key never meets an old number)
_LOCK = threading.Lock()
_CACHE = None


class Busy(Exception):
    pass


def on(flag):
    return os.environ.get(flag, "1").strip().lower() not in ("0", "false", "off", "no")


def any_on():
    return any(on(f) for f in CLIENT_FLAGS[:4]) or share_on()


def share_on():
    """D-N9 share card: its own flag and the spec's SCOUT_WB_POLISH (WAVE_B_SPEC D-N9); either at "0" turns it off."""
    return on("SCOUT_WB_SHARE_CARD") and on("SCOUT_WB_POLISH")


def features():
    """What the page script may show (also served inside pick-events / my-review answers)."""
    import workspace_genie
    return {"slip_check": on(FLAGS["slip-explain"]), "genie_slip": on(FLAGS["genie-slip"]) and workspace_genie.enabled(),
            "track_watch": on(FLAGS["pick-events"]), "mypicks": on(FLAGS["my-review"]), "share_card": share_on()}


def _cache():
    global _CACHE
    if _CACHE is None:
        import workspace_api as wa
        with _LOCK:
            if _CACHE is None:
                _CACHE = wa.Lru(n=4096, cap=12 * 1024 * 1024)
    return _CACHE


def reset():
    global _CACHE
    _CACHE = None
    _BOARDS.clear()
    _RUN.clear()
    with _MARKETS_LOCK:
        _MARKETS.clear()
    for d in _HITS.values():
        d.clear()


def route(method, name):
    """The handler for (method, name), or None (unknown name or its flag at "0")."""
    if name == "slip-explain" and method == "POST" and on(FLAGS[name]):
        return post_slip_explain
    if name == "genie-slip" and method == "POST" and on(FLAGS[name]):
        import workspace_genie
        return post_genie_slip if workspace_genie.enabled() else None
    if name == "pick-events" and method == "GET" and on(FLAGS[name]):
        return get_pick_events
    if name == "my-review" and method == "GET" and on(FLAGS[name]):
        return get_my_review
    return None


# ---------------------------------------------------------------------------------------------------------------- shared inputs

def board(srv, sport, gen=False):
    """(core.Board, snapshot) of one sport's shared board, indexed once per board body; (None, None) when no board was read.
    gen=True -> (core.Board, snapshot, generation): the generation is a number that rises with every new board body (an answer
    keyed on it is never served for another body; id() of a freed list could come back)."""
    import workspace_books
    try:
        recs, s = workspace_books.records(srv, sport)
    except Exception:                               # noqa: BLE001 - a board blip: nothing is said about that sport
        recs = s = None
    if recs is None:
        return (None, None, None) if gen else (None, None)
    hit = _BOARDS.get(sport)
    if not (hit and hit[0] is recs):
        with _BOARDS_LOCK:
            hit = _BOARDS.get(sport)
            if not (hit and hit[0] is recs):
                import grade_every                   # std-1: explained, counted and picked with the letters members read
                _BOARD_GEN[0] += 1
                hit = (recs, core.Board(grade_every.for_slips(sport, recs)), _BOARD_GEN[0])
                newest = workspace_books._PARSED.get(sport)
                if newest is None or newest[1] is recs:     # a new body came in while this one was indexed: this caller uses it, nobody keeps it
                    _BOARDS[sport] = hit
    return (hit[1], s, hit[2]) if gen else (hit[1], s)


def held(sport):
    """The core.Board in memory for a sport now, or None. Reads nothing: a caller that remembers this keeps no board alive itself."""
    hit = _BOARDS.get(sport)
    return hit[1] if hit else None


def drop_old(sport, recs):
    """workspace_books.records parsed a new body: an index over the records before it goes at once (150 MB and more on a big board), not
    at the next reader here. The next board() indexes the new records."""
    with _BOARDS_LOCK:
        hit = _BOARDS.get(sport)
        if hit and hit[0] is not recs:
            _BOARDS.pop(sport, None)


def _feeds_ok(snaps, now):
    def ok(sport, platform):
        s = snaps.get(sport)
        if not s:
            return False
        at = s.get("at")
        fresh = core.num(at) and now - float(at) <= 300
        return fresh and ((s.get("feeds") or {}).get(platform) or {}).get("state") == "ok"
    return ok


def _limited(h, srv, bucket, member, limit=PER_MIN):
    if srv.studio_rate_ok(member, None, bucket=bucket if isinstance(bucket, dict) else _HITS[bucket], limit=limit):
        return False
    h.send(429, {"error": f"Too many requests. The limit is {limit} a minute."})
    return True


def _slot():
    if not _SLOTS.acquire(timeout=COMPUTE_WAIT):
        raise Busy()


def _busy(h):
    return h.send(503, {"error": "busy"}, headers={"Retry-After": "2"})


_RUN = {}                       # key -> [Event, entry or None]: one build per key, callers arriving meanwhile wait for it


def _send_cached(h, srv, key, build):
    """A kept answer for `key` or one build of it (single flight), sent with ETag / gzip / 304 like /mine. A failed build is
    handed to the callers waiting as Busy and is never kept. build() -> body bytes, or (body, keep): keep=False (a board or a
    closing-line read failed inside it) answers this request and the callers already waiting, and is never kept."""
    import workspace_api as wa
    c = _cache()
    ent = c.get(key)
    if ent is None:
        with _LOCK:
            ent = c.get(key)
            run = _RUN.get(key) if ent is None else None
            lead = ent is None and run is None
            if lead:
                run = _RUN[key] = [threading.Event(), None]
        if ent is None and not lead:
            if not run[0].wait(COMPUTE_WAIT * 3) or run[1] is None:
                raise Busy()
            ent = run[1]
        elif lead:
            try:
                _slot()
                try:
                    body = build()
                    body, keep = body if isinstance(body, tuple) else (body, True)
                    run[1] = wa._entry(body, key)
                    if keep:                        # never cache a failure (a board blip, a closing-line read that failed)
                        c.put(key, run[1])
                finally:
                    _SLOTS.release()
                ent = run[1]
            finally:
                with _LOCK:
                    _RUN.pop(key, None)
                run[0].set()
    return wa._send_private(h, srv, ent)


# ---------------------------------------------------------------------------------------------------------------- slip legs

def _legs(d, allowed):
    """The member's slip legs, validated as /recheck validates them, plus the optional identity fields the hub keeps."""
    import workspace_api as wa
    legs = wa._legs_of(d)
    if legs is None:
        return None
    out = []
    for l in legs:
        if not allowed.get(l["sport"]):
            return None
        x = {k: l.get(k) for k in ("id", "sport", "book", "row_id", "side", "line", "player", "team")}
        for k in ("event_id", "player_key", "stat", "period", "line_type", "stat_label"):
            v = l.get(k)
            if v is not None and (not isinstance(v, str) or len(v) > 160):
                return None
            x[k] = v
        out.append(x)
    return out


def _boards(srv, legs):
    """{sport: (Board or None, snapshot, generation)} for the sports on a slip (records() returns its kept parse: cheap)."""
    import every_track
    got = {s: board(srv, s, gen=True) for s in sorted({l["sport"] for l in legs})}
    return {s: (every_track.member_board(srv, s, b, snap), snap, gen) for s, (b, snap, gen) in got.items()}


def _facts(srv, legs, bs=None):
    import workspace_build_modes as wbm
    bs = bs if bs is not None else _boards(srv, legs)
    boards = {s: v[0] for s, v in bs.items()}
    try:
        table = wbm.table()
    except Exception:                               # noqa: BLE001 - no pair table: the balance facts still stand
        table = None
    now = time.time()
    feeds_ok = _feeds_ok({s: v[1] for s, v in bs.items()}, now)
    return core.slip_facts(legs, boards, table, now=now, feeds_ok=feeds_ok), boards


def _legs_sig(legs):
    """Every leg field that can reach the shared answer (a leg the board no longer lists is described from the member's own
    player / team / stat label), so two members share an answer only when their slips are the same in every printed word."""
    return json.dumps([[l["sport"], l["book"], l["row_id"], l["side"], l["line"], l.get("event_id"), l.get("player_key"), l.get("stat"),
                        l.get("period"), l.get("line_type"), l.get("player"), l.get("team"), l.get("stat_label")] for l in legs],
                      separators=(",", ":"))


def post_slip_explain(h, srv, q, member, scratch, name, n):
    import workspace_api as wa
    if n > BODY_MAX:
        h.rfile.read(n)
        return h.send(413, {"error": "request too large"})
    d = wa._read_json(h, srv, n)
    legs = _legs(d, wa.access(h, srv, q)) if d else None
    if not legs:
        return h.send(400, {"error": "bad slip"})
    if _limited(h, srv, "explain", member):
        return None
    sig = _legs_sig(legs)
    # review-1220: the boards are read first (records() is the kept parse) and the key carries each board's generation, so a new
    # board body is a new key; a one-minute slot lets a leg turn "started" and a feed go stale while the body stays the same; the
    # flags are in the key too (the page reads which parts to show from this answer). A slip with a sport whose board was not read
    # is answered (those legs say nothing) and never kept.
    bs = _boards(srv, legs)
    boards_key = tuple((s, v[2]) for s, v in bs.items())
    try:
        feats = features()

        def build():
            facts, boards = _facts(srv, legs, bs)
            facts["as_of"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            facts["features"] = feats
            return core.dumps(facts), all(b is not None for b in boards.values())
        key = ("dx_explain", sig, boards_key, int(time.time() // 60), tuple(sorted(feats.items())))
        return _send_cached(h, srv, key, build)
    except Busy:
        return _busy(h)


def post_genie_slip(h, srv, q, member, scratch, name, n):
    """K6 `slip`: one question about the member's slip, answered from slip_facts only; charged to the Genie's daily cap only when
    answered (workspace_genie.reserve), never in the smoke-test namespace. Uses Gemini AI only when genie_ai is active and the
    member has saved AI permission (Apple 5.1.2(i)), mirroring workspace_api.post_genie."""
    import genie_ai
    import smoke_ns
    import workspace_api as wa
    import workspace_genie as genie
    if smoke_ns.active():
        h.rfile.read(n)
        return h.send(403, {"error": "not in the test namespace"})
    if n > BODY_MAX:
        h.rfile.read(n)
        return h.send(413, {"error": "request too large"})
    d = wa._read_json(h, srv, n)
    if not d:
        return h.send(400, {"error": "body must be a JSON object"})
    question, choice = d.get("question"), d.get("ai_permission")
    if choice is not None and not isinstance(choice, bool):
        return h.send(400, {"error": "ai_permission must be true or false"})
    if choice is not None and question is None:
        if _limited(h, srv, wa._HITS["genie"], member, genie.PER_MIN):
            return None
        try:
            return h.send(200, {"ai_permission": genie_ai.set_permission(wa.data_dir(), member, choice)})
        except genie.sqlite3.Error:
            return _busy(h)
    if not isinstance(question, str) or not question.strip():
        return h.send(400, {"error": "question must be text"})
    if len(question) > genie.QUESTION_MAX:
        return h.send(413, {"error": "question_too_long", "max": genie.QUESTION_MAX})
    legs = _legs(d, wa.access(h, srv, q))
    if not legs:
        return h.send(400, {"error": "bad slip"})
    if _limited(h, srv, wa._HITS["genie"], member, genie.PER_MIN):     # the line Genie's own per-minute bucket: one 10 a minute
        return None
    if choice is not None:
        try:
            genie_ai.set_permission(wa.data_dir(), member, choice)
        except genie.sqlite3.Error:
            pass
    asks = wa._genie_asks_google(h)
    allowed = genie_ai.permission(wa.data_dir(), member) if asks else None
    if choice is False and allowed == "yes":
        allowed = "ask"
    ask_first = allowed == "ask" and choice is None and d.get("ask_first") is True
    if allowed == "yes" or ask_first:
        try:
            quota = genie.quota(wa.data_dir(), member)
        except genie.sqlite3.Error:
            return _busy(h)
        if quota["remaining_questions"] <= 0:
            return h.send(429, {"error": "daily_limit_reached", "quota": quota})
        if ask_first:
            return h.send(200, {"ai_permission": "ask"})
    try:
        _slot()
    except Busy:
        return _busy(h)
    try:
        facts, _ = _facts(srv, legs)
    finally:
        _SLOTS.release()
    out = _ai_slip_answer(facts, question.strip(), persona=genie.persona_on()) if allowed == "yes" else None
    if out is None:
        out = core.genie_slip(facts, question.strip(), persona=genie.persona_on())
    if out["matched"]:
        try:
            ok, quota = genie.reserve(wa.data_dir(), member)
        except genie.sqlite3.Error:
            return _busy(h)
        if not ok:
            return h.send(429, {"error": "daily_limit_reached", "quota": quota})
    else:
        quota = genie.quota(wa.data_dir(), member)
    extra = {"ai_permission": allowed} if asks else {}
    return h.send(200, dict(out, quota=quota, **extra))


# ---------------------------------------------------------------------------------------------------------------- receipts

_WATCH_SQL = ("SELECT receipt_id, sport, platform, row_id, side, line, line_type, start_utc, tracked_at, "
              "json_extract(payload, '$.scout_side') AS scout_side, json_extract(payload, '$.player') AS player, "
              "json_extract(payload, '$.stat_label') AS stat_label, json_extract(payload, '$.period_label') AS period_label, "
              "json_extract(payload, '$.matchup') AS matchup FROM receipts WHERE member = ? AND tracked_at >= ? "
              "ORDER BY tracked_at DESC LIMIT ?")
_REVIEW_SQL = ("SELECT r.receipt_id, r.slip_id, r.sport, r.platform, r.side, r.line, r.line_type, r.start_utc, r.match_key, r.nick, r.prop, "
               "r.scope, r.settle_key, json_extract(r.payload, '$.scout_side') AS scout_side, "
               "json_extract(r.payload, '$.stat_label') AS stat_label, json_extract(r.payload, '$.period_label') AS period_label "
               "FROM receipts r WHERE r.member = ? ORDER BY r.tracked_at DESC LIMIT ?")


def _rows(sql, args):
    import workspace_api as wa
    st = wa.store()
    with st.reader() as con:
        return [dict(r) for r in con.execute(sql, args)]


def events_for(srv, member, now=None, complete=None):
    """D-N1 provider for the bell (changelog-bell-1220 bell_feed.py may call this directly): this member's tracked-pick watch
    events, newest tracked first, at most EVENTS_MAX. Each: {id, kind, receipt_id, sport, platform, player, stat_label,
    period_label, side, line_seen, line_now, grader_side, chance, letter, text, tracked_at, start_utc, link}. Derived on read from the
    member's receipts and the shared boards: an event lasts while its change stands (its id is stable for that change)."""
    now = now if now is not None else time.time()
    since = (datetime.fromtimestamp(now, timezone.utc) - timedelta(days=WATCH_DAYS)).isoformat(timespec="seconds")
    rows = _rows(_WATCH_SQL, (member, since, WATCH_ROWS))
    rows = [r for r in rows if (core.ts(r["start_utc"]) or now + 1) > now]
    sports = sorted({r["sport"] for r in rows})
    import every_track
    boards, snaps = {}, {}
    for s in sports:
        boards[s], snaps[s] = board(srv, s)
        boards[s] = every_track.member_board(srv, s, boards[s], snaps[s])
    if complete is not None:                        # review-1220: a sport whose board was not read -> the answer is not kept
        complete.append(all(b is not None for b in boards.values()))
    evs = core.watch_events(rows, boards, now=now, feeds_ok=_feeds_ok(snaps, now))
    for e in evs:
        e["link"] = "/#/picks?receipt=" + e["receipt_id"]
    return evs[:EVENTS_MAX]


def get_pick_events(h, srv, q, member, scratch, name):
    import workspace_api as wa
    if _limited(h, srv, "events", member):
        return None
    st = wa.store()
    try:
        rev = st.rev(member)
    except Exception:                               # noqa: BLE001
        return _busy(h)
    # the member's receipt revision and a one-minute slot: a board change shows within EVENTS_TTL, and a member's events are
    # computed at most once a minute however often the page or the bell asks
    key = ("dx_events", member, rev, int(time.time() // EVENTS_TTL), tuple(sorted(features().items())))
    try:
        def build():
            ok = []
            doc = {"version": core.VERSION, "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "events": events_for(srv, member, complete=ok), "features": features()}
            return core.dumps(doc), all(ok)
        return _send_cached(h, srv, key, build)
    except (Busy, wa.wstore.Busy):
        return _busy(h)


_MARKETS = {}                   # (kind, market identity) -> ((open, close) or None, read at): shared by every member
_MARKETS_LOCK = threading.Lock()
MARKETS_MAX = 50_000
MARKET_TTL = 600                # a found close is read again after 10 minutes, a missing one after 2
MARKET_MISS_TTL = 120


def _market_get(keys, now):
    have, need = {}, []
    with _MARKETS_LOCK:
        for k in dict.fromkeys(keys):
            e = _MARKETS.get(k)
            if e is not None and now - e[1] <= (MARKET_TTL if e[0] is not None else MARKET_MISS_TTL):
                have[k] = e[0]
            else:
                need.append(k)
    return have, need


def _market_put(got, need, now, ok):
    """Keep what a read returned; a market the read did not return is kept as "none" only when the read itself worked."""
    with _MARKETS_LOCK:
        for k in need:
            if k in got or ok:
                _MARKETS.pop(k, None)
                _MARKETS[k] = (got.get(k), now)
        while len(_MARKETS) > MARKETS_MAX:
            _MARKETS.pop(next(iter(_MARKETS)))


def _closes(srv, rows, now, complete=None):
    """{receipt_id: closing line} for started receipts whose market has a saved, non-stale close and whose tracked line sits on
    that market's own move (closing_lines.in_band): an alternate line never borrows another line's close. Each market's
    (open, close) is kept per market for every member (_MARKETS), so 700 members with the same markets cost one read per market."""
    import closing_lines as cl
    import workspace_api as wa
    out = {}
    started = [r for r in rows if (core.ts(r["start_utc"]) or now + 1) <= now][:CLOSE_ROWS]
    want = []                                       # (receipt, market key)
    cs2 = []
    for r in started:
        if r["sport"] == "cs2":
            i = wa._receipt_ident({"platform": r["platform"], "line_type": r["line_type"], "nick": r["nick"], "prop": r["prop"],
                                   "scope": r["scope"]}, r["match_key"])
            if i:
                cs2.append((r, ("cs2", i)))
    if cs2 and cl.enabled():
        have, need = _market_get([k for _, k in cs2], now)
        if need:
            starts = {}
            for r, k in cs2:
                starts.setdefault(k[1], r["start_utc"])
            got, ok = {}, True
            try:
                rows_ = cl.lookup_idents([k[1] for k in need], starts={k[1]: starts.get(k[1]) for k in need})
                for k in need:
                    row = rows_.get(k[1])
                    if row and not cl.is_stale(row) and core.num(row.get("line")):
                        got[k] = (row.get("open_line"), float(row["line"]))
            except Exception:                       # noqa: BLE001 - no closing database: nothing is said, nothing kept
                ok = False
            _market_put(got, need, now, ok)
            if not ok and complete is not None:
                complete.append(False)
            have.update(got)
        want += [(r, k, have.get(k)) for r, k in cs2]
    lol = [(r, wa._lol_unit(r["settle_key"])) for r in started if r["sport"] == "lol"]
    lol = [(r, ("lol", u)) for r, u in lol if u]
    if lol:
        have, need = _market_get([k for _, k in lol], now)
        if need:
            got, ok = {}, True
            try:
                moves = wa._adapter("lol").line_moves(srv, [k[1] for k in need])
                got = {k: tuple(moves[k[1]]) for k in need if moves.get(k[1])}
            except Exception:                       # noqa: BLE001
                ok = False
            _market_put(got, need, now, ok)
            if not ok and complete is not None:
                complete.append(False)
            have.update(got)
        want += [(r, k, have.get(k)) for r, k in lol]
    sp = [(r, wa._sports_offer(r, r["settle_key"])) for r in started if r["sport"] in ("nba", "nfl")]
    sp = [(r, ("sp", o)) for r, o in sp if o]
    if sp:
        have, need = _market_get([k for _, k in sp], now)
        if need:
            starts = {}
            for r, k in sp:
                starts.setdefault(k, r["start_utc"])
            got, ok = {}, True
            try:
                moves = wa._adapter("nba").line_moves(srv, [(k[1][0], k[1][1], starts.get(k)) for k in need])
                got = {k: tuple(moves[k[1]]) for k in need if moves.get(k[1])}
            except Exception:                       # noqa: BLE001
                ok = False
            _market_put(got, need, now, ok)
            if not ok and complete is not None:
                complete.append(False)
            have.update(got)
        want += [(r, k, have.get(k)) for r, k in sp]
    for r, _, oc in want:
        if oc and core.num(oc[1]) and cl.in_band(r["line"], {"open_line": oc[0], "line": oc[1]}):
            out[r["receipt_id"]] = float(oc[1])
    return out


def review_for(srv, member, now=None, complete=None):
    """D-N6 + D-N15 + the slip review's per-slip check time (D-N7): {close: {receipt_id: {close, rel}}, close_summary, tendencies,
    slips: {slip_id: {checked_at, problems}}}. No result, count of wins or money is read here."""
    import workspace_api as wa
    now = now if now is not None else time.time()
    rows = _rows(_REVIEW_SQL, (member, REVIEW_ROWS))
    closes = _closes(srv, rows, now, complete)
    close = {}
    for r in rows:
        c = closes.get(r["receipt_id"])
        if c is not None:
            close[r["receipt_id"]] = {"close": c, "rel": core.close_rel(r["side"], r["line"], c), "line_seen": r["line"]}
    slip_ids = list(dict.fromkeys(r["slip_id"] for r in rows[:wa.wstore.PAGE_MAX]))
    slips = {}
    if slip_ids:
        st = wa.store()
        with st.reader() as con:
            for i in range(0, len(slip_ids), 400):
                part = slip_ids[i:i + 400]
                for s in con.execute(f"SELECT slip_id, checks FROM slips WHERE member = ? AND slip_id IN ({','.join('?' * len(part))})", (member, *part)):
                    try:
                        c = json.loads(s["checks"] or "null") or {}
                    except ValueError:
                        c = {}
                    slips[s["slip_id"]] = {"checked_at": c.get("checked_at"), "problems": len(c.get("fails") or [])}
    return {"version": core.VERSION, "close": close, "close_summary": core.close_summary(list(close.values())),
            "tendencies": core.tendencies(rows), "slips": slips}


def get_my_review(h, srv, q, member, scratch, name):
    import workspace_api as wa
    st = wa.store()
    try:
        rev = st.rev(member)
    except wa.wstore.Busy:
        return _busy(h)
    key = ("dx_review", member, rev, int(time.time() // REVIEW_TTL), tuple(sorted(features().items())))
    if _cache().get(key) is None and _limited(h, srv, "review", member):     # only a read that reaches the database counts
        return None
    try:
        def build():
            failed = []                             # review-1220: a closing-line read that failed -> answered, never kept
            doc = review_for(srv, member, complete=failed)
            doc.update(as_of=datetime.now(timezone.utc).isoformat(timespec="seconds"), features=features())
            return core.dumps(doc), not failed
        return _send_cached(h, srv, key, build)
    except (Busy, wa.wstore.Busy):
        return _busy(h)
