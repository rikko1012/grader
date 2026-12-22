"""lf-1221 (owner 2026-12-21: "we need a high converting landing page"): the ad-entry page's own click counter. Nobody could tell
whether an ad visitor left on /start or at checkout, because nothing counted the Join clicks. This counts them, first-party and in
aggregate only.

What is kept: DAILY TOTALS per (UTC date, page variant, ad angle, event, button position, plan). Nothing else - never an IP
address, user agent, cookie, referrer, visitor id or one row per visit. The per-IP rate limit lives in memory only and is thrown
away every minute.

  POST /api/landing_funnel       the page's script (navigator.sendBeacon, same origin). Body: a small JSON object
                                 {"e": event, "v": variant, "a": angle, "pos": position, "plan": plan}. Every value must be in
                                 the fixed lists below; anything else is dropped. The answer is always 204 (or 413 for a body
                                 over MAX_BODY, refused unread), so the page learns nothing and a blocked beacon breaks nothing.
  GET  /admin/landing_funnel.json   the totals (admin token, as every /admin route).

Not counted: a request whose browser sends Global Privacy Control (Sec-GPC: 1) or Do Not Track (DNT: 1) - the page's script
does not even send it (the Whop Pixel's own rule, landing_v3.WHOP_PIXEL) and the server drops it again; a request from another
origin; more than PER_MIN events a minute from one address; the owner's load tests and the smoke-test namespace.

Storage: counters live in memory and are written to <data dir>/landing_funnel.json at most every FLUSH_S seconds (one-shot
timer, only after something was counted; a temp file then os.replace, so a reader never sees half a file). On start the file's
totals are read back first, so a deploy does not zero the day. A read-only data dir or a corrupt file never raises: counting
goes on in memory, the admin answer says what failed, and the page itself never depends on this module. A timer that could
not be started (no thread to spare) or that never ran is started again by the next counted event.
Display only: nothing here is read by the grader, stakes, forecasts or settlement."""
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

PATH = "/api/landing_funnel"
ADMIN_PATH = "/admin/landing_funnel.json"
FILE = "landing_funnel.json"
MAX_BODY = 256                      # bytes; the largest valid body is about 90
PER_MIN = 60                        # events a minute from one address (a visitor sends a handful)
RATE_MAX = 50000                    # addresses remembered inside one minute; beyond it nothing new is counted until the minute ends
FLUSH_S = 15
KEEP_DAYS = 400

VARIANTS = ("v1", "v2")
ANGLES = ("v4_check", "v4_byhand", "v4_proof", "none", "other")
EVENTS = ("view", "sport_tap", "rows_more", "join_click", "discord_click")
POSITIONS = ("hero", "sticky", "plans_weekly", "plans_monthly", "final")
PLANS = ("weekly", "monthly")
_FIXED_PLAN = {"plans_weekly": "weekly", "plans_monthly": "monthly"}
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_LOCK = threading.Lock()            # the counters
_IO = threading.Lock()              # one file write at a time
_ST = {"path": None, "days": {}, "loaded": False, "dirty": False, "timer": False, "timer_at": 0.0, "flushed_at": None, "error": None,
       "set_aside": None, "read_after": 0.0}
_RATE = {"minute": 0, "hits": {}}


def _path():
    import workspace_api
    return Path(workspace_api.data_dir()) / FILE


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def clean(doc):
    """The counter key (variant, angle, event, position, plan) of one posted object, or None when any value is not in the fixed
    lists. Position and plan belong to join_click only; on every other event they must be empty."""
    if not isinstance(doc, dict) or any(not isinstance(v, str) for v in doc.values()):
        return None
    e, v, a = doc.get("e"), doc.get("v"), doc.get("a")
    pos, plan = doc.get("pos") or "", doc.get("plan") or ""
    if e not in EVENTS or v not in VARIANTS or a not in ANGLES or set(doc) - {"e", "v", "a", "pos", "plan"}:
        return None
    if e == "join_click":
        if pos not in POSITIONS or plan not in PLANS or _FIXED_PLAN.get(pos, plan) != plan:
            return None
    elif pos or plan:
        return None
    return (v, a, e, pos, plan)


def _key_ok(k):
    p = k.split("|") if isinstance(k, str) else []
    return len(p) == 5 and clean({"v": p[0], "a": p[1], "e": p[2], "pos": p[3], "plan": p[4]}) == tuple(p)


def _read(path):
    """({day: {key: n}}, known): the file's totals with every unknown day, key or count left out. known is False only when the
    file could not be read at all (it may still hold totals, so nothing is written over it until a read works)."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, True
    except OSError:
        return {}, False
    try:
        doc = json.loads(raw)
        days = doc["days"]
        assert isinstance(days, dict)
        return {d: {k: n for k, n in ks.items() if _key_ok(k) and isinstance(n, int) and not isinstance(n, bool) and n > 0}
                for d, ks in days.items() if isinstance(d, str) and _DAY.match(d) and isinstance(ks, dict)}, True
    except Exception:
        try:                                              # a corrupt file is set aside once, never read again, never fatal
            aside = path.with_name(path.name + ".corrupt")
            os.replace(path, aside)
            _ST["set_aside"] = str(aside)
        except OSError:
            pass
        return {}, True


def _ready():
    """Under _LOCK: the state belongs to the current data dir and holds the file's totals (added once to what was counted since)."""
    path = _path()
    if _ST["path"] != path:
        _ST.update(path=path, days={}, loaded=False, dirty=False, flushed_at=None, error=None, set_aside=None, read_after=0.0)
    if not _ST["loaded"] and time.monotonic() >= _ST["read_after"]:
        have, known = _read(path)
        _ST["read_after"] = time.monotonic() + FLUSH_S        # an unreadable file is tried again at most this often
        if known:
            for d, ks in have.items():
                day = _ST["days"].setdefault(d, {})
                for k, n in ks.items():
                    day[k] = day.get(k, 0) + n
            _ST["loaded"] = True
    return path


def _minute():
    return int(time.time() // 60)


def _rate_ok(ip):
    """PER_MIN events a minute per address, counted in a table that is dropped when the minute ends (memory only)."""
    minute = _minute()
    if _RATE["minute"] != minute:
        _RATE["minute"], _RATE["hits"] = minute, {}
    hits = _RATE["hits"]
    n = hits.get(ip, 0)
    if n >= PER_MIN or (ip not in hits and len(hits) >= RATE_MAX):
        return False
    hits[ip] = n + 1
    return True


def private(headers):
    """True when the browser asked not to be measured: Global Privacy Control or Do Not Track."""
    return (headers.get("Sec-GPC") or "").strip() == "1" or (headers.get("DNT") or "").strip() == "1"


def _host(h):
    """A host as seo._host reads it: lower case, no trailing dot, no :443."""
    h = (h or "").strip().lower().rstrip(".")
    return h[:-4] if h.endswith(":443") else h


def same_origin(headers):
    """False when the request names another site as its origin (a browser always sends Origin with a beacon). Ours: the host the
    request came to (Host, or X-Forwarded-Host behind a proxy that rewrites it) and the canonical origin (seo.base())."""
    if (headers.get("Sec-Fetch-Site") or "same-origin").strip().lower() not in ("same-origin", "none"):
        return False
    origin = (headers.get("Origin") or "").strip()
    if not origin:
        return True
    try:
        got = _host(urlsplit(origin).netloc)
    except ValueError:
        return False
    ours = {_host(headers.get("Host")), _host(headers.get("X-Forwarded-Host"))}
    try:
        import seo
        ours.add(_host(urlsplit(seo.base()).netloc))
    except Exception:
        pass
    return bool(got) and got in ours


def record(body, ip, headers):
    """Count one posted event. -> 'ok', or why it was dropped: 'private', 'origin', 'bad', 'rate'. Never raises."""
    try:
        if private(headers):
            return "private"
        if not same_origin(headers):
            return "origin"
        try:
            key = clean(json.loads(body.decode("utf-8")))
        except (ValueError, UnicodeDecodeError, RecursionError):
            key = None
        if key is None:
            return "bad"
        with _LOCK:
            if not _rate_ok(ip):
                return "rate"
            _ready()
            day = _ST["days"].setdefault(_today(), {})
            k = "|".join(key)
            day[k] = day.get(k, 0) + 1
            _ST["dirty"] = True
            now = time.monotonic()                        # a write is pending already, unless its timer is long overdue (it died)
            start = not _ST["timer"] or now - _ST["timer_at"] > 4 * FLUSH_S
            if start:
                _ST["timer"], _ST["timer_at"] = True, now
        if start:
            try:
                _schedule()
            except Exception as e:                        # no thread to spare right now: the event IS counted; the next one tries again
                with _LOCK:
                    _ST["timer"] = False
                    _ST["error"] = f"write not scheduled: {type(e).__name__}: {str(e)[:120]}"
        return "ok"
    except Exception as e:                                # the counter is never worth a failed request
        _ST["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return "bad"


def _schedule():
    """One write FLUSH_S from now (a one-shot daemon timer: an idle server keeps no thread for this)."""
    t = threading.Timer(FLUSH_S, _timed)
    t.daemon = True
    t.start()


def _timed():
    with _LOCK:
        _ST["timer"] = False
    flush()


def reset():
    """Forget everything in memory (tests; the file is left alone)."""
    with _LOCK:
        _ST.update(path=None, days={}, loaded=False, dirty=False, timer=False, timer_at=0.0, flushed_at=None, error=None, set_aside=None, read_after=0.0)
        _RATE.update(minute=0, hits={})


def flush():
    """Write the totals to the file (temp file + os.replace). -> True when the file now holds them. A failure keeps counting in
    memory and is retried with the next counted event."""
    with _IO:
        try:
            with _LOCK:
                path = _ready()
                if not _ST["dirty"]:
                    return True
                if not _ST["loaded"]:                     # the file exists but could not be read: never write over it
                    _ST["error"] = "the totals file could not be read; counting in memory"
                    return False
                cut = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
                for d in [d for d in _ST["days"] if d < cut]:
                    del _ST["days"][d]
                data = json.dumps({"about": "Daily totals of /start page events. No per-visit rows.",
                                   "days": {d: dict(sorted(ks.items())) for d, ks in sorted(_ST["days"].items())}},
                                  separators=(",", ":")).encode("utf-8")
                _ST["dirty"] = False
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_bytes(data)
                os.replace(tmp, path)
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise
            with _LOCK:
                if _ST["path"] == path:
                    _ST["flushed_at"], _ST["error"] = datetime.now(timezone.utc).isoformat(timespec="seconds"), None
            return True
        except Exception as e:
            with _LOCK:
                _ST["dirty"] = True
                _ST["error"] = f"{type(e).__name__}: {str(e)[:120]}"
            return False


def handle_post(h, n, count=True):
    """POST PATH. n = the request's Content-Length. Over MAX_BODY: refused unread. Otherwise the body is read (keep-alive stays in
    step) and the answer is 204 whatever happened to the event."""
    if n > MAX_BODY:
        h.close_connection = True
        return h.send(413, {"error": "request too large"})
    body = h.rfile.read(n) if n else b""
    if count:
        record(body, h.client_ip(), h.headers)
    return h.send(204, b"", "text/plain")


def admin_view():
    """The totals as the admin route shows them: memory first (so it works with a read-only data dir), newest day first."""
    with _LOCK:
        try:
            path = str(_ready())
        except Exception as e:
            path, _ST["error"] = None, f"{type(e).__name__}: {str(e)[:120]}"
        days = {d: dict(ks) for d, ks in _ST["days"].items()}
        store = {"file": path, "flushed_at": _ST["flushed_at"], "pending": _ST["dirty"], "error": _ST["error"],
                 "corrupt_file_set_aside": _ST["set_aside"]}
    out, total = [], {}
    for d in sorted(days, reverse=True):
        rows, pages = [], {}
        for k, n in sorted(days[d].items()):
            v, a, e, pos, plan = k.split("|")
            rows.append({"variant": v, "angle": a, "event": e, "position": pos, "plan": plan, "count": n})
            pg = pages.setdefault((v, a), {"variant": v, "angle": a, "views": 0, "sport_taps": 0, "rows_more": 0, "join_clicks": 0,
                                           "join_weekly": 0, "join_monthly": 0, "discord_clicks": 0, "join_by_position": {}})
            name = {"view": "views", "sport_tap": "sport_taps", "rows_more": "rows_more", "join_click": "join_clicks",
                    "discord_click": "discord_clicks"}[e]
            pg[name] += n
            if e == "join_click":
                pg["join_" + plan] += n
                pg["join_by_position"][pos] = pg["join_by_position"].get(pos, 0) + n
            total[e] = total.get(e, 0) + n
        out.append({"date": d, "pages": list(pages.values()), "rows": rows})
    return {"what": "Daily totals of /start page events (UTC days). No IP address, user agent, cookie, referrer or per-visit row "
                    "is stored. Requests with Global Privacy Control or Do Not Track are not counted.",
            "events": list(EVENTS), "positions": list(POSITIONS), "plans": list(PLANS), "angles": list(ANGLES),
            "variants": list(VARIANTS), "totals": total, "days": out, "storage": store}
