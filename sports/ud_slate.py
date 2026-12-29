"""Stream the public cross-sport Underdog index once. Isolate each sport by
game, appearance and player. No raw page archive or foreground traffic.
"""
import os
import time
import math
from contextlib import closing
from pathlib import Path
from collections import defaultdict
from . import jsonstream, net, pp_slate
from .lines import UD_HEADERS, UD_URL

FILE = "current-underdog.zip"
REFRESH = 120
FIELDS = ("appearances","games","players","over_under_lines")
# Counts only. An observed tag does not register a market, settle a pick
# or add a league to the provider polling schedule.
_TAGS = frozenset(("MLB", "NBA", "NFL", "FIFA", "TENNIS", "NHL", "CBB", "CFB", "WNBA",
                   "VAL", "ESPORTS", "CS", "LOL", "DOTA"))


def listed_now(path, now=None):
    """Read a bounded summary from the last complete index, separate from its six supported partitions."""
    from .new_sports.underdog import SPORT_IDS
    result = {"state": "unknown", "mlb_adapter": SPORT_IDS.get("mlb") == "MLB"}
    try:
        head = pp_slate.last_header(path)
        at, sent = head["observed"], head["received"]
        counts, other_tags = head["listed"]["counts"], head["listed"]["other_tags"]
        age = (time.time() if now is None else now) - at
        if (head["schema"] != 1 or not math.isfinite(age) or age < 0 or type(sent) is not int or sent <= 0
                or not isinstance(counts, dict) or not counts.keys() <= _TAGS | {"other", "non_game"}
                or any(not isinstance(v,list) or len(v) != 3 or any(type(n) is not int or not 0 <= n <= 60000 for n in v)
                       or v[2] > v[1] for v in counts.values()) or sum(v[1] for v in counts.values()) != sent
                or type(other_tags) is not int or not 0 <= other_tags <= counts.get("other", [0])[0]):
            return result
        result.update(state="current" if age <= pp_slate.MAX_AGE else "stale", at=at, received=sent,
                      games={k:v[0] for k,v in counts.items() if v[0]},
                      lines={k:v[1] for k,v in counts.items() if v[1]},
                      mlb_active=counts.get("MLB", [0,0,0])[2],
                      other_active=counts.get("other", [0,0,0])[2], other_tags=other_tags)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        pass
    return result


def listing_alerts(report):
    """One warning per snapshot, only for a supported sport missing its adapter."""
    if (report.get("state") == "current" and report.get("mlb_adapter") is False
            and report.get("mlb_active", 0) > 0):
        return [{"level":"warn", "code":"underdog_mlb_not_registered",
                 "detail":{"active_lines":report["mlb_active"]}}]
    return []


def enabled():
    return os.getenv("SCOUT_UD_COMBINED","1") != "0"


def save_stream(path, blocks, at):
    from .new_sports.underdog import SPORT_IDS
    from . import listed, listed_coverage
    observer = listed.watch('underdog')
    checks = listed_coverage.begin(observer,at)
    parts = {s:pp_slate._Part() for s in SPORT_IDS.values()}
    seen,apps,games,ids,users = set(),{},{},set(),set()
    needed=defaultdict(set)
    # Retain counts, not names, source IDs, or rows from unsupported sports.
    totals = defaultdict(lambda: [0, 0, 0])
    untracked = set()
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
            if checks is not None and k == "over_under_lines":
                checks.accept(k,r)
            observer.accept(k,r)
        if k not in FIELDS:
            continue
        rid = str(r["id"])
        if not r["id"] or (k,rid) in ids or len(ids)>=60000:
            raise ValueError("invalid index id")
        ids.add((k,rid))
        if k=="appearances":
            if r.get("match_type")=="Game":
                # Appearances can precede games. Keep the provider's position
                # evidence until the game identifies the league. Older records
                # without it must stay readable and cannot prove a goalie.
                base={name:r[name] for name in ("id","match_id","match_type","player_id","team_id")}
                apps[rid]=(base, r.get("type"), r.get("position_id"), r.get("sport_id"))
        elif k=="games":
            lid = r["sport_id"]
            games[rid]=lid
            totals[lid if lid in _TAGS else "other"][0] += 1
            if ((lid == "MLB" or lid not in _TAGS) and r.get("status") == "scheduled"
                    and (listed.timestamp(r.get("scheduled_at")) or 0) > at):
                untracked.add(rid)
            if lid in parts:
                parts[lid].add(k,r)
        elif k=="over_under_lines":
            label=r["over_under"]["appearance_stat"]
            sent+=1
            if label.get("match_type")!="Game":
                totals["non_game"][1] += 1
                continue
            if "games" not in seen or "appearances" not in seen:
                raise ValueError("unexpected index order")
            lid = games[str(label["match_id"])]
            bucket = totals[lid if lid in _TAGS else "other"]
            bucket[1] += 1
            if (str(label["match_id"]) in untracked
                    and r.get("status") == "active" and not r.get("live_event")
                    and r["over_under"].get("category") == "player_prop"
                    and (not r.get("expires_at") or (listed.end_at(r) or 0) > at)
                    and isinstance(r.get("options"), list)
                    and any(isinstance(o,dict) and o.get("choice") in ("higher","lower")
                            and str(o.get("over_under_line_id") or rid) == rid
                            and o.get("status") == "active" for o in r["options"])):
                bucket[2] += 1
            if lid not in parts:
                continue
            aid = str(label["appearance_id"])
            app,kind,position,sport = apps[aid]
            if str(app["match_id"])!=str(label["match_id"]):
                raise ValueError("ambiguous game")
            if (lid,aid) not in users:
                users.add((lid,aid))
                needed[lid].add(str(app["player_id"]))
                if lid == "NHL":
                    for key,value in (("type",kind),("position_id",position),("sport_id",sport)):
                        if value is not None:
                            app[key]=value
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
    audit = {"counts":dict(totals), "other_tags":len(set(games.values()) - _TAGS)}
    header = pp_slate._publish(path,parts,at,sent,audit)
    listed.save(observer,Path(path).parent,at)
    if checks is not None:
        checks.finish(Path(path).parent)
    return header


def fetch(path):
    with closing(net.get_stream(UD_URL,headers=UD_HEADERS,timeout=20,tries=1)) as response:
        return save_stream(path,pp_slate.chunks(response),time.time())


class Current(pp_slate.Current):
    fields = FIELDS
    offers = "over_under_lines"
    enabled = staticmethod(enabled)
