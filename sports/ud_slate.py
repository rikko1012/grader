"""Stream the public cross-sport Underdog index once. Isolate each sport by
game, appearance and player. No raw page archive or foreground traffic.
"""
import os
import time
from contextlib import closing
from pathlib import Path
from collections import defaultdict
from . import jsonstream, net, pp_slate
from .lines import UD_HEADERS, UD_URL

FILE = "current-underdog.zip"
REFRESH = 120
FIELDS = ("appearances","games","players","over_under_lines")


def enabled():
    return os.getenv("SCOUT_UD_COMBINED","1") != "0"


def save_stream(path, blocks, at):
    from .new_sports.underdog import SPORT_IDS
    from . import listed
    observer = listed.watch('underdog')
    parts = {s:pp_slate._Part() for s in SPORT_IDS.values()}
    seen,apps,games,ids,users = set(),{},{},set(),set()
    needed=defaultdict(set)
    from . import slate_envelope
    page = {}
    sent = 0
    for k,array,r in jsonstream.members(blocks):
        if k in slate_envelope.FIELDS:
            slate_envelope.observe(page, k, array, r, jsonstream.START)
        if not array or r is jsonstream.START:
            if k in seen or (not array and k in FIELDS):
                raise ValueError("invalid index")
            seen.add(k)
            continue
        if observer is not None:
            observer.accept(k,r)
        if k not in FIELDS:
            continue
        rid = str(r["id"])
        if not r["id"] or (k,rid) in ids or len(ids)>=60000:
            raise ValueError("invalid index id")
        ids.add((k,rid))
        if k=="appearances":
            if r.get("match_type")=="Game":
                apps[rid]={name:r[name] for name in ("id","match_id","match_type","player_id","team_id")}
        elif k=="games":
            lid = r["sport_id"]
            games[rid]=lid
            if lid in parts:
                parts[lid].add(k,r)
        elif k=="over_under_lines":
            label=r["over_under"]["appearance_stat"]
            sent+=1
            if label.get("match_type")!="Game":
                continue
            if "games" not in seen or "appearances" not in seen:
                raise ValueError("unexpected index order")
            lid = games[str(label["match_id"])]
            if lid not in parts:
                continue
            aid = str(label["appearance_id"])
            app = apps[aid]
            if str(app["match_id"])!=str(label["match_id"]):
                raise ValueError("ambiguous game")
            if (lid,aid) not in users:
                users.add((lid,aid))
                needed[lid].add(str(app["player_id"]))
                parts[lid].add("appearances",app)
            parts[lid].add(k,r)
        elif k=="players":
            lid=r["sport_id"]
            if lid in parts and rid in needed[lid]:
                needed[lid].remove(rid)
                parts[lid].add(k,r)
    slate_envelope.check(page, sent)
    if not set(FIELDS)<=seen or not sent or not games or not apps or any(needed.values()):
        raise ValueError("truncated Underdog index")
    header = pp_slate._publish(path,parts,at,sent)
    listed.save(observer,Path(path).parent,at)
    return header


def fetch(path):
    with closing(net.get_stream(UD_URL,headers=UD_HEADERS,timeout=20,tries=1)) as response:
        return save_stream(path,pp_slate.chunks(response),time.time())


class Current(pp_slate.Current):
    fields = FIELDS
    offers = "over_under_lines"
    enabled = staticmethod(enabled)
