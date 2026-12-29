"""One streamed PrizePicks slate, split by exact provider league before publication.

Only the latest complete response is cached. It never extends a quote's age.
Readers open one atomic, bounded snapshot and decode one league at a time.
"""
import json
import os
import time
import zlib
import zipfile
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import jsonstream, net
from .lines import PP_HEADERS, PP_URL

FILE = "current-prizepicks.zip"
MAX_WIRE = 96_000_000
MAX_PART = 20_000_000
MAX_CACHE = 16_000_000
MAX_PORTRAIT_TEAMS = 64 * 1024
MAX_AGE = 225
REFRESH = 120


def enabled():
    return os.getenv("SCOUT_PP_COMBINED","1") != "0"


def leagues():
    from .new_sports.offers import PP_LEAGUES
    from .expansion_offers import PP_SOCCER_LEAGUES
    return set(PP_LEAGUES.values()) | set(PP_SOCCER_LEAGUES) | {5}


def location():
    from .config import DATA_DIR
    return DATA_DIR/"new_sports"/FILE


# pp-left-out-1223 (owner 2026-12-23: "PrizePicks 100% has lines up" / "NHL"): the list was split by league NUMBER and
# every other number was dropped without a trace, so a league that moved, or that the list leaves out, looked like "no
# lines". The header now names every league in the list; a known name under a new number is followed from the next read.
NAMES = {"mlb":"MLB","nhl":"NHL","wnba":"WNBA","cbb":"CBB","cfb":"CFB","valorant":"VAL","cod":"COD"}
LISTED_MAX = 120


def moved(header):
    """{sport: number} for a league the list carries under its exact name but not under the number we know."""
    from .new_sports.offers import PP_LEAGUES
    out, seen = {}, (header or {}).get("listed") or {}
    for sport, name in NAMES.items():
        if (seen.get(str(PP_LEAGUES[sport])) or [None,0])[1]:
            continue
        same = [lid for lid, (n, rows) in seen.items() if n==name and rows and lid.isdigit()]
        if len(same)==1:
            out[sport] = int(same[0])
    return out


def last_header(path=None):
    """The header of the last complete list, whatever its age; {} when there is none."""
    try:
        with zipfile.ZipFile(path or location()) as z:
            if z.getinfo("capture").file_size>10000:
                return {}
            return json.loads(z.read("capture"))
    except (OSError,KeyError,ValueError,zipfile.BadZipFile):
        return {}


def listed_now(path=None):
    """For ops: what the last list held, league by league -> {at, received, leagues: {number: [name, rows]}, moved}."""
    head = last_header(path)
    return {"at":head.get("observed"),"received":head.get("received"),"leagues":head.get("listed") or {},"moved":moved(head)}


def chunks(response):
    size = 0
    deadline = time.monotonic()+28
    for block in response.iter_content(chunk_size=65536):
        size += len(block)
        if size > MAX_WIRE or time.monotonic()>deadline:
            raise ValueError("over budget")
        yield block


class _Part:
    def __init__(self):
        self.enc = zlib.compressobj(2)
        self.z = bytearray()
        self.size = 0
        self.count = 0

    def add(self, kind, row):
        b = (json.dumps([kind,row],separators=(",",":"),allow_nan=False)+"\n").encode()
        self.size += len(b)
        if self.size > MAX_PART:
            raise ValueError("league size")
        self.z.extend(self.enc.compress(b))
        self.count += kind in ("data","over_under_lines")

    def finish(self):
        self.z.extend(self.enc.flush())
        self.enc = None
        return self.z


def save_stream(path, blocks, at, wanted=None):
    """Require complete pagination and references. A truncated 200 is never a clear."""
    from . import listed, listed_coverage
    observer = listed.watch('prizepicks') if wanted is None else None
    checks = listed_coverage.begin(observer,at)
    from .new_sports import pp_period_prices
    periods = pp_period_prices.Capture(_Part) if wanted is None and pp_period_prices.enabled() else None
    wanted = leagues() | set(moved(last_header(path)).values()) if wanted is None else wanted
    parts = {str(i):_Part() for i in wanted}
    seen, ids, refs, got = set(),set(),defaultdict(set),set()
    # Team resources can precede the game. Keep the display fields and the bounded
    # provider ID required by college_fixture, even for opponents without lines.
    # Missing or conflicting links must never invalidate an entire league.
    team_names, by_team = {}, defaultdict(set)
    rows_of, name_of = defaultdict(int), {}
    meta = None
    from . import slate_envelope
    page = {}
    sent = 0
    for k,array,r in jsonstream.members(blocks):
        if k in slate_envelope.FIELDS:
            slate_envelope.observe(page, k, array, r, jsonstream.START)
        if not array or r is jsonstream.START:
            if k in seen:
                raise ValueError("duplicate field")
            seen.add(k)
            if k in ("data","included") and not array:
                raise ValueError("bad array")
            if k=="meta":
                meta = r
            if k=="links" and (not isinstance(r,dict) or r.get("next")):
                raise ValueError("next page")
            continue
        if observer is not None:
            if checks is not None and (k == "data" or (k == "included" and r.get("type") in ("league", "game"))):
                checks.accept(k,r)
            observer.accept(k,r)
        if k=="data":
            if "included" in seen:
                raise ValueError("unexpected order")
            sent += 1
            rel = r["relationships"]
            lid = str(rel["league"]["data"]["id"])
            if not lid.isdigit():
                raise ValueError("invalid league")
            rows_of[lid] += 1
            if periods is not None:
                periods.offer(lid, r)
            if lid not in parts:
                continue
            rid = str(r["id"])
            if not rid or (lid,rid) in ids or not isinstance(r.get("attributes"),dict):
                raise ValueError("duplicate or invalid offer")
            ids.add((lid,rid))
            for name in ("league","game","new_player","duration","stat_type","projection_type"):
                item = (rel.get(name) or {}).get("data")
                if item is None:
                    if name in ("league","new_player","duration"):
                        raise ValueError("incomplete proposal")
                    continue
                refs[(item["type"],str(item["id"]))].add(lid)
            if len(ids)>45000 or len(refs)>24000:
                raise ValueError("index size")
            parts[lid].add(k,r)
        elif k=="included":
            ref = r["type"],str(r["id"])
            if periods is not None:
                periods.included(ref, r)
            if ref[0] == "league" and len(name_of) < 1000:
                name = str((r.get("attributes") or {}).get("name") or "")
                name_of[ref[1]] = "".join(c for c in name if " "<=c<="~" and c not in '"\\')[:24]
            if ref[0] == "team":
                fields = r.get("attributes")
                if ref in team_names:
                    team_names[ref] = None
                elif len(team_names) < 5000 and isinstance(fields, dict):
                    team_names[ref] = {k: fields[k] for k in ("abbreviation", "name", "market", "ppid")
                                       if isinstance(fields.get(k), str) and len(fields[k]) <= 200}
            if ref not in refs:
                continue
            if ref in got or not isinstance(r.get("attributes"),dict):
                raise ValueError("invalid entity")
            if ref[0] == "game" and isinstance(r.get("relationships"), dict):
                for team_key in ("home_team_data", "away_team_data"):
                    edge = r["relationships"].get(team_key)
                    t = edge.get("data") if isinstance(edge, dict) else None
                    if isinstance(t, dict) and t.get("type") == "team" and t.get("id"):
                        by_team[("team", str(t["id"]))].update(refs[ref])
            got.add(ref)
            for lid in refs[ref]:
                parts[lid].add(k,r)
    slate_envelope.check(page, sent)
    if (not sent or not {"included","data","meta"} <= seen or not isinstance(meta,dict)
            or meta.get("current_page") != 1 or meta.get("total_pages") != 1
            or (meta.get("total_count") is not None and meta["total_count"]!=sent)
            or not ids or refs.keys()!=got):
        raise ValueError("incomplete response")
    from .new_sports.offers import PP_LEAGUES
    college_parts = {str(PP_LEAGUES[s]) for s in ("cbb", "cfb")}
    for ref, targets in by_team.items():
        if team_names.get(ref):
            for idx in targets:
                attributes = team_names[ref]
                if idx not in college_parts and "ppid" in attributes:
                    attributes = {k: v for k, v in attributes.items() if k != "ppid"}
                parts[idx].add("included", {"type": "team", "id": ref[1], "attributes": attributes})
    seen_leagues = {lid:[name_of.get(lid,""),n] for lid,n in sorted(rows_of.items(),key=lambda x:-x[1])[:LISTED_MAX]}
    if periods is not None:
        for lid in periods.parts:
            if lid in rows_of and lid not in seen_leagues:
                seen_leagues[lid] = [name_of.get(lid,""),rows_of[lid]]
    header = _publish(path,parts,at,sent,seen_leagues, periods.complete() if periods else None,
                      periods.team_labels(team_names) if periods else None)
    listed.save(observer,Path(path).parent,at)
    if checks is not None:
        checks.finish(Path(path).parent)
    return header


def _publish(path,parts,at,sent,seen_leagues=None,optional=None,portrait_teams=None):
    allocated = 0
    path = Path(path)
    target = path.with_name("."+path.name+".tmp")
    header = {"schema":1,"observed":at,"received":sent,"counts":{k:v.count for k,v in parts.items()},
              **({"listed":seen_leagues} if seen_leagues is not None else {})}
    try:
        # The quote collector's single-writer lease owns this fixed temporary file.
        with zipfile.ZipFile(target,"w",compression=zipfile.ZIP_STORED) as z:
            for lid,p in parts.items():
                data = p.finish()
                allocated += len(data)
                if allocated>MAX_CACHE-10000:
                    raise ValueError("oversize slate")
                z.writestr(lid,data)
            for lid, part in (optional or {}).items():
                if lid not in parts:
                    data = part.finish()
                    if allocated + len(data) <= MAX_CACHE - 10000:
                        z.writestr(lid, data)
                        header["counts"][lid] = part.count
                        allocated += len(data)
            # Last priority. These display-only labels must never alter parser
            # inputs or take space away from a primary or period quote.
            if portrait_teams:
                labels = json.dumps(portrait_teams, separators=(",", ":")).encode()
                if len(labels) <= MAX_PORTRAIT_TEAMS and allocated + len(labels) <= MAX_CACHE - 10000:
                    z.writestr("portrait-teams", labels)
            z.writestr("capture",json.dumps(header))
        os.replace(target,path)
    finally:
        target.unlink(missing_ok=True)
    return header


def fetch(path):
    from .expansion_sources import pp_consumer_read
    def send():
        with closing(net.get_stream(PP_URL, params={"per_page":1000,"single_stat":"true","game_mode":"pickem"},
                                    headers=PP_HEADERS,timeout=20,tries=1)) as response:
            return save_stream(path,chunks(response),time.time())
    return pp_consumer_read("new_sports_slate",PP_URL,send,budget=[5.])


def fetch_one(path,league):
    """One league read on its own, without the list's filters (every row is still checked by the league's own parser)."""
    from .expansion_sources import pp_consumer_read
    def send():
        with closing(net.get_stream(PP_URL, params={"league_id":league,"per_page":1000},
                                    headers=PP_HEADERS,timeout=20,tries=1)) as response:
            return save_stream(path,chunks(response),time.time(),{league})
    return pp_consumer_read("new_sports_one",PP_URL,send,budget=[5.])


class Current:
    fields = ("data","included")
    offers = "data"
    enabled = staticmethod(enabled)
    def __init__(self,path=None,now=None):
        self.path = path or location()
        self.now = time.time() if now is None else now

    def __enter__(self):
        if not self.enabled() or self.path.stat().st_size>MAX_CACHE:
            raise ValueError("no usable slate")
        self.z = zipfile.ZipFile(self.path)
        try:
            if self.z.getinfo("capture").file_size>10000:
                raise ValueError("oversize header")
            self.header = json.loads(self.z.read("capture"))
            self.at = self.header["observed"]
            if self.header["schema"]!=1 or not 0<=self.now-self.at<=MAX_AGE:
                raise ValueError("expired slate")
            self.observed = datetime.fromtimestamp(self.at,timezone.utc).isoformat()
            return self
        except Exception:
            self.z.close()
            raise

    def __exit__(self,*_):
        self.z.close()

    def portrait_teams(self):
        if ("portrait-teams" in self.z.namelist()
                and self.z.getinfo("portrait-teams").file_size <= MAX_PORTRAIT_TEAMS):
            return json.loads(self.z.read("portrait-teams"))
        return {}

    def league(self, lid, *, max_bytes=MAX_PART):
        lid = str(lid)
        if self.z.getinfo(lid).file_size>MAX_CACHE:
            raise ValueError("large part")
        enc = zlib.decompressobj()
        limit = min(MAX_PART, max_bytes)
        raw = enc.decompress(self.z.read(lid),limit+1)
        if not enc.eof or enc.unused_data or len(raw)>limit:
            raise ValueError("invalid part")
        out = {k:[] for k in self.fields}
        for line in raw.splitlines():
            k,v = json.loads(line)
            out[k].append(v)
        if len(out[self.offers])!=self.header["counts"][lid]:
            raise ValueError("truncated part")
        return out
