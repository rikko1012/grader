"""Optional DLTV portraits for proven platform aliases. The image warmer alone
reads a bounded series page already archived by the collector. No remote page
fetches. Neither compressed nor decoded pages are retained in the image cache.
"""
from collections import OrderedDict, defaultdict
from contextlib import closing
import gzip
import io
import json
import os
import re
import threading
import time

import img_cache as ic

MAX_GZ = 192 * 1024
MAX_HTML = 1_250_000
_SCRIPT = re.compile(rb'<script\s+type="application/json"\s+data-js-module="match-page"(?:\s+data-js-module-done="")?\s*>')
_LOCK = threading.Lock()
_WANT = OrderedDict()
_SEEN = OrderedDict()
_RENEW = OrderedDict()
RENEW_LEAD_S = 120
_SHARED = set()
_NEXT = 0


def _id(v):
    return type(v) is int and 0 < v < 2**63


def extract(series_id, blob):
    """Return all player image owners, including duplicates for shared-art rejection."""
    if not _id(series_id) or not blob or len(blob) > MAX_GZ:
        return {}
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(blob)) as f:
            raw = f.read(MAX_HTML + 1)
        if len(raw) > MAX_HTML:
            return {}
        m = _SCRIPT.search(raw)
        if not m or _SCRIPT.search(raw, m.end()):
            return {}
        end = raw.find(b"</script>", m.end())
        if not 0 < end - m.end() <= 400_000:
            return {}
        series = json.loads(raw[m.end():end])["series_item"]
        rows = series["series_players"]
        if not _id(series["id"]) or series["id"] != series_id or not isinstance(rows, list) or len(rows) > 20:
            return {}
        owners, seen = {}, set()
        for row in rows:
            player, pid = row["player"], row["player_id"]
            if (not _id(pid) or pid in seen or not _id(player["id"]) or player["id"] != pid
                    or not _id(row["series_id"]) or row["series_id"] != series_id):
                return {}
            seen.add(pid)
            url = player.get("image")
            if isinstance(url, str) and ic.DLTV_PLAYER.fullmatch(url):
                owners[str(pid)] = url
        return owners
    except Exception:
        return {}


def _read_archive(sid):
    import dota_history as dh
    import hltv
    dsn = os.environ.get("DOTA_READ_DSN") or hltv.dsn()
    if not dsn:
        return None
    with closing(dh._connect_ro(dsn)) as con, con.cursor() as c:
        rows = dh._select(c, """SELECT html_gz FROM dota.raw_pages
            WHERE series_id = %s AND fetched_at >= now() - interval '30 days'
              AND octet_length(html_gz) <= %s ORDER BY fetched_at DESC LIMIT 1""", (sid, MAX_GZ))
    return rows[0][0] if rows else None


def _known(pid, series, now, *, renew=False):
    for sid in series:
        expiry, owners = _SEEN.get(sid, (0, {}))
        url = owners.get(pid)
        if expiry > now and url and url.removesuffix(".webp") not in _SHARED:
            # Only a fresh lookup from a currently verified card can request
            # renewal. Never schedule every archived fallback or extend its TTL.
            if renew and expiry - now <= RENEW_LEAD_S and (sid in _RENEW or len(_RENEW) < 128):
                _RENEW[sid] = (expiry, pid)
            return ic.dltv_key(pid, url), [url]


def lookup(pid, entries):
    """Memory only. Require this exact verified player's private history entry."""
    if os.environ.get("SCOUT_DOTA_PORTRAITS") == "0" or not isinstance(entries, dict) or len(entries) != 1:
        return None
    entry = next(iter(entries.values()))
    if not isinstance(entry, dict) or not _id(entry.get("id")) or str(entry["id"]) != pid:
        return None
    rows = entry.get("rows")
    if not isinstance(rows, (tuple, list)):
        return None
    # The production history tuples carry both the player's ID and the
    # team on each map. A transfer or conflicting map cannot supply art.
    from dota_player_data import PLAYER_ID, TEAM
    seen, blocked = {}, set()
    for r in rows[:12]:
        if not isinstance(r, (tuple, list)) or not r or not _id(r[0]):
            continue
        if (("team_id" in entry and (not _id(entry["team_id"]) or len(r) <= TEAM or not _id(r[TEAM])
                                     or r[TEAM] != entry["team_id"]))
                or (len(r) > PLAYER_ID and (not _id(r[PLAYER_ID]) or r[PLAYER_ID] != entry["id"]))):
            blocked.add(r[0])
        else:
            seen[r[0]] = None
    series = tuple(sid for sid in seen if sid not in blocked)[:3]
    now = time.monotonic()
    with _LOCK:
        hit = _known(pid, series, now, renew=True)
        if hit:
            return hit
        for sid in series:
            if _SEEN.get(sid, (0,))[0] <= now and (sid in _WANT or len(_WANT) < 128):
                pending = _WANT.setdefault(sid, {})
                if len(pending) < 20:
                    pending[pid] = series


def run_due():
    """One read at most per tick, shared by all players in a series."""
    global _NEXT
    now = time.monotonic()
    if os.environ.get("SCOUT_DOTA_PORTRAITS") == "0":
        return
    with _LOCK:
        if now < _NEXT:
            return
        while _WANT:
            sid, pending = _WANT.popitem(last=False)
            if any(not _known(pid, series, now) for pid, series in pending.items()):
                break
        else:
            # A cold lookup takes precedence. Recheck only the supplying page
            # in an idle turn and never request image bytes just to renew proof.
            pending = {}
            while _RENEW:
                sid, (expiry, pid) = _RENEW.popitem(last=False)
                if _SEEN.get(sid, (0,))[0] == expiry and _known(pid, (sid,), now):
                    break
            else:
                return
        _NEXT = now + 4
    try:
        owners = extract(sid, _read_archive(sid))
    except Exception:
        with _LOCK:
            _NEXT = now + 90
            if pending and len(_WANT) < 128:
                _WANT.setdefault(sid, pending)
        return  # no database errors or connection information in public responses or logs
    with _LOCK:
        pending.update(_WANT.pop(sid, {}))
        _RENEW.pop(sid, None)
        previous = _SEEN.get(sid, (0, {}))[1]
        _SEEN[sid] = (now + 3600, owners)
        _SEEN.move_to_end(sid)
        while len(_SEEN) > 128:
            _SEEN.popitem(last=False)
        by_url = defaultdict(set)
        for _, page in _SEEN.values():
            for pid, url in page.items():
                by_url[url.removesuffix(".webp")].add(pid)
        _SHARED.clear()
        _SHARED.update(url for url, ids in by_url.items() if len(ids) > 1)
        hits = [_known(pid, series, now) for pid, series in pending.items()]
    for hit in hits:
        if hit:
            ic.register(*hit)
    if owners or previous:
        ic.bump()  # include warm disk hits and withdrawals of shared artwork


def reset():
    global _NEXT
    with _LOCK:
        _WANT.clear()
        _SEEN.clear()
        _RENEW.clear()
        _SHARED.clear()
        _NEXT = 0


if run_due not in ic.STEPS:
    ic.STEPS.append(run_due)
