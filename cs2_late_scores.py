"""Read late, roster-verified map results for settlement only.

Never used by projection or player history readers. The collector validates the original
scoreboard. Verify it still agrees with the entire current roster on read.
"""

_SOURCES = ("cito", "cs2observer")

# The collector accepts CS2Observer only on a complete HLTV series. A backup
# remains usable only on the same map, in the same position, for the same team.
# Recheck all ten kills. No mixing two partial sources or overriding an official row.
_CHECK = """
f.source IN ('cito','cs2observer') AND f.hs BETWEEN 0 AND ps.k
AND (f.source='cito' OR (mo.source='hltv' AND mm.mapstatsid>0))
AND mo.forfeited_maps=0 AND mm.mapid>0
AND (SELECT count(*) FROM matches s WHERE s.matchid=mm.matchid AND s.mapid=mm.mapid AND s.sideid=0)=2
AND ((own.score=13 AND opp.score BETWEEN 0 AND 11) OR (opp.score=13 AND own.score BETWEEN 0 AND 11)
     OR (own.score>=16 AND mod(own.score-16,3)=0 AND own.score-opp.score BETWEEN 2 AND 4)
     OR (opp.score>=16 AND mod(opp.score-16,3)=0 AND opp.score-own.score BETWEEN 2 AND 4))
AND (SELECT count(*) FROM map_rounds rr WHERE rr.mapstatsid=mm.mapstatsid) IN (0, own.score+opp.score)
AND NOT EXISTS (SELECT 1 FROM match_maps other WHERE other.matchid=mm.matchid
                AND other.number<>mm.number AND (other.mapid=mm.mapid OR other.mapstatsid=mm.mapstatsid))
AND (SELECT count(*) FROM feed_map_hs b WHERE b.matchid=mm.matchid AND b.number=mm.number)=10
AND NOT EXISTS (
    SELECT 1 FROM map_player_stats d
    LEFT JOIN feed_map_hs b ON b.matchid=mm.matchid AND b.number=mm.number AND b.mapid=mm.mapid
         AND b.playerid=d.playerid AND b.teamid=d.teamid AND b.k=d.k AND b.hs=d.hs
    WHERE d.mapstatsid=mm.mapstatsid AND d.sideid=0 AND (d.matchid<>mm.matchid OR b.playerid IS NULL))
AND EXISTS (
    SELECT count(*) FROM player_stats r
    LEFT JOIN feed_map_hs b ON b.matchid=r.matchid AND b.number=mm.number AND b.mapid=r.mapid
         AND b.playerid=r.playerid AND b.teamid=r.teamid AND b.k=r.k AND b.source=f.source
         AND b.hs BETWEEN 0 AND r.k
    LEFT JOIN map_headshots h0 ON h0.mapstatsid=mm.mapstatsid AND h0.playerid=r.playerid
    WHERE r.matchid=mm.matchid AND r.mapid=mm.mapid AND r.sideid=0
    HAVING count(*)=10 AND count(DISTINCT r.playerid)=10 AND count(b.hs)=10 AND max(b.hs)>0
       AND count(CASE WHEN r.d>=0 THEN 1 END)=10
       AND count(CASE WHEN r.teamid=own.teamid THEN 1 END)=5
       AND count(CASE WHEN r.teamid=opp.teamid THEN 1 END)=5
       AND count(CASE WHEN h0.playerid IS NULL OR
           (h0.matchid=r.matchid AND h0.k=r.k AND h0.hs=b.hs) THEN 1 END)=10)
"""

_FROM = """
FROM feed_map_hs f
JOIN match_maps mm ON mm.matchid=f.matchid AND mm.number=f.number AND mm.mapid=f.mapid
JOIN match_overview mo ON mo.matchid=mm.matchid
JOIN maps mp ON mp.mapid=mm.mapid
JOIN player_stats ps ON ps.matchid=f.matchid AND ps.mapid=f.mapid AND ps.sideid=0
     AND ps.playerid=f.playerid AND ps.teamid=f.teamid AND ps.k=f.k
JOIN matches own ON own.matchid=mm.matchid AND own.mapid=mm.mapid AND own.sideid=0 AND own.teamid=ps.teamid
JOIN matches opp ON opp.matchid=mm.matchid AND opp.mapid=mm.mapid AND opp.sideid=0 AND opp.teamid<>ps.teamid
WHERE NOT EXISTS (SELECT 1 FROM map_headshots h WHERE h.mapstatsid=mm.mapstatsid AND h.playerid=ps.playerid)
AND """ + _CHECK

SQL = "SELECT mm.number, ps.k, f.hs, ps.teamid, mp.name, f.source" + _FROM + " AND f.matchid=%s AND f.playerid=%s"


def missing_table(exc):
    return getattr(exc, "pgcode", "") in ("42P01", "42501") and "feed_map_hs" in str(exc)


def _read(cur, sql, params):
    try:
        cur.execute(sql, params)
        return cur.fetchall()
    except Exception as exc:
        if not missing_table(exc):
            raise
        if not getattr(cur.connection, "autocommit", True):
            cur.connection.rollback()
        return []


def supported_headshots(row):
    """An observed zero is valid. Each headshot must be one of this player's kills."""
    k, hs = row.get("kills"), row.get("headshots")
    return all(type(v) is int or (type(v) is float and v.is_integer()) for v in (k, hs)) and 0 <= hs <= k


def fill(cur, ids, rows):
    """Return new rows only for missing counts, keeping all availability/partial checks."""
    if len(ids) != 1 or not any(r.get("headshots") is None and not r.get("partial") for r in rows):
        return rows
    mid = rows[0].get("hltv_match")
    if (not mid or any(r.get("hltv_match") != mid for r in rows)
            or len({r.get("number") for r in rows}) != len(rows)):
        return rows
    data = _read(cur, SQL, (mid, ids[0]))
    if not data or len({r[0] for r in data}) != len(data) or len({r[3] for r in data}) != 1:
        return rows
    import hltv
    source = {(n, k, "de_" + hltv._norm(m)): (hs, feed) for n,k,hs,_,m,feed in data
              if feed in _SOURCES and type(k) is int and type(hs) is int and 0 <= hs <= k}
    out = []
    for row in rows:
        hit = source.get((row.get("number"), row.get("kills"), row.get("map")))
        if hit and row.get("headshots") is None and not row.get("partial"):
            row = dict(row, headshots=hit[0], headshot_source=hit[1])
        out.append(row)
    return out


def pair(cur, ids, mid, original, evidence=None):
    """Reconfirm both original map identities and kills before filling a missing 1-2 total."""
    if (len(ids) != 1 or not original.get("found") or original.get("partial")
            or original.get("headshots") is not None or original.get("kills") is None):
        return None
    import hltv
    rows = hltv._series_rows(cur, ids, "2000-01-01", "AND mo.matchid = %(mid)s", {"mid":mid})
    rows = sorted(rows, key=lambda row: row["number"])
    if ([r["number"] for r in rows] != [1, 2] or any(r.get("partial") or r.get("hltv_match") != mid
            or type(r.get("kills")) is not int for r in rows) or [r["map"] for r in rows] != original.get("maps")
            or sum(r["kills"] for r in rows) != original["kills"]):
        return None
    complete = fill(cur, ids, rows)
    if not all(supported_headshots(r) for r in complete):
        return None
    if evidence is not None:
        evidence.update(headshot_sources=[r.get("headshot_source", "hltv") for r in complete],
                        per_map=[[r["kills"], r["headshots"]] for r in complete])
    return sum(r["headshots"] for r in complete)
