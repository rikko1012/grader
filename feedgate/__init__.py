"""feedgate - one shared pacing / hold / budget store per provider host, per service (feeds-noblock-1221, owner
2026-12-21: "These are open feeds, we should never get blocks").

Why: PrizePicks' partner API, Underdog and Polymarket gamma were each read by many independent pollers (web: CS2, Dota,
LoL lines, LoL center; sports: NBA/NFL lines, soccer, tennis, new-sports quotes / Underdog) whose spacing and
Retry-After holds lived in each process (or, for PrizePicks, only inside the sports service's soccer/tennis/NBA paths).
Nothing stopped several of them sending to the same host in the same second, or one of them sending while another had
just been told 429 / 403.

What it does, per gated host (HOSTS), shared by every process of one service through one small SQLite file:
  - holds: a 429 / 403 / 503+Retry-After answer stops EVERY poller of the service from sending to that host until the
    hold ends (Retry-After in full up to MAX_HOLD_S; a 429 without one = HOLD_429_S, a 403 without one = HOLD_403_S).
    The table is `holds(host, until)` - the same schema the sports service's request-holds.db already uses, so the
    sports soccer / tennis / NBA-NFL / Kalshi code and this gate read each other's holds.
  - a global minimum gap between two sends to the host from any process of the service (a reserved slot, as
    sports/kalshi_pace: no transaction is ever held across a sleep or a request).
  - a rolling-hour request budget per host: past it, nothing is sent until the oldest send of the hour ages out.
  - shared results: pollers asking for the same endpoint + params within max_age share ONE fetch (a cross-process lease
    makes the second asker wait for the first one's answer instead of sending its own).
A gate that says "not now" raises Held: no request was sent. Callers keep their last board (never a failure state).

The store holds only host names, epoch seconds, counts and the raw public response bodies of shared endpoints (no
account, header or member data). When the file cannot be opened the gate falls back to a per-process in-memory store
(the same rules inside this process) - it never stops a feed because of its own bookkeeping.

Scope - one service: the web service (CS2 web process, the LoL center worker, the Dota workers) shares
<CS2_DATA_DIR>/.cache/request-holds.db; the sports service (every scheduler job process) shares its expansion
request-holds.db. The two Render services do NOT share a hold: they have separate disks and no common store (the sports
service has no HLTV database DSN; the only link is web -> sports over HTTP with a token the web mints for owner-only
admin routes, and sports has no route or credential back to web). Sharing holds across them would need a new
authenticated endpoint plus a recurring cross-service request on both sides - a separate, reviewed change. Until then
each service honours every refusal it receives itself, and both budgets are sized so that the sum stays polite.

Standard library only: importable from CS2 (top level), lol/ and sports/ without breaking their isolation rules.

Environment (per Render service):
  FEEDGATE=0          rollback: every gated reader sends exactly as before (no gate, no shared results)
  FEEDGATE_SHARE=0    rollback of the shared results only (pacing / holds / budget stay)
  FEEDGATE_DB         the store file (default: the service's own, see path_for)
  FEEDGATE_GAP_<PP|UD|GAMMA>, FEEDGATE_BUDGET_<PP|UD|GAMMA>   override one host's gap (s) / requests per hour
  FEEDGATE_403_HOLD_S, FEEDGATE_429_HOLD_S                    the holds used when the provider gives no Retry-After
"""
from __future__ import annotations

import hashlib
import math
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

HOSTS = {"partner-api.prizepicks.com": "PP", "api.underdogfantasy.com": "UD", "gamma-api.polymarket.com": "GAMMA"}
# per tag: minimum seconds between two sends from any process of the service, and requests per rolling hour per service.
# Budgets sit above each service's steady state (simulated web: PP ~117/h, UD ~53/h after de-duplication; sports from
# its job cadences: PP ~550-600/h, UD ~210/h - estimates, not measured) and stop runaway / restart bursts.
GAPS = {"PP": 2.0, "UD": 1.0, "GAMMA": 1.0}
# The sports service already spaces EVERY PrizePicks send of every job 3 s apart through the same request-holds.db
# (expansion_sources pace; its soccer / tennis reads may not wait at all): a second gap there would only stack waits.
GAPS_BY_SERVICE = {"sports": {"PP": 0.0}}
BUDGETS = {"web": {"PP": 360, "UD": 240, "GAMMA": 900}, "sports": {"PP": 900, "UD": 600, "GAMMA": 900}}
HOUR = 3600.0
MAX_HOLD_S = 6 * 3600.0          # a provider Retry-After is honoured in full up to this (only a garbage value is cut)
HOLD_429_S = 60.0
HOLD_403_S = 300.0
LEASE_S = 60.0                   # a shared fetch in flight: other askers wait at most this for its answer
SHARE_KEEP_S = 3600.0            # shared bodies older than this are deleted
MEM_RETRY_S = 30.0              # after the store file failed, the in-memory fallback is used this long, then the file again
SHARE_MAX_BYTES = 64_000_000     # total shared bodies kept per service; past it a new body is simply not shared


def enabled():
    return os.environ.get("FEEDGATE", "1").strip().lower() not in ("0", "off", "false", "no")


def share_enabled():
    return enabled() and os.environ.get("FEEDGATE_SHARE", "1").strip().lower() not in ("0", "off", "false", "no")


def tag(host):
    return HOSTS.get(str(host or "").lower().split(":")[0])


def gated(host):
    return enabled() and tag(host) is not None


def _env_float(name, default):
    try:
        v = os.environ.get(name)
        return float(v) if v not in (None, "") else float(default)
    except ValueError:
        return float(default)


def gap_s(host, service="web"):
    t = tag(host)
    if not t:
        return 0.0
    return max(0.0, _env_float(f"FEEDGATE_GAP_{t}", GAPS_BY_SERVICE.get(service, {}).get(t, GAPS.get(t, 1.0))))


def budget(host, service):
    t = tag(host)
    if not t:
        return None
    return max(1, int(_env_float(f"FEEDGATE_BUDGET_{t}", BUDGETS.get(service, BUDGETS["web"]).get(t, 600))))


def retry_after_s(value, now=None):
    """Retry-After header -> seconds (delta-seconds or an HTTP date); None when absent / unreadable."""
    v = str(value or "").strip()
    if not v:
        return None
    try:
        return max(0.0, float(v))
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        return max(0.0, parsedate_to_datetime(v).timestamp() - (time.time() if now is None else now))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def path_for(service, fallback=None):
    """The service's store. FEEDGATE_DB wins. web (CS2 web process, the LoL worker, the Dota workers - one disk): the
    CS2 data dir's .cache/request-holds.db. sports: the caller passes its expansion request-holds.db (fallback)."""
    if os.environ.get("FEEDGATE_DB"):
        return Path(os.environ["FEEDGATE_DB"])
    if service == "web" and os.environ.get("CS2_DATA_DIR"):
        return Path(os.environ["CS2_DATA_DIR"]) / ".cache" / "request-holds.db"
    if fallback is not None:
        return Path(fallback)
    return Path(__file__).resolve().parent.parent / ".cache" / "request-holds.db"


class _Headers(dict):
    def get(self, k, default=None):                          # case-insensitive enough for "Retry-After"
        for key, v in self.items():
            if key.lower() == str(k).lower():
                return v
        return default


class _Resp:
    """Looks enough like a refused requests.Response for callers that read e.response.headers['Retry-After']."""
    def __init__(self, wait):
        self.status_code = None
        self.headers = _Headers({"Retry-After": str(max(1, int(math.ceil(wait))))})


class Held(RuntimeError):
    """No request was sent: the host is held (provider Retry-After / 403 / 429), its hourly budget is spent, or the next
    send slot is further away than the caller may wait. `until` = epoch seconds when a send may go out again."""
    def __init__(self, host, until, reason, now=None):
        now = time.time() if now is None else now
        self.host, self.until, self.reason = host, float(until), reason
        self.wait = max(0.0, self.until - now)
        self.retry_after = self.wait
        self.response = _Resp(self.wait)
        self.held = True
        super().__init__(f"{host} not requested ({reason}) until {time.strftime('%H:%M:%SZ', time.gmtime(self.until))}")


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS holds (host TEXT PRIMARY KEY, until REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS feedgate_pace (host TEXT PRIMARY KEY, slot REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS feedgate_sends (host TEXT NOT NULL, at REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS feedgate_sends_host_at ON feedgate_sends(host, at)",
    "CREATE TABLE IF NOT EXISTS feedgate_meta (host TEXT PRIMARY KEY, reason TEXT, denied INTEGER NOT NULL DEFAULT 0, "
    "refused INTEGER NOT NULL DEFAULT 0, last_status INTEGER, last_at REAL)",
    "CREATE TABLE IF NOT EXISTS feedgate_shared (key TEXT PRIMARY KEY, fetched_at REAL NOT NULL DEFAULT 0, "
    "file TEXT, size INTEGER NOT NULL DEFAULT 0, lease_until REAL NOT NULL DEFAULT 0, lease_owner TEXT, "
    "reused INTEGER NOT NULL DEFAULT 0, fetched INTEGER NOT NULL DEFAULT 0)",
)


class Gate:
    """One service's gate over one store file. clock / sleep are injectable (tests drive a fake clock)."""

    def __init__(self, path, service="web", clock=None, sleep=None):
        # resolved at call time (not bound at import), so a process-wide clock / sleep stand-in applies here too
        self.clock = clock or (lambda: time.time())
        self.sleep = sleep or (lambda s: time.sleep(s))
        self.path, self.service = Path(path), service
        self._mem = None                   # the in-memory fallback connection (this process only)
        self._mem_since = 0.0
        self._mem_lock = threading.RLock()
        self._ready = False

    # ------------------------------------------------------------------ storage
    def _connect(self):
        if self._mem is not None and time.monotonic() - self._mem_since > MEM_RETRY_S:
            with self._mem_lock:               # the file failed a while ago: try it again (the shared store wins)
                self._mem, self._ready = None, False
        if self._mem is None:
            con = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                con = sqlite3.connect(self.path, timeout=2.0, isolation_level=None)
                if not self._ready:
                    for s in _SCHEMA:
                        con.execute(s)
                    self._ready = True
                return con, None
            except (sqlite3.Error, OSError):
                if con is not None:            # a half-opened file connection is never leaked
                    try:
                        con.close()
                    except sqlite3.Error:
                        pass
                with self._mem_lock:
                    if self._mem is None:
                        mem = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
                        for s in _SCHEMA:
                            mem.execute(s)
                        self._mem, self._mem_since = mem, time.monotonic()
        self._mem_lock.acquire()
        return self._mem, self._mem_lock

    def _txn(self, fn):
        """Run fn(con) in one short write transaction (never across a sleep or a request)."""
        for attempt in range(2):
            con, lock = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                try:
                    out = fn(con)
                except BaseException:
                    con.execute("ROLLBACK")
                    raise
                con.execute("COMMIT")
                return out
            except sqlite3.Error:
                if lock is None and attempt == 0:
                    with self._mem_lock:       # the file is unusable (locked for > 2 s, disk full...): this process only
                        if self._mem is None:
                            mem = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
                            for s in _SCHEMA:
                                mem.execute(s)
                            self._mem, self._mem_since = mem, time.monotonic()
                    continue
                raise
            finally:
                if lock is None:
                    con.close()
                else:
                    lock.release()

    @staticmethod
    def _meta(con, host, **kw):
        con.execute("INSERT OR IGNORE INTO feedgate_meta(host) VALUES (?)", (host,))
        for k, v in kw.items():
            if k in ("denied", "refused"):
                con.execute(f"UPDATE feedgate_meta SET {k} = {k} + ? WHERE host = ?", (int(v), host))
            else:
                con.execute(f"UPDATE feedgate_meta SET {k} = ? WHERE host = ?", (v, host))

    # ------------------------------------------------------------------ pacing / holds / budget
    def _stop(self, con, host, now):
        """(until, reason) when nothing may be sent to host now, else None."""
        row = con.execute("SELECT until FROM holds WHERE host = ?", (host,)).fetchone()
        if row and row[0] and row[0] > now:
            return row[0], "hold"
        cap = budget(host, self.service)
        n, first = con.execute("SELECT COUNT(*), MIN(at) FROM feedgate_sends WHERE host = ? AND at > ?",
                               (host, now - HOUR)).fetchone()
        if cap is not None and n >= cap:
            return (first or now) + HOUR, "budget"
        return None

    def blocked(self, host):
        """(until, reason) when a send to host would be refused right now (a hold or a spent budget), else None. Read
        only: no slot is taken. Cheap enough for a board's start decision."""
        if not gated(host):
            return None
        now = self.clock()
        try:
            return self._txn(lambda con: self._stop(con, host, now))
        except sqlite3.Error:
            return None

    def before(self, host, max_wait=30.0):
        """Reserve the next send to host for this caller and sleep until it. Raises Held (nothing to send) when the host
        is held, its hourly budget is spent, or the slot is more than max_wait away. Returns the seconds slept."""
        if not gated(host):
            return 0.0
        gap = gap_s(host, self.service)

        def reserve(con):
            now = self.clock()
            stop = self._stop(con, host, now)
            if stop:
                self._meta(con, host, denied=1, reason=stop[1])
                return ("held",) + stop + (now,)
            row = con.execute("SELECT slot FROM feedgate_pace WHERE host = ?", (host,)).fetchone()
            last = row[0] if row and row[0] <= now + max(4 * gap, 60.0) else None   # far ahead = a clock jump
            at = max(now, last + gap) if last is not None else now
            if at - now > max_wait:
                self._meta(con, host, denied=1, reason="pace")
                return ("held", at, "pace", now)
            con.execute("INSERT INTO feedgate_pace(host, slot) VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET slot = "
                        "excluded.slot", (host, at))
            con.execute("INSERT INTO feedgate_sends(host, at) VALUES (?, ?)", (host, at))
            con.execute("DELETE FROM feedgate_sends WHERE host = ? AND at <= ?", (host, now - HOUR))
            return ("go", at, None, now)
        kind, at, reason, now = self._txn(reserve)
        if kind == "held":
            raise Held(host, at, reason, now)
        slept = max(0.0, at - now)
        if slept:
            self.sleep(slept)
        # another process may have been told 429 / 403 while this one slept: re-check the hold before sending
        now2 = self.clock()
        row = self._txn(lambda con: con.execute("SELECT until FROM holds WHERE host = ?", (host,)).fetchone())
        if row and row[0] and row[0] > now2:
            raise Held(host, row[0], "hold", now2)
        return slept

    def hold(self, host, until, reason="hold", status=None):
        now = self.clock()
        until = min(float(until), now + MAX_HOLD_S)

        def put(con):
            con.execute("INSERT INTO holds(host, until) VALUES (?, ?) ON CONFLICT(host) DO UPDATE SET until = "
                        "max(holds.until, excluded.until)", (host, until))
            self._meta(con, host, refused=1, reason=reason, last_status=status, last_at=now)
        self._txn(put)
        return until

    def after(self, host, status, retry_after=None):
        """Record one answer. 429 / 403 / 503-with-Retry-After hold the host for EVERY poller of the service. Returns the
        hold's end (epoch) or None."""
        if not gated(host) or status is None:
            return None
        now = self.clock()
        ra = retry_after if isinstance(retry_after, (int, float)) else retry_after_s(retry_after, now)
        if status == 429:
            wait = ra if ra is not None else _env_float("FEEDGATE_429_HOLD_S", HOLD_429_S)
        elif status == 403:
            wait = ra if ra is not None else _env_float("FEEDGATE_403_HOLD_S", HOLD_403_S)
        elif status == 503 and ra is not None:
            wait = ra
        else:
            try:
                self._txn(lambda con: self._meta(con, host, last_status=int(status), last_at=now))
            except sqlite3.Error:
                pass
            return None
        try:
            return self.hold(host, now + max(1.0, wait), reason=f"http {status}", status=int(status))
        except sqlite3.Error:
            return None

    # ------------------------------------------------------------------ shared results
    def _body_path(self, key):
        return self.path.parent / "feedgate-bodies" / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".bin")

    def _file_for(self, key, name):
        """Only the original cache name or an immutable generation for this key."""
        base = self._body_path(key)
        if name == base.name:
            return base
        if isinstance(name, str) and name.startswith(base.stem + ".") and name.endswith(".bin"):
            token = name[len(base.stem) + 1:-4]
            if len(token) == 32 and all(c in "0123456789abcdef" for c in token):
                return base.with_name(name)
        return None

    def _read_generation(self, key, name, size):
        file = self._file_for(key, name)
        try:
            if file and isinstance(size, int) and 0 <= size <= SHARE_MAX_BYTES and file.stat().st_size == size:
                body = file.read_bytes()
                if len(body) == size:
                    return body
        except OSError:
            pass
        return None

    def shared(self, key, max_age, fetch, wait_s=LEASE_S, poll_s=0.25):
        """Share successful public reads. A waiter that times out takes a new lease before it sends.
        A slow response from an older lease cannot overwrite a more recent read, even in one thread."""
        if not share_enabled() or max_age <= 0:
            return fetch(), self.clock(), False
        me = uuid.uuid4().hex
        deadline = self.clock() + max(0.0, wait_s)
        missing = None
        while True:
            def look(con):
                # A second process may publish while we wait to take the database lock.
                now = self.clock()
                row = con.execute("SELECT fetched_at, file, lease_until, size FROM feedgate_shared WHERE key = ?",
                                  (key,)).fetchone()
                if row and row[0] and 0 <= now - row[0] <= max_age and row[1] and row[1] != missing:
                    con.execute("UPDATE feedgate_shared SET reused = reused + 1 WHERE key = ?", (key,))
                    return "fresh", row
                if row and row[2] > now and now < deadline:
                    return "wait", None
                con.execute("INSERT INTO feedgate_shared(key, lease_until, lease_owner) VALUES (?, ?, ?) ON CONFLICT(key) "
                            "DO UPDATE SET lease_until = excluded.lease_until, lease_owner = excluded.lease_owner",
                            (key, now + LEASE_S, me))
                return "mine", row
            try:
                state, row = self._txn(look)
            except sqlite3.Error:
                return fetch(), self.clock(), False
            if state == "fresh":
                body = self._read_generation(key, row[1], row[3])
                if body is not None:
                    return body, row[0], True
                missing = row[1]  # generation missing or changed during a read: re-check the pointer / take a lease
                continue
            if state == "wait":
                self.sleep(max(0.0, min(max(0.01, poll_s), deadline - self.clock())))
                continue
            break
        try:
            body = fetch()
        except BaseException:
            try:
                self._txn(lambda con: con.execute("UPDATE feedgate_shared SET lease_until = 0 WHERE key = ? AND "
                                                  "lease_owner = ?", (key, me)))
            except sqlite3.Error:
                pass
            raise
        at = self.clock()
        return self._store(key, body, at, me, row[1] if row else None, max_age)

    def _store(self, key, body, at, me, previous, max_age):
        # Write a unique generation outside SQLite. Only its committed pointer makes it visible.
        # Admission, expiry and the byte check share a single transaction across all writers.
        base = self._body_path(key)
        file = base.with_suffix("." + me + ".bin")
        staged = False
        published = False
        try:
            if len(body) <= SHARE_MAX_BYTES:
                try:
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(body)
                    staged = True
                except OSError:
                    pass

            def done(con):
                current = con.execute("SELECT lease_owner, file, fetched_at, size FROM feedgate_shared WHERE key = ?",
                                      (key,)).fetchone()
                if not current or current[0] != me:
                    return False, [], current
                old = con.execute("SELECT key, file FROM feedgate_shared WHERE key != ? AND fetched_at < ? "
                                  "AND lease_until <= ?", (key, at - SHARE_KEEP_S, at)).fetchall()
                con.executemany("DELETE FROM feedgate_shared WHERE key = ?", [(k,) for k, _ in old])
                if current[1]:
                    old.append((key, current[1]))
                used = con.execute("SELECT COALESCE(SUM(size), 0) FROM feedgate_shared WHERE key != ?", (key,)).fetchone()[0]
                if not staged or used + len(body) > SHARE_MAX_BYTES:
                    con.execute("UPDATE feedgate_shared SET lease_until = 0, fetched_at = 0, file = NULL, size = 0 "
                                "WHERE key = ?", (key,))
                    return False, old, None
                con.execute("UPDATE feedgate_shared SET fetched_at = ?, file = ?, size = ?, lease_until = 0, "
                            "fetched = fetched + 1 WHERE key = ?", (at, file.name, len(body), key))
                return True, old, None

            published, old, newer = self._txn(done)
            for k, name in old:
                retired = self._file_for(k, name)
                if retired:
                    try:
                        retired.unlink()
                    except OSError:
                        pass
            if newer and newer[1] and newer[1] != previous and 0 <= self.clock() - newer[2] <= max_age:
                current = self._read_generation(key, newer[1], newer[3])
                if current is not None:
                    return current, newer[2], True
        except (sqlite3.Error, OSError):
            pass  # failure to share cannot fail the network read
        finally:
            if not published:
                try:
                    file.unlink()
                except OSError:
                    pass
        return body, at, False

    # ------------------------------------------------------------------ ops
    def status(self):
        """{host: {held_until, sent_last_hour, budget, gap_s, denied, refused, reason, last_status}} plus shared counts.
        Read only; never raises."""
        now = self.clock()
        out = {"service": self.service, "enabled": enabled(), "share": share_enabled(), "hosts": {}}
        try:
            def read(con):
                for host in HOSTS:
                    h = con.execute("SELECT until FROM holds WHERE host = ?", (host,)).fetchone()
                    n = con.execute("SELECT COUNT(*) FROM feedgate_sends WHERE host = ? AND at > ?",
                                    (host, now - HOUR)).fetchone()[0]
                    m = con.execute("SELECT reason, denied, refused, last_status FROM feedgate_meta WHERE host = ?",
                                    (host,)).fetchone() or (None, 0, 0, None)
                    out["hosts"][host] = {"held_until": h[0] if h and h[0] > now else None, "sent_last_hour": n,
                                          "budget": budget(host, self.service), "gap_s": gap_s(host, self.service),
                                          "reason": m[0], "denied": m[1], "refused": m[2], "last_status": m[3]}
                s = con.execute("SELECT COUNT(*), COALESCE(SUM(reused), 0), COALESCE(SUM(fetched), 0), "
                                "COALESCE(SUM(size), 0) FROM feedgate_shared").fetchone()
                out["shared"] = {"keys": s[0], "reused": s[1], "fetched": s[2], "bytes": s[3]}
            self._txn(read)
        except sqlite3.Error as e:
            out["error"] = type(e).__name__
        return out


def key(url, params=None):
    """The shared-result key of one GET: the URL (its own query included) plus the params, sorted."""
    from urllib.parse import parse_qsl, urlsplit, urlunsplit
    parts = urlsplit(url)
    q = sorted(parse_qsl(parts.query, keep_blank_values=True) +
               [(str(k), str(v)) for k, v in (params or {}).items() if v is not None])
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, "&".join(f"{k}={v}" for k, v in q), ""))


_GATES = {}
_GATES_LOCK = threading.Lock()


def gate(service="web", fallback=None):
    """The process-wide Gate for a service's store (one object per path)."""
    p = path_for(service, fallback)
    with _GATES_LOCK:
        g = _GATES.get((service, str(p)))
        if g is None:
            g = _GATES[(service, str(p))] = Gate(p, service)
        return g


def wrap_get(get, service="web", max_wait=30.0):
    """A requests.get-like callable that goes through the gate for gated hosts: before() each send (Held = no send),
    after() each answer (429 / 403 / 503+Retry-After hold the host service-wide). Other hosts pass straight through."""
    from urllib.parse import urlsplit

    def gated_get(url, *a, **kw):
        host = urlsplit(url).hostname
        if not gated(host):
            return get(url, *a, **kw)
        g = gate(service)
        g.before(host, max_wait=max_wait)
        r = get(url, *a, **kw)
        try:
            g.after(host, getattr(r, "status_code", None), (getattr(r, "headers", None) or {}).get("Retry-After"))
        except Exception:                       # noqa: BLE001 - bookkeeping never replaces the answer
            pass
        return r
    return gated_get
