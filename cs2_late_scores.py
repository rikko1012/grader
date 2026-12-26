"""Read a late, roster-verified map result for settlement only.

This module never fetches a page, changes a projection or selects a match.
The caller must already have the player ID and an unambiguous series.
"""

SQL = """
SELECT mm.number, ps.k, f.hs, ps.teamid, mp.name, f.source
FROM feed_map_hs f
JOIN match_maps mm ON mm.matchid=f.matchid AND mm.number=f.number AND mm.mapid=f.mapid
JOIN maps mp ON mp.mapid=mm.mapid
JOIN player_stats ps ON ps.matchid=f.matchid AND ps.mapid=f.mapid AND ps.sideid=0
     AND ps.playerid=f.playerid AND ps.teamid=f.teamid AND ps.k=f.k
WHERE f.matchid=%s AND f.playerid=%s AND f.hs BETWEEN 0 AND ps.k AND f.source='cito'
  AND NOT EXISTS (SELECT FROM map_headshots h WHERE h.mapstatsid=mm.mapstatsid AND h.playerid=ps.playerid)
"""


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
    try:
        cur.execute(SQL, (mid, ids[0]))
        data = cur.fetchall()
    except Exception as exc:
        # Rolling upgrades can briefly have the old schema. Keep the missing result pending.
        if getattr(exc, "pgcode", "") not in ("42P01", "42501") or "feed_map_hs" not in str(exc):
            raise
        if not getattr(cur.connection, "autocommit", True):
            cur.connection.rollback()
        return rows
    if not data or len({r[0] for r in data}) != len(data) or len({r[3] for r in data}) != 1:
        return rows
    import hltv
    source = {(n, k, "de_" + hltv._norm(m)): hs for n,k,hs,_,m,feed in data
              if feed == "cito" and type(k) is int and type(hs) is int and 0 <= hs <= k}
    out = []
    for row in rows:
        hs = source.get((row.get("number"), row.get("kills"), row.get("map")))
        if hs is not None and row.get("headshots") is None and not row.get("partial"):
            row = dict(row, headshots=hs, headshot_source="cito")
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
