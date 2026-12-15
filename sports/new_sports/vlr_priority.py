"""Follow official completed match links on an upcoming VLR matchup.

The default results feed omits some tournaments. Use a portion of the normal
archive detail budget. Keep the regular one-year sweep moving on every batch.
"""
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from bs4 import BeautifulSoup

LINK = re.compile(r'^/([0-9]{1,12})/[a-zA-Z0-9-]{1,220}$')


def offered_matches(root, ordered, pairs, at, details):
    """Refresh offered, unique VLR pairs inside half of the existing detail budget.

    Never add an ID from a book or revive a deleted, live or TBD match. Keep
    oldest-first rotation both within the active set and for all other games.
    """
    if details < 2 or not pairs or os.environ.get("SPORTS_VAL_ACTIVE_FIXTURES", "1") != "1":
        return []
    from collections import Counter
    from . import member
    from .identity import instant, key

    now = instant(at)
    wanted = set()
    for platform, o in member.read_offers(root, "valorant", now, {}, {}):
        if platform != "underdog" or not member._offer_ok("valorant", platform, o, now, {}):
            continue
        a, b = key(o.get("team_name")), key(o.get("opponent_name"))
        if a and b and a != b:
            wanted.add(tuple(sorted((a, b))))
    counts = Counter(pairs.get(mid) for mid in ordered)
    return [mid for mid in ordered if pairs.get(mid) in wanted and counts[pairs[mid]] == 1][:min(2, details // 2)]


def related(html, current):
    page = BeautifulSoup(html, 'html.parser')
    links = {}
    for a in page.select('.match-histories a.match-histories-item[href], .match-h2h-matches a.mod-h2h[href]'):
        link = a.get('href', '')
        k = LINK.fullmatch(link)
        if k and k[1] != str(current):
            links.setdefault(k[1], link)
    return list(links.values())[:15]


def missing(directory, limit, *, now=None):
    if limit <= 0:
        return []
    folder = directory / "upcoming"
    index = folder / "index.json"
    if not index.exists():
        return []
    at = now or datetime.now(timezone.utc)
    def age(v):
        return (at-datetime.fromisoformat(v.replace('Z','+00:00'))).total_seconds()
    data = json.loads(index.read_text())
    if not 0 <= age(data["observed_at"]) <= 21600:
        return []
    links = {}
    for mid in data['ids'][:50]:
        if not str(mid).isdigit():
            continue
        path = folder / (str(mid)+'.json')
        if not path.is_file():
            continue
        detail = json.loads(path.read_text())
        event = detail.get('event') or {}
        if (event.get('id') != 'valorant:vlr:'+str(mid) or event.get('status')!='scheduled'
                or not 0<=age(event['observed_at'])<=21600 or age(event['start'])>=0):
            continue
        for href in detail.get('related',[])[:15]:
            m = LINK.fullmatch(href)
            if m and m[1]!=str(mid):
                links.setdefault(m[1],href)
    path = directory/'history.db'
    if links and path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='coverage'").fetchone():
                params = ','.join('?' for _ in links)
                for mid,checked,count in db.execute(
                        'SELECT source_event,checked_at,player_rows FROM coverage WHERE source_event IN ('+params+')',
                        tuple(links)):
                    # A roster correction may bring a currently empty page back.
                    if 0<=age(checked)<(604800 if count else 21600):
                        links.pop(mid,None)
    return [('https://www.vlr.gg'+v, {'id':k}) for k,v in list(links.items())[:limit]]
