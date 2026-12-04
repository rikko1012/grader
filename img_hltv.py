"""CS2 player photos and team logos from HLTV, by EXACT HLTV ids (owner authorisation 2026-12-03: "HLTV photos and logos").

img_cache.py stores and serves the files; img_index.py lists the ready ones for the CS2 board. This module only answers "which
HLTV picture URL belongs to this exact HLTV player / team id", from the match pages the HLTV scraper already stored
(raw_pages.html_gz). Display only: no grade, chance, stake or board value is read or changed.

Identity (the CS2 board record carries a BO3.gg player id and team NAMES, no HLTV id - so it is resolved here, more strictly than
the projection's hltv._player_ids, which may fall back to the namesake with the most maps):
  team    hltv.canonical_team_id(name): the exact name, a verified alias, an org-affix variant; two teams under one name = none.
  player  the ONE HLTV player whose exact nick (or verified alias, hltv.PLAYER_ALIASES) has maps FOR THAT TEAM ID, the newest
          within RECENT_DAYS. Two such players, none, or only old maps (a former namesake) = no picture (the monogram).
  photo   only from a lineup block of a stored match page that is headed by that same team id and holds that player id in a
          "player player-image" cell with a player-photo on img-cdn.hltv.org/playerbodyshot/. Art shared by two player ids is
          placeholder art: neither gets it.
  logo    the <img> directly inside an <a href="/team/<id>/..."> link. SVG logos are skipped (third-party SVG is never fetched
          or served); the inverted night variant is skipped.

Bounded (production memory sits at its limit):
  - a member request only reads / writes small dicts here (player(), team(), art()): never the database, never a page;
  - the image warmer thread calls run_due() between fetches: at most one run every RUN_GAP_S, IDS_PER_RUN identity lookups
    (three small indexed queries each) and PAGES_PER_RUN pages per run, ONE page at a time: the newest not yet tried of the
    id's last PAGE_TRIES matches that has a stored page (picked without reading any html; a page stored while the match was
    live has no lineup block, so the next older one is tried on a later turn - at most PAGE_TRIES pages per id, then "none"),
    refused over MAX_GZ_BYTES, inflated with a MAX_PAGE_BYTES cap, scanned as bytes (no decoded copy) and dropped before
    the next one; raw_pages is never scanned;
  - a database failure (unreachable, busy, the breaker, no DSN) caches NOTHING: the want stays queued (moved to the back, so
    one item that keeps failing never blocks the others) and the next run is FAIL_GAP_S later. Only a definite answer is
    remembered (found: ID_TTL / URL_TTL; definitely none: NONE_TTL). A stored page that is not valid gzip is a page without
    a picture (tried once, never read again for that id), not a failure.
"""
import html as _html
import os
import re
import threading
import time
import zlib
from collections import OrderedDict

import img_cache as ic

SPORT = "cs2"
PAGES_PER_RUN = 3
IDS_PER_RUN = 12
RUN_BUDGET_S = 20.0            # wall-clock cap of each half of a run (lookups, then pages): the warmer serves every sport
RUN_GAP_S = 10
FAIL_GAP_S = 60
ID_TTL = 86400                 # nick + team -> HLTV id: asked again daily (roster moves); the old answer serves meanwhile
URL_TTL = 3 * 86400            # id -> signed picture URL; below img_cache.REFRESH_S (HLTV re-signs when the art changes)
NONE_TTL = 6 * 3600            # a definite "no picture / not identified" (as img_cache.MISS_S)
RECENT_DAYS = 180
PAGE_TRIES = 5
MAX_GZ_BYTES = 600_000         # a stored page is ~45-90 KB gzip (sampled 2026-12-03)
MAX_PAGE_BYTES = 3_000_000     # ... and 370-940 KB inflated
LINEUP_SPAN = 16_000           # a lineup block is ~5 KB
MAX_WANT = 1500
MAX_KEEP = 6000
HOST = "img-cdn.hltv.org"

_LOCK = threading.Lock()
_WANT = OrderedDict()          # ident -> (kind, nick, team text): waiting for an identity lookup
_IDENT = {}                    # ident -> (hltv id or None, team id or None, expires)
_MATCHES = {}                  # (kind, id) -> newest match ids (players: for the resolved team)
_PTEAM = {}                    # player id -> the team id he was resolved for (his photo must sit in that team's lineup)
_NEED = OrderedDict()          # (kind, id) -> set of match ids already read for it: waiting for a page
_ART = {}                      # (kind, id) -> (urls tuple, expires); () = definitely none
_OWNER = {}                    # photo path -> player id (shared art = placeholder)
_NEXT = [0.0]
STATS = {"runs": 0, "ids": 0, "ids_none": 0, "pages": 0, "pages_none": 0, "photos": 0, "logos": 0, "svg_skipped": 0,
         "shared_dropped": 0, "failed": 0}


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def _trim(d):
    """Over the cap: the oldest quarter goes (insertion order), never everything (a full wipe blanked every stored picture until
    each id was looked up again, and read as a definite 'none' for the ids in hand)."""
    if len(d) > MAX_KEEP:
        for k in list(d)[:len(d) - MAX_KEEP * 3 // 4]:
            d.pop(k, None)


# ---------------------------------------------------------------------------------------------------------------- request side
def _ident(ident, raw):
    """Memory only: the cached identity (id, team id) or (None, None); queues a lookup when unknown or old."""
    now = time.time()
    with _LOCK:
        e = _IDENT.get(ident)
        if (e is None or e[2] <= now) and ident not in _WANT and len(_WANT) < MAX_WANT:
            _WANT[ident] = raw
    return (e[0], e[1]) if e else (None, None)


def player(nick, team):
    """-> the exact HLTV player id of this board player (nick + his team), or None while unknown / not identified."""
    n, t = _norm(nick), _norm(team)
    if not n or not t:
        return None
    return _ident(("p", n, t), ("p", str(nick), str(team)))[0]


def team(name):
    """-> the exact HLTV team id of this team name, or None."""
    t = _norm(name)
    if not t:
        return None
    return _ident(("t", t), ("t", "", str(name)))[0]


def art(kind, hid):
    """-> the picture URLs known for this id (may be empty). Queues a page read when there is no fresh answer and the stored
    file is missing or due a refresh. Memory only (ic.ready may stat the disk once, as for every sport)."""
    key, k, now = (kind, SPORT, str(hid)), (kind, hid), time.time()
    with _LOCK:
        e = _ART.get(k)
    if e and e[1] > now:
        return e[0]
    if ic.ready(key) is None or ic._stale(key):
        with _LOCK:
            if k not in _NEED and len(_NEED) < MAX_WANT:
                _NEED[k] = set()
    return ()


# ---------------------------------------------------------------------------------------------------------------- extraction
_LINEUP = re.compile(rb'class="lineup standard-box"')
_TEAM_LINK = re.compile(rb'<a href="/team/(\d{1,9})/[^"]*"')
_CELL = re.compile(rb'<td class="player player-image">\s*<a href="/player/(\d{1,9})/[^"]*"[^>]*>(.{0,2500}?)</a>', re.S)
_IMG = re.compile(rb"<img\b[^>]{0,2500}>")
_SRC = re.compile(rb'\bsrc="([^"]{1,600})"')
_SRCSET = re.compile(rb'\bsrcset="([^"]{1,600}) 2x"')
_CLASS = re.compile(rb'\bclass="([^"]{0,200})"')
_TEAM_IMG = re.compile(rb'<a href="/team/(\d{1,9})/[^"]*"[^>]{0,300}>\s*(<img\b[^>]{0,2500}>)')
_PHOTO_PATH = re.compile(r"^/playerbodyshot/[A-Za-z0-9_-]{6,60}\.(?:png|jpg|jpeg|webp)$")
_LOGO_PATH = re.compile(r"^/teamlogo/[A-Za-z0-9_-]{6,60}\.(png|jpg|jpeg|webp|svg)$")


def _url(raw):
    """A page attribute -> (the https URL exactly as signed, its path), or (None, None): our host only, never a placeholder."""
    try:
        u = _html.unescape(raw.decode("ascii"))
    except UnicodeDecodeError:
        return None, None
    from urllib.parse import urlsplit
    try:
        s = urlsplit(u)
    except ValueError:
        return None, None
    if s.scheme != "https" or s.netloc != HOST:
        return None, None
    return u, s.path


def extract(page):
    """One stored HLTV match page (bytes) -> {"p": {player id: (lineup team id, photo URL)}, "t": {team id: (URLs,)},
    "svg": {team ids whose logo is SVG}}. Exact structure only; anything unexpected is left out."""
    players, shared = {}, {}
    starts = [m.start() for m in _LINEUP.finditer(page)][:4]
    for i, a in enumerate(starts):
        block = page[a:min(a + LINEUP_SPAN, starts[i + 1] if i + 1 < len(starts) else a + LINEUP_SPAN)]
        tm = _TEAM_LINK.search(block)
        if not tm:
            continue
        tid = int(tm.group(1))
        for pid, inner in _CELL.findall(block):
            found = []
            for tag in _IMG.findall(inner):
                c, s = _CLASS.search(tag), _SRC.search(tag)
                if not c or not s or b"player-photo" not in c.group(1).split():
                    continue
                u, path = _url(s.group(1))
                if u and _PHOTO_PATH.match(path) and ic.safe_url(u):
                    found.append((u, path))
            if len(found) != 1:                         # no photo (a silhouette lives on another host), or an odd cell
                continue
            pid = int(pid)
            if pid in players and players[pid] != (tid, found[0][0]):
                players[pid] = None                     # one id, two answers on one page: no picture
                continue
            players[pid] = (tid, found[0][0])
            shared.setdefault(found[0][1], set()).add(pid)
    for path, ids in shared.items():                    # one photo under two player ids = placeholder art (img_cache.shared_urls)
        if len(ids) > 1:
            for pid in ids:
                players[pid] = None
    teams, paths, svg = {}, {}, set()
    for tid, tag in _TEAM_IMG.findall(page):
        s = _SRC.search(tag)
        if not s:
            continue
        u, path = _url(s.group(1))
        m = path and _LOGO_PATH.match(path)
        if not m or "invert=" in u:                     # the night variant is a recoloured copy: the plain mark only
            continue
        tid = int(tid)
        if paths.setdefault(tid, path) != path:
            teams[tid] = None                           # two different marks for one id on one page: none
            continue
        if m.group(1) == "svg":
            svg.add(tid)
            continue
        if tid in teams:
            continue
        urls = []
        ss = _SRCSET.search(tag)
        if ss:
            u2, p2 = _url(ss.group(1))
            if u2 and p2 == path and "invert=" not in u2 and ic.safe_url(u2):
                urls.append(u2)                         # the 2x file first (200 px), then the 1x
        if ic.safe_url(u):
            urls.append(u)
        if urls:
            teams[tid] = tuple(urls)
    return {"p": {k: v for k, v in players.items() if v}, "t": {k: v for k, v in teams.items() if v},
            "svg": {t for t in svg if paths.get(t) and not teams.get(t)}}


def inflate(gz):
    """gzip bytes -> page bytes, or None when it would pass MAX_PAGE_BYTES (never a bigger allocation) or is not gzip."""
    try:
        d = zlib.decompressobj(31)
        out = d.decompress(gz, MAX_PAGE_BYTES)
    except zlib.error:                                 # a damaged row: a page with no picture, never a retry loop
        return None
    return None if d.unconsumed_tail else out


# ---------------------------------------------------------------------------------------------------------------- database
def _connect():
    import hltv
    if not hltv.dsn():
        raise hltv.Unavailable("HLTV database not configured")
    return hltv._connect()


_PLAYER_SQL = """SELECT ps.playerid, max(mo.date) >= current_date - %(days)s
                 FROM players p JOIN player_stats ps USING (playerid) LEFT JOIN match_overview mo ON mo.matchid = ps.matchid
                 WHERE lower(regexp_replace(p.name, '[^a-zA-Z0-9]', '', 'g')) = ANY(%(nicks)s) AND ps.teamid = %(tid)s
                 GROUP BY ps.playerid LIMIT 3"""


def _resolve(cur, kind, nick, team_name):
    """-> (id or None, team id or None, newest match ids). Raises on a database failure (nothing is cached then)."""
    import hltv
    tid = hltv.canonical_team_id(cur, team_name)
    if tid is None:
        return None, None, ()
    if kind == "t":
        cur.execute("SELECT DISTINCT matchid FROM matches WHERE teamid = %s ORDER BY matchid DESC LIMIT %s", (tid, PAGE_TRIES))
        return tid, tid, tuple(r[0] for r in cur.fetchall())
    cur.execute(_PLAYER_SQL, {"nicks": hltv.player_nicks(nick), "tid": tid, "days": RECENT_DAYS})
    rows = cur.fetchall()
    if len(rows) != 1 or not rows[0][1]:               # nobody, two players of that nick on that team, or only old maps
        return None, tid, ()
    pid = rows[0][0]
    cur.execute("SELECT DISTINCT matchid FROM player_stats WHERE playerid = %s AND teamid = %s ORDER BY matchid DESC LIMIT %s",
                (pid, tid, PAGE_TRIES))
    return pid, tid, tuple(r[0] for r in cur.fetchall())


def _resolve_some(todo):
    """[(ident, (kind, nick, team))] -> [(ident, answer)] on ONE pooled connection, released at once."""
    out = []
    con = _connect()
    try:
        with con.cursor() as cur:
            import hltv
            t0 = time.monotonic()
            for ident, (kind, nick, team_name) in todo:
                if time.monotonic() - t0 > RUN_BUDGET_S:
                    break                              # out of time: the rest stay queued for the next run
                try:
                    out.append((ident, _resolve(cur, kind, nick, team_name)))
                except Exception as e:                 # noqa: BLE001
                    if hltv.is_transient(e):
                        if not out:
                            raise                      # the database itself: nothing cached, the batch waits
                        out.append((ident, None))      # one slow name: the answers before it are kept, it alone goes to the back
                        break
                    out.append((ident, (None, None, ())))   # this one name cannot be looked up: a definite no (NONE_TTL)
    finally:
        con.close()
    return out


def _page(match_ids):
    """The newest of these matches that has a stored page -> (match id, its bytes or None when over the caps); (None, None)
    when none of them has a page. The picking query reads no html; exactly one page row is read."""
    if not match_ids:
        return None, None
    con = _connect()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT matchid, octet_length(html_gz) FROM raw_pages WHERE matchid = ANY(%s) ORDER BY matchid DESC LIMIT 1",
                        (list(match_ids),))
            row = cur.fetchone()
            if not row:
                return None, None
            if not row[1] or row[1] > MAX_GZ_BYTES:
                return row[0], None
            cur.execute("SELECT html_gz FROM raw_pages WHERE matchid = %s", (row[0],))
            got = cur.fetchone()
            gz = bytes(got[0]) if got and got[0] is not None else None
    finally:
        con.close()
    return row[0], (inflate(gz) if gz else None)


# ---------------------------------------------------------------------------------------------------------------- the run
def _set_art(k, urls, ttl):
    _trim(_ART)
    _ART[k] = (tuple(urls), time.time() + ttl)
    _NEED.pop(k, None)


def _apply(found):
    """Store what one page gave for the ids we know (exact id, and for a player the lineup's team id = his resolved team)."""
    reg = []
    with _LOCK:
        for pid, (tid, url) in found["p"].items():
            if _PTEAM.get(pid) != tid:
                continue                                # not a player we resolved for that team: nothing is kept
            path = url.split("?", 1)[0]
            other = _OWNER.get(path)
            if other is not None and other != pid:      # the same art under two ids (across pages): placeholder, both none
                STATS["shared_dropped"] += 1
                _set_art(("p", other), (), NONE_TTL)
                _set_art(("p", pid), (), NONE_TTL)
                continue
            _trim(_OWNER)
            _OWNER[path] = pid
            _set_art(("p", pid), (url,), URL_TTL)
            STATS["photos"] += 1
            reg.append((("p", SPORT, str(pid)), (url,)))
        known = {e[0] for i, e in _IDENT.items() if i[0] == "t" and e[0] is not None} | set(_PTEAM.values())
        for tid, urls in found["t"].items():
            if tid in known:
                _set_art(("t", tid), urls, URL_TTL)
                STATS["logos"] += 1
                reg.append((("t", SPORT, str(tid)), urls))
        for tid in found["svg"]:
            if tid in known and (("t", tid) in _NEED or ("t", tid) not in _ART):
                STATS["svg_skipped"] += 1
                _set_art(("t", tid), (), NONE_TTL)
    for key, urls in reg:
        ic.register(key, urls)                          # queues the fetch (the warmer's own caps and pacing)
    return len(reg)


def run():
    """One bounded pass: up to IDS_PER_RUN identity lookups, then up to PAGES_PER_RUN pages, one at a time. Raises on a
    database failure with nothing cached for the item in hand (it stays queued)."""
    STATS["runs"] += 1
    changed = 0
    with _LOCK:
        todo = list(_WANT.items())[:IDS_PER_RUN]
    if todo:
        try:
            answers = _resolve_some(todo)
        except Exception:
            with _LOCK:                                 # these wait at the back: the next run starts with other names
                for ident, _raw in todo:
                    if ident in _WANT:
                        _WANT.move_to_end(ident)
            raise
        for ident, ans in answers:
            if ans is None:                             # failed on its own: nothing cached, asked again after the others
                STATS["failed"] += 1
                with _LOCK:
                    if ident in _WANT:
                        _WANT.move_to_end(ident)
                continue
            hid, tid, mids = ans
            with _LOCK:
                _WANT.pop(ident, None)
                _trim(_IDENT); _trim(_MATCHES); _trim(_PTEAM)
                _IDENT[ident] = (hid, tid, time.time() + (ID_TTL if hid is not None else NONE_TTL))
                STATS["ids" if hid is not None else "ids_none"] += 1
                if hid is not None:
                    changed += 1
                    _MATCHES[(ident[0], hid)] = mids
                    if ident[0] == "p":
                        _PTEAM[hid] = tid
    if changed:
        ic.bump()                                       # an id is known now: its stored file (kept over a restart) can be listed
    t0 = time.monotonic()
    for _ in range(PAGES_PER_RUN):
        if time.monotonic() - t0 > RUN_BUDGET_S:
            break                                       # one run never holds the warmer thread longer than this
        with _LOCK:
            k = next(iter(_NEED), None)
            left = [m for m in (_MATCHES.get(k) or ()) if m not in _NEED[k]] if k else []
        if k is None:
            break
        try:
            mid, page = _page(left)                     # a failure raises here: the need stays, nothing cached
        except Exception:
            with _LOCK:
                if k in _NEED:
                    _NEED.move_to_end(k)                # ... at the back: the next run starts with another id
            raise
        if mid is not None:
            STATS["pages"] += 1
        if page is not None:
            found = extract(page)
            del page
            _apply(found)
        with _LOCK:
            if mid is not None:                         # the same page is never read twice for the ids still waiting
                for k2, tried in _NEED.items():
                    if mid in (_MATCHES.get(k2) or ()):
                        tried.add(mid)
            if k in _NEED:
                if mid is None:                         # none of his last PAGE_TRIES matches (left) has a picture for him
                    STATS["pages_none"] += 1
                    _set_art(k, (), NONE_TTL)
                else:                                   # this page had none (stored live: no lineup block): an older one next
                    _NEED[k].add(mid)
                    _NEED.move_to_end(k)


def on():
    """Rollback switch: SCOUT_IMG_HLTV=0 stops every HLTV lookup and lists no CS2 picture (the monogram again). Default on."""
    return os.environ.get("SCOUT_IMG_HLTV", "1") != "0"


def run_due():
    """The warmer's hook (img_cache.STEPS): at most one run every RUN_GAP_S; a failure waits FAIL_GAP_S and caches nothing."""
    if not on():
        return
    now = time.time()
    if now < _NEXT[0]:
        return
    with _LOCK:
        idle = not _WANT and not _NEED
    _NEXT[0] = now + RUN_GAP_S
    if idle:
        return
    try:
        run()
    except Exception:                                  # noqa: BLE001 - unreachable / busy / no DSN: transient, retried later
        STATS["failed"] += 1
        _NEXT[0] = time.time() + FAIL_GAP_S


def status():
    with _LOCK:
        return {"want": len(_WANT), "need": len(_NEED), "idents": len(_IDENT), "art": len(_ART), **STATS}


def reset():
    with _LOCK:
        for d in (_WANT, _IDENT, _MATCHES, _PTEAM, _NEED, _ART, _OWNER):
            d.clear()
        _NEXT[0] = 0.0
        for k in STATS:
            STATS[k] = 0


if run_due not in ic.STEPS:
    ic.STEPS.append(run_due)
