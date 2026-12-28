"""Restore previously verified CS2 portraits while the usual identity queue runs.

Only the existing image warmer touches this small local file. No signed URLs,
page data or guesses from a board ID. A saved identity never enters the live
resolver and cannot extend its original expiration.
"""
import hashlib
import json
import math
import os
import re
import threading
import time

import cs2_source
import img_cache as ic

MAX_ROWS = 512
MAX_BYTES = 256 * 1024
FILES_PER_STEP = 64
STEP_SECONDS = 0.12
SAVE_GAP = 30
_LOCK = threading.Lock()
_current = ()               # exact (native HLTV id, displayed nick, displayed team)
_ready = {}                 # identity -> (verified row, same-origin URL)
_generation = 0
_removals = 0                # bugfix-1216: portraits taken back or swapped. A list built before one is wrong; before an addition, only older
_expires = math.inf
_work = ()
# The following state belongs only to the single image warmer.
_disk = None
_next = _save_at = 0.0
_cursor = 0


def enabled():
    return (os.environ.get("SCOUT_IMG_WARM", "1") != "0" and os.environ.get("SCOUT_IMG_HLTV", "1") != "0"
            and cs2_source.is_hltv())


def native(record):
    """A rollback or legacy record can use a separate board ID namespace."""
    event = record.get("event") or {}
    return cs2_source.is_hltv() and bool(re.fullmatch(r"hltv:[1-9][0-9]{0,8}", str(event.get("id") or "")))


def _label(text):
    return isinstance(text, str) and 0 < len(text) <= 96 and text == text.strip() and text.isprintable()


def _id(v):
    return type(v) is int and 0 < v < 1_000_000_000


def _roster(records, boot):
    import img_hltv as ih
    ids, owners, conflicts = {}, {}, set()
    for r in records:
        if r.get("sport") != "cs2" or (not boot and not native(r)):
            continue
        p = r.get("player") or {}
        raw, nick, team = p.get("id"), p.get("name"), p.get("team")
        if not re.fullmatch(r"[1-9][0-9]{0,8}", str(raw)):
            continue
        pid = int(raw)
        if not _label(nick) or not _label(team):
            conflicts.add(pid)
            if len(conflicts) > MAX_ROWS:
                return ()
            continue
        ident = pid, nick, team
        normalized = ih._norm(nick), ih._norm(team)
        if not all(normalized) or ids.setdefault(pid, ident) != ident:
            conflicts.add(pid)
        other = owners.setdefault(normalized, pid)
        if pid != other:
            conflicts.update((pid, other))
        if len(ids) > MAX_ROWS or len(owners) > MAX_ROWS:
            return ()
    return tuple(sorted(v for pid, v in ids.items() if pid not in conflicts))


def observe(records, *, boot=False):
    """On board builds, pass only unambiguous current identities to the warmer."""
    global _current
    if not enabled():
        return ()
    roster = _roster(records, boot)
    with _LOCK:
        if _current != roster:
            _current = roster
    return roster


def _live(ident, now, expected=None, *, rediscover=False):
    """None means pending. False means a live check prevents any fallback."""
    import img_hltv as ih
    pid, nick, team = ident
    t = ih._norm(team)
    with ih._LOCK:
        player = ih._IDENT.get(("p", ih._norm(nick), t))
        club = ih._IDENT.get(("t", t))
        active_team = ih._PTEAM.get(pid)
        rejected = (ih._ART.get(("p", pid)) or (None,))[0] == ()
    if (player and (player[0] != pid or not _id(player[1]) or player[2] <= now)
            or club and (not _id(club[0]) or club[0] != club[1] or club[2] <= now)
            or player and club and player[1] != club[0]):
        return False
    if active_team and (player and player[1] != active_team or expected and expected != active_team):
        return False
    if expected and ((player and player[1] != expected) or (club and club[0] != expected)):
        return False
    if rejected:
        if rediscover:
            ih.art("p", pid)  # Honor normal retry TTL and queue caps. Never serve rejected local bytes.
        return False
    if not player or not club:
        return None
    return player[1], min(player[2], club[2])


def belongs(hid, board_id, nick, team):
    return str(hid) == board_id and _live((hid, nick, team), time.time(), rediscover=True) is not False


def portraits(roster):
    """Memory only. An old binding can fill a wait, never overrule a negative answer."""
    if not roster or not enabled():
        return {}
    now = time.time()
    with _LOCK:
        cached = _ready
    return {str(k[0]): cached[k][1] for k in roster if k in cached and cached[k][0][4] > now
            and _live(k, now, cached[k][0][3]) is not False}


def removals():
    """Counts portraits taken back or swapped (read after version(), which applies expiry). Unchanged = an older list is still right."""
    if not enabled():
        return -1
    with _LOCK:
        return _removals


def version():
    global _ready, _generation, _expires, _removals
    if not enabled():
        return -1
    now = time.time()
    with _LOCK:
        if now >= _expires:
            _ready = {k: v for k, v in _ready.items() if v[0][4] > now}
            _expires = min((v[0][4] for v in _ready.values()), default=math.inf)
            _generation += 1
            _removals += 1
        return _generation


def _path():
    return ic._root() / "cs2-portraits-v1.json"


def _digest(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _load(now):
    import img_hltv as ih
    try:
        path = _path()
        if path.is_symlink():
            return {}
        with path.open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}
        doc = json.loads(raw)
        rows = doc["rows"]
        if (doc["source"] != "hltv" or type(doc["v"]) is not int or doc["v"] != 1
                or not isinstance(rows, list) or len(rows) > MAX_ROWS or doc["checksum"] != _digest(rows)):
            return {}
        out, ids, names, images = {}, set(), set(), set()
        for row in rows:
            pid, nick, team, tid, until, size, modified, sha = row
            if (not _id(pid) or not _id(tid) or not _label(nick) or not _label(team)
                    or type(until) not in (int, float) or not math.isfinite(until) or until > now + ih.ID_TTL
                    or type(size) is not int or not 0 < size <= ic.MAX_OUT_BYTES
                    or type(modified) is not int or modified <= 0 or not re.fullmatch("[0-9a-f]{64}", sha)):
                return {}
            ident = ih._norm(nick), ih._norm(team)
            if pid in ids or ident in names or sha in images:
                return {}
            ids.add(pid)
            names.add(ident)
            images.add(sha)
            if until > now:
                out[(pid, nick, team)] = tuple(row)
        return out
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return {}


def _save(rows):
    values = [rows[k] for k in sorted(rows)]
    data = json.dumps(dict(v=1, source="hltv", rows=values, checksum=_digest(values)), separators=(",", ":")).encode()
    if len(data) > MAX_BYTES:
        return False
    path = _path()
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        try:                                            # bugfix-1216: a write that failed half way (full disk) left the temp file,
            with tmp.open("wb") as fh:                  # and "xb" then refused every later save by this process id
                fh.write(data)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _file(ident, live, saved, now):
    """Bounded reads of an existing WebP only. Never register a URL or enqueue an upstream fetch."""
    key = "p", "cs2", str(ident[0])
    path = ic.path_of(key)
    try:
        if path.is_symlink():
            return
        with path.open("rb") as fh:
            st = os.fstat(fh.fileno())
            if not 0 < st.st_size <= ic.MAX_OUT_BYTES or not 0 <= now - st.st_mtime < ic.REFRESH_S:
                return
            data = fh.read(ic.MAX_OUT_BYTES + 1)
        if len(data) != st.st_size or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
            return
        if int.from_bytes(data[4:8], "little") != len(data) - 8:
            return
        fingerprint = st.st_size, st.st_mtime_ns, hashlib.sha256(data).hexdigest()
        if not live and saved[5:] != fingerprint:
            return
        import image_codec as codec
        try:
            im = codec.header(data, "WEBP")
            if (im.width, im.height) != (ic.SIZE["p"], ic.SIZE["p"]) or im.get_n_pages() != 1:
                return
            im.copy_memory()  # read every pixel, even when the header and checksum are valid
        except codec.vips.Error:
            return
        meta = ic.ready(key)
        if not meta or hashlib.sha1(data).hexdigest()[:20] != meta[0]:
            return
        row = ident + (live or saved[3:5]) + fingerprint
        return row, ic.url_path(key, meta[0])
    except (OSError, ValueError, SyntaxError):
        return


def _unchanged(row, now):
    path = ic.path_of(("p", "cs2", str(row[0])))
    try:
        st = path.stat()
        return (not path.is_symlink() and st.st_mtime_ns == row[6] and st.st_size == row[5]
                and 0 <= now - st.st_mtime < ic.REFRESH_S)
    except OSError:
        return False


def step():
    """One paced step on img_cache's single warmer. No database or network calls."""
    global _cursor, _next, _disk, _save_at, _ready, _generation, _work, _expires, _removals
    now = time.time()
    if not enabled():
        return
    with _LOCK:
        roster, before = _current, _ready
    if not roster or now < _next and roster == _work:
        return
    if _work != roster:
        _work, _cursor = roster, 0
    if _disk is None:
        _disk = _load(now)
    active = set(roster)
    after = {k: v for k, v in before.items() if k in active and v[0][4] > now}
    deadline = time.monotonic() + STEP_SECONDS
    files = 0
    for k in roster[_cursor:]:
        live = _live(k, now)
        saved = _disk.get(k)
        if live is False or (not live and (not saved or saved[4] <= now or _live(k, now, saved[3]) is False)):
            after.pop(k, None)
        elif k not in after or (live and after[k][0][3:5] != live) or not _unchanged(after[k][0], now):
            hit = _file(k, live, saved, now)
            files += 1
            if hit:
                after[k] = hit
            else:
                after.pop(k, None)
        _cursor += 1
        if files >= FILES_PER_STEP or time.monotonic() >= deadline:
            break
    complete = _cursor >= len(roster)
    if complete:
        _cursor = 0
    _next = now + (10 if complete else 1)
    with _LOCK:
        if roster != _current:
            _cursor = 0
            return
        if after != before:
            if any(k not in after or after[k][1] != v[1] for k, v in before.items()):
                _removals += 1
            _ready = after
            _expires = min((v[0][4] for v in _ready.values()), default=math.inf)
            _generation += 1
    if complete and now >= _save_at:
        from collections import Counter
        owners = Counter(v[0][7] for v in after.values())
        rows = {k: v[0] for k, v in after.items() if owners[v[0][7]] == 1}
        if rows != _disk:
            _save_at = now + SAVE_GAP
            if _save(rows):
                _disk = rows


def reset():
    global _current, _ready, _generation, _cursor, _disk, _save_at, _next, _expires, _work, _removals
    with _LOCK:
        _removals += 1
        _current, _ready, _work = (), {}, ()
        _expires = math.inf
        _generation += 1
        _cursor, _disk, _save_at, _next = 0, None, 0, 0


if step not in ic.STEPS:
    ic.STEPS.append(step)
