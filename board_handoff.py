"""start-1223 (SCOUT_BOARD_HANDOFF, default on; "0" = every start as before): the board answers members read, carried over a restart.

Every release stops the website and starts it anew. Until Dec 23, 2026 the new process began with nothing: the first NBA board took
7.7 to 75 s. Now the old process writes the finished answers it already holds (compressed, shared by all members, nothing personal) to
one file on the data disk when Render tells it to stop, and the new one sends them until its own first board is made.

A carried answer is sent only while every one of these holds, else the start is as before:
  - the board under it is at most workspace_ready.BOARD_S old (110 s; a slip check refuses a board at 120 s), and no price deadline in
    it ended longer ago than workspace_ready allows for its own answers (GRACE_S);
  - no game in it has reached its lock or start since the answer was made;
  - the program and its tables (code()), every switch and the self-audit holds are the same as when it was made;
  - this process has no board of that sport yet.
The file is read once and deleted at that moment; a copy in memory leaves with its first own board or at its age limit.

early(): whoever opens a board while this process makes it for the first time waits FIRST_WAIT_S at most and is then told to ask again
in a moment (503 + Retry-After, which the page repeats by itself), so no request hangs until the browser gives up."""
import hashlib
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

NAME = "board_handoff.bin"
MAGIC = b"PGBOARDS1\n"
MOST_BYTES = 12 * 1024 * 1024        # all answers together (a full NBA board is 0.8 MB)
MOST_HEAD = 4 * 1024 * 1024          # the text in front of them (two leagues' held rows and the lines the apps took down: under 1 MB)
FIRST_WAIT_S = 9.0                   # the page gives up on a board read after 15 s
RETRY_S = 2
ASKED_S = 1800                       # a sport asked for this recently is made first by the next process
HERE = Path(__file__).resolve().parent
# what an answer is made by: every program file and every table that ships with it (Dec 24, 2026: a hand-kept list of 21 files left out
# modules that decide a chance, a letter or a stake). Pages, styles and tests are not in it: a release of only those carries the boards on.
KINDS = (".py", ".json", ".csv", ".gz")
SWITCHES = re.compile(r"^(SCOUT|SPORTS|EXPANSION|NEWSPORTS?|NBA|NFL|SOCCER|TENNIS|UI|PICKEM|KALSHI|AUTOBUILD)_|^RENDER$")
_TIMES = re.compile(rb'"(?:lock_utc|start_utc)"\s*:\s*"([^"]{10,40})"')
_LOCK = threading.Lock()
_NOTED, _KEPT, _RUNS, _DONE = {}, {}, {}, set()
_CODE = [None]
FIRST = []                           # sports members were reading when the last process stopped, the latest asked first
_READ = threading.Event()            # set = the last process's file has been looked at (or nobody said it would be)
_READ.set()
READ_WAIT_S = 4.0
STATS = {"saved": None, "loaded": None, "sent": 0, "asked_again": 0, "refused": {}}
_RETRIES = {}  # sport -> why a real board request was asked to retry. No query strings, member or offer IDs.
_WAITING_FOR = {}
_PHASES = ("warm queue", "assembly queue", "league queue", "snapshot", "renewal", "listing",
           "grades", "comparison", "tail", "publication", "repair")
_REASONS = ("board replaced", "switch or hold changed", "document too old", "research ready", "price or list ended",
            "board too old", "price source gone", "newer prices", "research retry", "forecast replaced", "offer withdrawn",
            "changed during build")


def on():
    return os.environ.get("SCOUT_BOARD_HANDOFF", "1").strip().lower() not in ("0", "false", "off", "no")


def reset():
    global _KEPT
    with _LOCK:
        for d in (_NOTED, _KEPT, _RUNS, _RETRIES, _WAITING_FOR):
            d.clear()
        # A prior load's 110 s timer owns the previous mapping. It must
        # never expire a later generation after a reset in the same process.
        _KEPT = {}
        _DONE.clear()
        del FIRST[:]
        STATS.update(saved=None, loaded=None, sent=0, asked_again=0, refused={})


def code():
    """One number for the program text that makes the answers (1,500 files, 45 MB: 0.3 s, once per process, one file in memory at a time)."""
    if _CODE[0] is None:
        h = hashlib.sha256()
        for folder, below, names in os.walk(HERE):
            below[:] = sorted(d for d in below if d not in ("tests", "__pycache__", "node_modules") and not d.startswith("."))
            for name in sorted(names):
                if name.endswith(KINDS) or name == "requirements.txt":
                    path = Path(folder) / name
                    text = path.read_bytes()
                    if not name.endswith(".gz"):
                        text = text.replace(b"\r\n", b"\n")
                    h.update(f"{path.relative_to(HERE).as_posix()}\0{len(text)}\0".encode("utf-8", "replace") + text)
        _CODE[0] = h.hexdigest()
    return _CODE[0]


def _code_early():
    """Worked out soon after the start, so that save() has it at once when the process is asked to stop."""
    try:
        code()
    except OSError:                                      # save() tries again; without it nothing is carried over
        pass


def state_of(sport):
    """One number for the switches and the held lines an answer depends on. Values are never written, only this digest."""
    import self_audit
    env = sorted((k, v) for k, v in os.environ.items() if SWITCHES.match(k))
    holds = sorted((str(k), repr(v)) for k, v in (self_audit.holds_of(sport) or {}).items())
    return hashlib.sha256(repr((env, self_audit.enabled(), holds)).encode("utf-8", "replace")).hexdigest()


def first_lock(body, after):
    """The first lock or start in the answer that comes after `after` (None = none does). Raises on a time nobody can read."""
    due = None
    for raw in set(_TIMES.findall(body)):
        t = datetime.fromisoformat(raw.decode("ascii").replace("Z", "+00:00"))
        if t.tzinfo is None:
            raise ValueError("time without a zone")
        ts = t.timestamp()
        if ts > after and (due is None or ts < due):
            due = ts
    return due


def note(sport, body, snap, now=None):
    """A board answer other than NBA / NFL just went out: remember which one (its address and size, never the answer itself) and how old
    the board under it is, so that save() can tell whether the kept compressed copy is that very answer."""
    if on() and isinstance(body, bytes) and snap:
        import supplemental_quotes as sq
        now = time.time() if now is None else now
        cur = sq.CACHE.get(sport)
        priced = b'"comparison_rows":' in body[-sq.MAX_BYTES:]
        ends = [x for x in (snap.get("exchange_due"), snap.get("price_due"), snap.get("open_until"), cur[6] if cur and priced else None) if x]
        known, proof, basis = not (priced and cur is None), snap.get("history_until"), None
        if sport == "nhl":
            import grade_every
            import league_ready
            # This legacy path also has to prove the exact prices, not just
            # whichever supplemental publication is current at shutdown.
            priced = priced or b'"novig_rows":' in body[-sq.MAX_BYTES:]
            exact = cur and cur[5] is grade_every.origin(sport, body)
            retry, proof = grade_every.cache_limits(sport, body, cur[0] if exact else None, proof)
            if exact:
                ends.append(cur[6])
            ends.extend((league_ready._hard(sport, snap), retry))
            basis = league_ready._nhl_stamp(snap) if snap.get("body") is not None else None
            known = bool(basis and snap.get("built_at") and (not priced or exact) and min(ends) > now)
        _NOTED[sport] = (id(body), len(body), snap.get("at") or 0, min((x for x in ends if x > now), default=None), now,
                         known, proof, basis)


def _hockey_current(owner, basis, now, short=None):
    """Shutdown only. A new hold or retired publication wins even if the old bytes are still in either cache."""
    import league_ready as lr
    try:
        snap = lr._slot("nhl")
        if not snap or snap.get("body") is None or snap["at"] > now:
            return False
        if short is not None:
            # The source answer can be retired while this exact cut still
            # holds. Its own publication and deadline govern the surviving rows.
            return (lr.league_cut.current("nhl", owner, now) is short
                    and lr._READY.get("nhl") is owner and owner.get("cut") is short
                    and lr._slot("nhl") is snap and short["pub"] == snap.get("pub"))
        # A 304 can advance only the receipt time. Retain the original
        # age and deadlines; never adopt a replacement's extra lifetime.
        if owner is not None:
            if (owner.get("unknown_prices") or lr._why_not("nhl", owner, now)
                    or owner["src"] != hash(snap["body"])
                    or (owner.get("comparison_snap") and owner["comparison_snap"] != lr._nhl_clock(snap))
                    or min(owner["until"], owner["hard"]) > lr._hard("nhl", snap)):
                return False
        elif not basis or snap["at"] < basis[1] or (basis[0], snap["at"], *basis[2:]) != lr._nhl_stamp(snap):
            return False
        return lr._READY.get("nhl") is owner and lr._slot("nhl") is snap and not (owner and owner.get("nhl_retired"))
    except Exception:  # noqa: BLE001 - a failed final check skips only this league
        return False


def _answers(srv, now):
    """[(sport, entry)] of what this process holds finished and compressed right now. Nothing is made here."""
    import board_nowait
    import league_ready
    import workspace_ready as wr
    out, gone = [], set()
    for sport, e in list(wr._READY.items()):
        if e.get("nowait"):                              # as members read it at this moment, or not at all
            try:
                sent = None if wr._why_not(srv, sport, e, now) else board_nowait.ready(e, now)
                if sent and sent.get("br"):
                    until, proof = min(e["nowait"].first, e["until"]) if sent is e else sent["until"], e.get("proof_until")
                    if sent is not e:                    # what ended before is out of it: the copy's own end is the hard one
                        proof = sent["until"]
                    out.append((sport, {"body": sent["body"], "br": sent["br"], "etag": sent["etag"], "at": e["at"], "snap_at": e["snap_at"],
                                        "until": until if until < 1e12 else None, "proof_until": proof, "odd": board_nowait.odd(e["nowait"])}))
            except Exception:                            # noqa: BLE001 - this one is not carried over
                _refuse("not saved")
            continue
        if e.get("br") and not wr.withdrawn(sport, e.get("listing_basis"), now):
            until = e["until"]
            out.append((sport, {"body": e["body"], "br": e["br"], "etag": e["etag"], "at": e["at"], "snap_at": e["snap_at"],
                                "until": until if until < 1e12 else None, "proof_until": e.get("proof_until")}))
    for sport, e in list(league_ready._READY.items()):   # every other league's (its text is not kept: save() unpacks it)
        retired, cut = False, None
        if league_ready.league_cut.on(sport):        # the leagues of league_cut, unless given up: soccer and tennis as before
            try:
                if retired := league_ready.withdrawn(sport, e, now):
                    cut = league_ready.league_cut.current(sport, e, now)
            except Exception:                            # noqa: BLE001 - this league is not carried over, the others are
                retired, cut = True, None
        if retired:
            # A line left or moved, or a hold came, since this answer was made. Only its short copy (league_cut) may go on, to its own end.
            gone.add(sport)
            if cut and cut["br"]:
                out.append((sport, {"body": None, "br": cut["br"], "etag": cut["etag"], "at": cut["from"], "snap_at": e["snap_at"],
                                    "owner": e, "short": cut,
                                    **dict.fromkeys(("until", "proof_until"), cut["until"] if cut["until"] < 1e12 else None)}))
        elif e.get("br") and sport in league_ready.LEAGUES and now < e["hard"]:
            if sport == "nhl" and not _hockey_current(e, None, now):
                continue
            until = min(e["until"], e["hard"])
            out.append((sport, {"body": None, "br": e["br"], "etag": e["etag"], "at": e["at"], "snap_at": e["snap_at"],
                                "until": until if until < 1e12 else None, "proof_until": e.get("proof_until"), "owner": e}))
    for sport, (oid, size, snap_at, until, _, known, proof, basis) in list(_NOTED.items()):
        hit = getattr(srv, "_RESULTS", {}).get(("!br", ("ws_board", sport)))
        if sport in gone or any(s == sport for s, _ in out):
            continue
        if not hit or not known or not hit[2] or not isinstance(hit[1], tuple):
            continue
        body, etag = hit[1]
        if sport == "nhl" and (until is None or now >= until or not _hockey_current(None, basis, now)):
            continue
        if id(body) == oid and len(body) == size:        # the entry holds that object, so its address cannot be another one's
            out.append((sport, {"body": body, "br": hit[2], "etag": etag, "at": min(hit[0], now),
                                "snap_at": snap_at, "until": until, "proof_until": proof, "basis": basis}))
    return out


def _asked(now):
    import league_ready
    import workspace_ready as wr
    at = {**{s: n[4] for s, n in list(_NOTED.items())}, **dict(league_ready._ASKED), **dict(wr._ASKED)}
    return [s for s, t in sorted(at.items(), key=lambda x: -x[1]) if now - t < ASKED_S]


def save(srv, folder, now=None):
    """Write the answers this process holds. One file, replaced in one step. -> what was written."""
    import workspace_ready as wr
    live_clock = now is None
    now = time.time() if live_clock else now
    done, parts, total = [], [], 0
    if not on():
        return done
    for sport, e in sorted(_answers(srv, now), key=lambda x: x[0] not in wr.SPORTS):
        try:
            if now - e["snap_at"] >= wr.BOARD_S or total + len(e["br"]) > MOST_BYTES:
                continue
            body = e["body"]
            if body is None:
                import brotli
                body = brotli.decompress(e["br"])
            if sport in ("nfl", "nba") and b'"listing_price":' in body:
                continue  # a new process must reacquire this panel
            row = {"sport": sport, "etag": e["etag"], "at": e["at"], "snap_at": e["snap_at"], "until": e["until"],
                   "proof_until": e.get("proof_until"), "lock": first_lock(body, e["at"]), "state": state_of(sport), "size": len(body),
                   "bytes": len(e["br"]), "sha": hashlib.sha256(e["br"]).hexdigest(), **({"odd": e["odd"]} if "odd" in e else {})}
            # Decompression and state_of() can race the last publication.
            if sport == "nhl":
                checked = time.time() if live_clock else now
                if not _hockey_current(e.get("owner"), e.get("basis"), checked, e.get("short")):
                    continue
        except Exception:                                # noqa: BLE001 - this one is not carried over
            continue
        done.append(row)
        parts.append(e["br"])
        total += len(e["br"])
    import board_nowait
    head = json.dumps({"saved_at": now, "code": code(), "asked": _asked(now), "boards": done,
                       **({"gone": board_nowait.ledger()} if board_nowait.on() else {})}, separators=(",", ":")).encode()
    path = Path(folder) / NAME
    tmp = path.with_name(NAME + ".tmp")
    with open(tmp, "wb") as f:
        f.write(MAGIC + str(len(head)).encode() + b"\n" + head)
        for p in parts:
            f.write(p)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    STATS["saved"] = {"boards": [r["sport"] for r in done], "bytes": total}
    return done


def expect():
    """The start says a load() follows: a reader who comes before it is over waits for it (READ_WAIT_S at most)."""
    if on():
        _READ.clear()


def load(folder, now=None):
    """Read and delete the file of the last process. Never raises; anything odd = nothing was carried over."""
    try:
        return _load(folder, now)
    finally:
        _READ.set()
        if on() and _CODE[0] is None:                    # there was no file to compare with
            threading.Thread(target=_code_early, name="handoff-code", daemon=True).start()


def _load(folder, now=None):
    import workspace_ready as wr
    now = time.time() if now is None else now
    path = Path(folder) / NAME
    raw = None
    try:
        path.with_name(NAME + ".tmp").unlink(missing_ok=True)
        if path.is_file():
            if path.stat().st_size <= MOST_BYTES + MOST_HEAD:
                raw = path.read_bytes()
            path.unlink()
    except OSError:
        raw = None                                       # a file that cannot be deleted is not used: it would be read again
    if not raw or not on():
        return []
    try:
        if not raw.startswith(MAGIC):
            raise ValueError("not ours")
        cut = raw.index(b"\n", len(MAGIC))
        size = int(raw[len(MAGIC):cut])
        doc = json.loads(raw[cut + 1:cut + 1 + size])
        FIRST[:] = [s for s in doc["asked"] if isinstance(s, str)][:20]
        import board_nowait
        if board_nowait.on():
            board_nowait.recall(doc.get("gone"), now)
        at, got = cut + 1 + size, []
        same = doc["code"] == code()
        for r in doc["boards"]:
            br = raw[at:at + r["bytes"]]
            at += r["bytes"]
            why = ("other program" if not same else "damaged" if hashlib.sha256(br).hexdigest() != r["sha"]
                   else "too old" if not 0 <= now - r["snap_at"] < wr.BOARD_S else None)
            if why:
                _refuse(why)
                continue
            _KEPT[r["sport"]] = {**r, "br": br, "body": None}
            got.append(r["sport"])
        STATS["loaded"] = {"boards": got, "file_age_s": round(now - doc["saved_at"], 1)}
    except Exception as e:                               # noqa: BLE001 - a damaged file: the start is as before
        _KEPT.clear()
        _refuse("damaged file " + type(e).__name__)
        return []
    if got:
        t = threading.Timer(wr.BOARD_S, _KEPT.clear)     # nothing of it can be sent after that
        t.daemon = True
        t.start()
    return got


def _refuse(why):
    STATS["refused"][why] = STATS["refused"].get(why, 0) + 1


def _ended(sport, e, now):
    import workspace_ready as wr
    grace = wr.GRACE_S if os.environ.get("SCOUT_BOARD_GRACE", "1").strip().lower() not in ("0", "false", "off", "no") else 0
    if not 0 <= now - e["snap_at"] < wr.BOARD_S:
        return "too old"
    if e["lock"] is not None and now >= e["lock"]:
        return "a game started"
    if e.get("proof_until") is not None and now >= e["proof_until"]:
        return "research expired"
    # The NHL cutoff includes exact comparison and service deadlines. No
    # grace for a byte-identical restart copy containing those prices.
    if e["until"] is not None and now >= e["until"] + (0 if sport == "nhl" else grace):
        return "a price ended"
    return None


def _why_not(sport, e, now):
    reason = _ended(sport, e, now)
    if reason:
        return reason
    if now - e.get("same_at", 0) >= 1:                    # 700 readers in a second: one look at the switches and holds
        if e["state"] != state_of(sport):
            return "switch or hold changed"
        e["same_at"] = now
        if sport == "nhl":
            return _ended(sport, e, max(now, time.time()))  # state_of() can span the final instant of a quote
    return None


def _checked(srv, sport, e, now):
    """nowait-1231: as soon as this process has read a board or an app list itself, the carried answer goes out without what left since.
    When that fails it is dropped for everybody: no answer goes out uncorrected because its correction failed."""
    import board_nowait
    import workspace_listings as wl
    import workspace_ready as wr
    import workspace_sports as ws
    if srv is None or sport not in wr.SPORTS or not board_nowait.on():
        return e
    if e.get("lost") or not board_nowait.on(sport):
        return _lose(sport, e)
    if not e.get("nowait"):
        if not (ws._SNAP.get(sport) or {}).get("body") and not wl.LIVE.get(sport) and not board_nowait._GONE.get(sport):
            return e

        def work():                                      # reads the whole answer once: up to a second, for everybody who came meanwhile
            if not e.get("nowait") and not e.get("lost"):
                try:
                    e["nowait"] = board_nowait.Carried(sport, e["at"], e["body"], e.get("odd"))
                except Exception:                        # noqa: BLE001 - before the others are told that the work is over
                    _lose(sport, e)
        board_nowait.alone(e.setdefault("flights", {}), "rows", work, time.monotonic() + board_nowait.time_left(board_nowait.WAIT_S))
        if not e.get("nowait"):
            return None
        now = time.time()

    def check(at):
        return _why_not(sport, e, at) if e["nowait"].look(at) else "changed during build"
    got = board_nowait.deliver(srv, e, check, now)
    return _lose(sport, e) if got is None and e["nowait"].dead else got


def _lose(sport, e):
    e["lost"] = True                                     # also for whoever holds it already
    if _KEPT.get(sport) is e and _KEPT.pop(sport, None):
        _refuse("cannot be corrected")
    return None


def first(sport, now=None, srv=None):
    """The carried answer {"body", "etag", "br"} of a sport this process has no board of yet, or None."""
    if not _READ.is_set():
        import board_nowait
        _READ.wait(board_nowait.time_left(READ_WAIT_S))
    e = _KEPT.get(sport)
    if e is None:
        return None
    now = time.time() if now is None else now
    why = _why_not(sport, e, now)
    if why is None and e["body"] is None:
        import board_nowait

        def unpack():                                    # one unpacking, however many readers came at once
            if e["body"] is None and not e.get("damaged"):
                try:
                    import brotli
                    body = brotli.decompress(e["br"])
                    if len(body) != e["size"] or '"' + hashlib.blake2b(body, digest_size=12).hexdigest() + '"' != e["etag"]:
                        raise ValueError("other bytes")
                    e["body"] = body
                except Exception:                        # noqa: BLE001
                    e["damaged"] = True
        board_nowait.alone(e.setdefault("flights", {}), "body", unpack, time.monotonic() + board_nowait.time_left(board_nowait.WAIT_S))
        if e["body"] is None and not e.get("damaged"):
            return None                                  # it took too long: this reader waits for the first own board
        why = "damaged" if e["body"] is None else None
    if sport == "nhl" and not why:
        # The cold reader can wait on startup, state checks or another
        # reader's unpack. A replacement or expiry also invalidates a 304.
        why = _why_not(sport, e, max(now, time.time()))
        if _KEPT.get(sport) is not e:
            return None
    if why:
        if _KEPT.pop(sport, None) is not None:
            _refuse(why)
        return None
    try:
        e = _checked(srv, sport, e, now)
    except Exception:                                    # noqa: BLE001 - not proved = not sent, and not read again for every reader
        _KEPT.pop(sport, None)
        _refuse("rows cannot be read")
        e = None
    if e is None:
        return None
    STATS["sent"] += 1
    return e


def drop(sport):
    """This process has its own board of the sport now."""
    _KEPT.pop(sport, None)


class NotYet(Exception):
    """A new or replacement board is still being made. The optional argument describes why it was needed."""


def note_retry(sport, pending):
    """Count actual board_starting responses, including those outside wait_first()."""
    import workspace_api as api
    if sport not in api.READ_SPORTS + api.NEW_SPORTS:
        return
    reason = "first load" if not pending.args else pending.args[0] if pending.args[0] in _REASONS else "other"
    import league_ready
    import workspace_ready
    event = workspace_ready._RUNNING.get(sport) or league_ready._RUNS.get(sport)
    phase = getattr(event, "stage", None)
    if phase not in _PHASES:
        phase = "starting" if event else "no active pass"
    with _LOCK:
        counts = _RETRIES.setdefault(sport, {})
        counts[reason] = counts.get(reason, 0) + 1
        stages = _WAITING_FOR.setdefault(sport, {})
        stages[phase] = stages.get(phase, 0) + 1


def wait_first(ev):
    import board_nowait
    if ev is not None and not ev.wait(board_nowait.time_left(FIRST_WAIT_S)):
        STATS["asked_again"] += 1
        raise NotYet()


def primary_key(sport):
    import smoke_ns
    if sport in ("nba", "nfl", "soccer", "tennis"):
        import units_all
        name = "ws_sports" if sport in ("nba", "nfl") else "ws_expansion"
        return smoke_ns.shared_key((name, sport, units_all.key()))
    return smoke_ns.shared_key(("ws_newsports", sport))


def mark_primary(srv, sport, ev):
    """Only a worker that actually started can cover the queue before shared()."""
    try:
        ev.primary = (id(srv), primary_key(sport), time.monotonic() + FIRST_WAIT_S + RETRY_S)
    except Exception:                         # a failed hint must not cancel the member's build
        pass


def queued_primary(srv, sport, key):
    """A short hint, never a snapshot. Ignore unstarted, ended and optional passes."""
    if not on():
        return False
    import league_ready as lr
    import workspace_ready as wr
    for ev in (_RUNS.get(sport), lr.on() and lr._RUNS.get(sport), wr.on() and wr._RUNNING.get(sport)):
        mark = getattr(ev, "primary", None)
        if mark and mark[:2] == (id(srv), key) and time.monotonic() < mark[2] and not ev.is_set():
            return True
    return False


def early(srv, sport, read, carried=True):
    """A board other than NBA / NFL, before this process has one: the carried answer (while `read` makes the own one behind it), else at
    most FIRST_WAIT_S for that build (NotYet). None = go on as always: there is a board, or the first try is over."""
    if not on() or sport in _DONE:
        return None
    import spent
    if spent._snap(sport) is not None:
        _DONE.add(sport)
        drop(sport)
        return None
    with _LOCK:
        ev, mine = _RUNS.get(sport), False
        if ev is None:
            ev, mine = _RUNS.setdefault(sport, threading.Event()), True

    def run():
        try:
            mark_primary(srv, sport, ev)
            read()
        except Exception:                                # noqa: BLE001 - the reader's own path says what is wrong
            pass
        finally:
            _DONE.add(sport)
            drop(sport)
            _RUNS.pop(sport, None)
            ev.set()
    if mine:
        try:
            threading.Thread(target=run, name="first-board", daemon=True).start()
        except BaseException:                            # no thread: the reader reads it itself
            _RUNS.pop(sport, None)
            ev.set()
            return None
    got = first(sport) if carried else None
    if got is not None:
        return got
    wait_first(ev)
    return None


def state():
    with _LOCK:
        retries = {sport: dict(counts) for sport, counts in _RETRIES.items()}
        stages = {sport: dict(counts) for sport, counts in _WAITING_FOR.items()}
    return {"on": on(), **STATS, "kept": sorted(_KEPT), "asked_first": list(FIRST), "board_retries": retries,
            "board_waiting_for": stages}
