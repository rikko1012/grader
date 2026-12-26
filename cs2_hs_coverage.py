"""Read-only early warning for missing headshots on recent completed HLTV maps.

For the existing site-watch worker. No provider calls, settlements or scheduling.
The older, longer-horizon check can continue to cover historical gaps.
"""
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import cs2_late_scores as late
import cs2_hs_provenance as provenance

_LAST = {}


def status():
    """Read only the last completed batch. Never query Postgres on a status request."""
    return _LAST


def refresh(now=None):
    """Called on the existing settlement worker. Pool has a 5-second statement limit."""
    global _LAST
    at = time.time() if now is None else now
    if os.environ.get("SCOUT_CS2_HS_COVERAGE", "1") == "0":
        _LAST = {"level": "off", "at": at}
        return
    try:
        import hltv
        con = hltv._connect()
        try:
            report = read(con, at)
        finally:
            con.close()
    except Exception as exc:
        report = {"level": "unknown", "error": type(exc).__name__}
    _LAST = {**report, "at": at}


LOOK_S, WRONG_S = 15 * 60, 60 * 60
MAX_MATCHES = 500
WINDOW_DAYS = 3

# Lead with the indexed match day. IDs are assigned out of order. One extra
# match makes overflow visible. Query the exact settlement fallback only on
# maps with holes and a partner receipt, once per such map, never per player.
SQL = """
WITH recent AS MATERIALIZED (
  SELECT matchid, forfeited_maps FROM match_overview
  WHERE date BETWEEN %(first)s AND %(last)s AND source='hltv'
  ORDER BY date DESC,matchid DESC LIMIT %(bound)s
), series AS MATERIALIZED (
  SELECT r.matchid, q.status, r.forfeited_maps,
         CASE WHEN (q.format='bo3' AND ((q.score1=2 AND q.score2 BETWEEN 0 AND 1)
                                     OR (q.score2=2 AND q.score1 BETWEEN 0 AND 1)))
                OR (q.format='bo5' AND ((q.score1=3 AND q.score2 BETWEEN 0 AND 2)
                                     OR (q.score2=3 AND q.score1 BETWEEN 0 AND 2)))
                OR (q.format='bo2' AND q.score1+q.score2=2 AND q.score1 BETWEEN 0 AND 2)
              THEN q.score1+q.score2 END AS expected,
         coalesce(raw.earliest_known_at,raw.fetched_at,q.updated_at) AS seen,
         (SELECT count(DISTINCT s.mapid) FROM matches s
          WHERE s.matchid=r.matchid AND s.mapid>0 AND s.sideid=0 AND s.score IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM match_maps m WHERE m.matchid=s.matchid AND m.mapid=s.mapid)) AS unlinked
  FROM recent r LEFT JOIN scrape_queue q ON q.matchid=r.matchid
  LEFT JOIN raw_pages raw ON raw.matchid=r.matchid
), links AS MATERIALIZED (
  SELECT s.matchid,m.number,m.mapid,m.mapstatsid
  FROM series s JOIN match_maps m ON m.matchid=s.matchid
  WHERE s.status='done' AND s.forfeited_maps=0
), scores AS MATERIALIZED (
  SELECT l.matchid,l.number,min(t.teamid) AS a,max(t.teamid) AS b,
         count(t.teamid) AS teams,count(t.score) AS scores,min(t.score) AS low,max(t.score) AS high
  FROM links l LEFT JOIN matches t ON t.matchid=l.matchid AND t.mapid=l.mapid AND t.sideid=0
  GROUP BY l.matchid,l.number
), boards AS MATERIALIZED (
  SELECT l.matchid,l.number,count(p.playerid) AS players,count(DISTINCT p.playerid) AS ids,
         count(CASE WHEN p.teamid=s.a THEN 1 END) AS team_a,
         count(CASE WHEN p.teamid=s.b THEN 1 END) AS team_b,
         count(CASE WHEN p.k>=0 AND p.d>=0 THEN 1 END) AS kd,
         count(h.playerid) AS recorded,count(d.playerid) AS details,
         count(CASE WHEN h.matchid=p.matchid AND h.k=p.k AND h.hs BETWEEN 0 AND p.k
                    AND (d.playerid IS NULL OR (d.matchid=p.matchid AND d.teamid=p.teamid
                         AND d.k=p.k AND d.hs=h.hs)) THEN 1 END) AS hits
  FROM links l JOIN scores s ON s.matchid=l.matchid AND s.number=l.number
  LEFT JOIN player_stats p ON p.matchid=l.matchid AND p.mapid=l.mapid AND p.sideid=0
  LEFT JOIN map_headshots h ON h.mapstatsid=l.mapstatsid AND h.playerid=p.playerid
  LEFT JOIN map_player_stats d ON d.mapstatsid=l.mapstatsid AND d.playerid=p.playerid AND d.sideid=0
  GROUP BY l.matchid,l.number
), checked AS MATERIALIZED (
  SELECT x.matchid,x.number,x.mapid,x.mapstatsid,s.teams,s.scores,s.low,s.high,
         b.players,b.ids,b.team_a,b.team_b,b.kd,b.recorded,b.hits,b.details,
         (SELECT count(*) FROM map_rounds r WHERE r.mapstatsid=x.mapstatsid) AS rounds,
         (SELECT count(*) FROM feed_map_hs g WHERE g.matchid=x.matchid AND g.number=x.number) AS partner
  FROM links x JOIN scores s ON s.matchid=x.matchid AND s.number=x.number
  JOIN boards b ON b.matchid=x.matchid AND b.number=x.number
)
SELECT t.matchid,t.status,t.forfeited_maps,t.seen,t.unlinked,t.expected,x.number,x.mapid,x.mapstatsid,
       EXISTS(SELECT 1 FROM scraper_state a WHERE a.key='hs-api:'||x.mapstatsid) AS api_marker,
       x.details,overview.parser_version AS overview_version,economy.parser_version AS economy_version,
       ov.not_before AS overview_after,ec.not_before AS economy_after,
       (SELECT value FROM scraper_state WHERE key='refused:overview') AS overview_gate,
       (SELECT value FROM scraper_state WHERE key='refused:economy') AS economy_gate,
       receipt.value AS receipt,
       CASE WHEN receipt.key IS NOT NULL THEN (
           SELECT json_agg(json_build_array(p.playerid,p.teamid,p.k,ph.hs))
           FROM player_stats p
           LEFT JOIN map_headshots ph ON ph.mapstatsid=x.mapstatsid AND ph.matchid=p.matchid
                                      AND ph.playerid=p.playerid AND ph.k=p.k
           WHERE p.matchid=x.matchid AND p.mapid=x.mapid AND p.sideid=0
       ) END AS receipt_rows,
       x.teams,x.scores,x.low,x.high,x.players,x.ids,x.team_a,x.team_b,x.kd,x.recorded,x.hits,x.rounds,x.partner,
       CASE WHEN x.hits<10 AND x.partner>0 THEN (SELECT f.source
""" + late._FROM + """
         AND f.matchid=x.matchid AND f.number=x.number AND f.mapid=x.mapid LIMIT 1) END AS backup
FROM series t LEFT JOIN checked x ON x.matchid=t.matchid
LEFT JOIN scraper_state receipt ON receipt.key='verified-hs:'||x.mapstatsid
LEFT JOIN mapstats_pages overview ON overview.mapstatsid=x.mapstatsid AND overview.matchid=x.matchid AND overview.kind='overview'
LEFT JOIN mapstats_pages economy ON economy.mapstatsid=x.mapstatsid AND economy.matchid=x.matchid AND economy.kind='economy'
LEFT JOIN mapstats_page_status ov ON ov.mapstatsid=x.mapstatsid AND ov.kind='overview'
LEFT JOIN mapstats_page_status ec ON ec.mapstatsid=x.mapstatsid AND ec.kind='economy'
ORDER BY t.matchid DESC,x.number
"""


def parameters(now):
    day = now.astimezone(timezone.utc).date()
    return {"first": (day - timedelta(days=WINDOW_DAYS-1)).isoformat(), "last": day.isoformat(),
            "bound": MAX_MATCHES + 1}


def _final(row):
    if row["teams"] != 2 or row["scores"] != 2:
        return False
    high, low = row["high"], row["low"]
    return ((high == 13 and 0 <= low <= 11)
            or (high >= 16 and (high-16) % 3 == 0 and 2 <= high-low <= 4))


def _age(now, seen):
    if not isinstance(seen, datetime) or seen.tzinfo is None:
        return None
    age = int((now - seen).total_seconds())
    return max(0, age) if age >= -60 else None


def summarize(rows, now):
    """A known loss wins over uncertainty. A failed or truncated read cannot clear an incident."""
    groups = defaultdict(list)
    for r in rows:
        groups[r["matchid"]].append(r)
    counts = Counter({k:0 for k in ("maps","covered","primary","cito","cs2observer","waiting","due",
                                    "primary_short","missing_players","api_marked","rejected_partner")})
    oldest = 0
    archive = []

    def hole(kind, r, n=1):
        nonlocal oldest
        counts[kind] += n
        counts["waiting"] += n
        age = _age(now, r["seen"])
        if age is None:
            counts["undated"] += n
        else:
            oldest = max(oldest, age)
            counts["due" if age >= WRONG_S else "watch" if age >= LOOK_S else "new"] += n

    for maps in groups.values():
        first = maps[0]
        if first["forfeited_maps"]:
            counts["forfeited"] += 1
            continue
        if first["status"] != "done":
            counts["unconfirmed"] += 1
            continue
        counts["finished"] += 1
        expected = first.get("expected")
        linked = 0 if first["number"] is None else len(maps)
        unlinked = max(first["unlinked"], (expected or 0)-linked)
        if unlinked:
            hole("unlinked", first, unlinked)
        if first["number"] is None:
            if not unlinked:
                hole("no_maps", first)
            continue
        repeated = len({r["mapid"] for r in maps}) != len(maps)
        pages = [r["mapstatsid"] for r in maps if r["mapstatsid"] is not None]
        if (repeated or len(set(pages)) != len(pages) or (expected and linked>expected)
                or [r["number"] for r in maps] != list(range(1, len(maps)+1))):
            hole("ambiguous", first)
            continue
        for r in maps:
            counts["maps"] += 1
            archive.append(dict(r, final=_final(r)))
            if r.get("api_marker"):
                counts["api_marked"] += 1
            if not _final(r):
                hole("scores", r)
            elif r["rounds"] not in (0, r["high"]+r["low"]):
                hole("rounds", r)
            elif (r["players"],r["ids"],r["team_a"],r["team_b"],r["kd"]) != (10,10,5,5,10):
                hole("roster", r)
            elif r["hits"] != r["recorded"]:
                hole("conflict", r)
            else:
                counts["primary"] += r["hits"]
                counts["primary_short"] += 10-r["hits"]
                if r["hits"] == 10:
                    counts["covered"] += 1
                elif r["backup"] in late._SOURCES and r["partner"] == 10:
                    counts[r["backup"]] += 10-r["hits"]
                    counts["covered"] += 1
                else:
                    counts["missing_players"] += 10-r["hits"]
                    if r["partner"]:
                        counts["rejected_partner"] += 1
                    hole("partial" if r["hits"] else "absent", r)

    truncated = len(groups) > MAX_MATCHES
    level = ("wrong" if counts["due"] else "unknown" if truncated or counts["undated"] else
             "look" if counts["watch"] else "good")
    note = (f"{counts['covered']}/{counts['maps']} maps covered for settlement, "
            f"{counts['primary']} primary rows ({counts['api_marked']} maps with API receipts), "
            f"{counts['cito']} Cito and {counts['cs2observer']} CS2Observer backup rows, "
            f"{counts['waiting']} pending, {counts['due']} over an hour")
    if counts["waiting"]:
        note += ", " + ", ".join(f"{counts[k]} {k}" for k in
                    ("absent","partial","rejected_partner","conflict","roster","scores","rounds","ambiguous",
                     "unlinked","no_maps") if counts[k])
    if truncated:
        note += f", truncated at {len(groups)} matches"
    if counts["undated"]:
        note += f", {counts['undated']} without a reliable age"
    return dict(level=level, note=note, matches=len(groups), truncated=truncated,
                oldest_s=oldest, waiting=counts["waiting"], due=counts["due"], counts=dict(counts),
                archive=provenance.report(archive, now, truncated))


def read(con, now=None):
    """One SELECT on the watch worker's existing read-only, timeout-limited HLTV connection."""
    try:
        if now is None:
            now = datetime.now(timezone.utc)
        elif isinstance(now, (int,float)):
            now = datetime.fromtimestamp(now,timezone.utc)
        if now.tzinfo is None:
            raise ValueError("Use UTC or an aware datetime")
        with con.cursor() as cur:
            cur.execute(SQL, parameters(now))
            names = [d[0] for d in cur.description]
            rows = [dict(zip(names, r)) for r in cur.fetchall()]
        return summarize(rows, now)
    except Exception as exc:
        return dict(level="unknown", note="Recent headshot coverage unavailable", error=type(exc).__name__)
