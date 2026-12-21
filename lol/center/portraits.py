"""Optional LoL worker portrait evidence. No name joins or changes to market events."""
from collections import defaultdict
import re
import sqlite3
import time

from . import store

_PP = []
_ROSTERS = {}
_DIGITS = re.compile(r"[1-9][0-9]{0,23}")
_ACTIVE = """SELECT DISTINCT team.skey, player.skey, l.pid, t.label
             FROM market_state s JOIN market_links l USING(platform, market_key)
             JOIN entity_sources team ON team.eid=l.tid AND team.source='lolesports:team'
                  AND team.kind='team' AND team.active=1
             JOIN entity_sources player ON player.eid=l.pid AND player.source='lolesports:player'
                  AND player.kind='player' AND player.active=1
             LEFT JOIN entities t ON t.eid=l.tid
             WHERE s.open=1 AND l.status='matched' LIMIT 1001"""


def remember_pp(body):
    global _PP
    rows = []
    for r in body.get("included") or ():
        if r.get("type") != "new_player":
            continue
        a = r.get("attributes") or {}
        url = a.get("image_url")
        rows.append((str(r.get("id")), url if isinstance(url, str) and len(url) <= 500 else None,
                     not a.get("combo") and str(a.get("league_id", 121)) == "121"))
    _PP = rows if len(rows) <= 2000 else []


def active(con):
    rows = con.execute(_ACTIVE).fetchall()
    return rows if len(rows) <= 1000 else []


def refresh(rows, team, now):
    """Use the existing paced getTeams client. A search slug cannot establish identity."""
    global _ROSTERS
    needed = {tid: label for tid, _, _, label in rows if _DIGITS.fullmatch(tid)}
    saved = {tid: item for tid, item in _ROSTERS.items() if tid in needed and now < item[0]}
    _ROSTERS = saved
    for tid in sorted(needed.keys() - saved.keys())[:3]:
        label = str(needed[tid] or "").lower()
        slug = re.sub("[^a-z0-9]+", "-", label).strip("-")[:80]
        # Slugs are the provider's supported lookup form. An unavailable
        # team must not prevent the rest of the active teams being read.
        try:
            roster = team(slug or tid) or {}
            if str(roster.get("id")) != tid and slug:
                roster = team(tid) or {}
        except Exception:
            _ROSTERS = {**saved, tid: (now + 600, [])}
            raise
        photos = []
        if str(roster.get("id")) == tid:
            for p in (roster.get("players") or ())[:100]:
                url = p.get("image")
                if isinstance(url, str) and len(url) <= 500:
                    photos.append((str(p.get("id")), url, True))
        saved = {**saved, tid: (now + (43200 if photos else 1800), photos)}
        _ROSTERS = saved


def loop():
    """A separate paced reader. No network in forecast, board or member threads."""
    from .. import lolesports
    while True:
        try:
            db = sqlite3.connect(store.db_path().resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                rows = active(db)
            finally:
                db.close()
            refresh(rows, lolesports.team, time.monotonic())
        except Exception:
            time.sleep(600)
        else:
            time.sleep(120)


def sources(con):
    """Require a single active Riot id, present on the linked team's roster."""
    result = {"pp": _PP} if _PP else {}
    rosters = _ROSTERS
    if not rosters:
        return result
    ids = defaultdict(set)
    rows = active(con)
    owners = defaultdict(set)
    for tid, rid, pid, _ in rows:
        ids[pid].add((tid, rid))
        owners[rid].add(pid)
    photos = {t: items for t, (expiry, items) in rosters.items() if time.monotonic() < expiry}
    mapping = {pid: rid for tid, rid, pid, _ in rows
               if len(ids[pid]) == len(owners[rid]) == 1 and any(p[0] == rid for p in photos.get(tid, ()))}
    if mapping:
        result.update(riot_ids=mapping, riot=[p for items in photos.values() for p in items])
    return result
