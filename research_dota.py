"""research-1220 Dota research data (Track A2): the research tabs a Dota row can honestly fill from the history the board
refresh already holds in memory (dota_history.read: one batched read-only DLTV read per refresh, 12 months, at most 600 maps a
player). No database read happens here: every answer is CPU on the snapshot's rows. Availability is the card's own rule
(dota_player_data.available: only games that ended, and were first stored, before the offer's start).

Built: gamelog (per map: hero, role, K/D/A, GPM, XPM, last hits, team / opponent kills, fantasy points), split (sample numbers
on any filter the rows carry), role (role tag, kill share / assist share / participation by the engine's ratio-of-totals rule,
per-hero numbers, role change). Not built for Dota (stated in each answer): split chance (the Dota forecast keeps no
distribution to re-read), series results / win chances / team form (the history rows carry no winner and no prices), defense
and similar (they need a league-wide read the refresh does not make)."""
from datetime import datetime, timezone

import research_core as rc

STATS = ("kills", "deaths", "assists", "kills_assists", "fantasy")
SCOPES = {"".join(map(str, range(i, j + 1))): tuple(range(i, j + 1))
          for i in range(1, 6) for j in range(i, 6)}
MARKETS = tuple(f"{stat}:{scope}" for stat in STATS for scope in SCOPES)
BLOWOUT_KILLS = 15
BLOWOUT_RULE = f"A stomp: a counted map ended {BLOWOUT_KILLS}+ team kills apart."
NOT_STORED = ("result", "won", "winp_lo", "winp_hi", "tier", "env", "rank_lo", "rank_hi", "rounds_lo", "rounds_hi", "no_high")
GAME_FIELDS = ("n", "hero", "role", "kills", "deaths", "assists", "gpm", "xpm", "last_hits", "team_kills", "opp_kills", "fantasy")
NO_DATA = "No player history is shown for this line."


def gate(rec, entry):
    """The card's own gates (workspace_dota.line_doc): SCOUT_DOTA_CARD_DATA on, a scoring format with a confirmed table
    (history_supported) and a DLTV identity for the player. -> None when the line may show history, else the reason."""
    import dota_history
    import workspace_dota
    if (not dota_history.card_data_enabled() or not workspace_dota.history_supported(rec) or not entry
            or not entry.get("id") or not _pd().reference(rec) or not market_of(rec)[2]):
        return NO_DATA
    return None
NO_CHANCE = {"available": False, "reason": "The Dota forecast keeps no distribution that can be re-read on a filtered sample."}


def _pd():
    import dota_player_data as pd
    return pd


def _date(v):
    pd = _pd()
    return pd.iso_date(v)


def rows_of(rec, entry):
    pd = _pd()
    ref = pd.reference(rec)
    if not ref or not entry or not entry.get("id"):
        return []
    cutoff = min(ref, datetime.now(timezone.utc))
    if entry.get("read_at") is not None:
        read = pd.ts(entry["read_at"])
        if not read:
            return []
        cutoff = min(cutoff, read)
    valid, seen, invalid, teams = [], set(), set(), {}
    for row in entry.get("rows", ()):
        if len(row) <= pd.TEAM2_NAME or not row[pd.SERIES] or not pd.available(row, cutoff):
            continue
        sid, n = row[pd.SERIES], row[pd.NUMBER]
        owner, stored = pd.col(row, pd.PLAYER_ID), pd.col(row, pd.SEEN)
        if ((owner is not None and owner != entry["id"]) or (stored is not None and not pd.ts(stored))
                or type(n) is not int or not 1 <= n <= 5):
            continue
        if (sid, n) in seen or teams.setdefault(sid, row[pd.TEAM]) != row[pd.TEAM]:
            invalid.add(sid)
            continue
        seen.add((sid, n))
        valid.append(row)
    return [r for r in valid if r[pd.SERIES] not in invalid]


def build(rec, entry, rows=None):
    """Newest-first series: {"id", "date", "opp", "games": [{n, hero, role, k, d, a, gpm, xpm, lh, team_kills, opp_kills, fp}]}."""
    pd = _pd()
    from dota_history import fantasy_value
    by, order = {}, []
    for r in pd.newest_first(rows_of(rec, entry) if rows is None else rows):
        sid = r[pd.SERIES]
        if sid not in by:
            by[sid] = {"id": sid, "date": _date(r[pd.ENDED]), "opp": pd.opponent(r), "team_id": r[pd.TEAM], "games": {}}
            order.append(sid)
        cents = pd.map_fantasy_cents(r)
        role = pd.col(r, pd.ROLE)
        by[sid]["games"][r[pd.NUMBER]] = {
            "n": r[pd.NUMBER], "hero": r[pd.HERO], "role": pd.ROLE_NAMES.get(role, role), "kills": r[pd.KILLS], "deaths": r[pd.DEATHS],
            "assists": r[pd.ASSISTS], "gpm": r[pd.GPM], "xpm": r[pd.XPM], "last_hits": pd.col(r, pd.LAST_HITS),
            "team_kills": pd.col(r, pd.TEAM_KILLS), "opp_kills": pd.col(r, pd.OPP_KILLS),
            "fantasy": None if cents is None else fantasy_value(cents), "full_board": bool(pd.col(r, pd.FULL_BOARD)),
            "kills_assists": None if r[pd.KILLS] is None or r[pd.ASSISTS] is None else r[pd.KILLS] + r[pd.ASSISTS]}
    out = []
    for sid in order:
        s = by[sid]
        s["games"] = [s["games"][n] for n in sorted(s["games"], key=lambda v: v if isinstance(v, int) else 99)]
        out.append(s)
    return out


def scope_value(games, stat, maps):
    """Series total over exactly these maps, only when every scoped map was played with the stat recorded (the card's rule)."""
    if not maps:
        return None
    g = {x["n"]: x for x in games if type(x.get("n")) is int}
    if len(g) != len(games) or len(set(maps)) != len(maps) or not set(maps) <= set(g):
        return None
    vals = [g[m].get(stat) for m in maps]
    if any(v is None for v in vals):
        return None
    t = sum(vals)
    return round(t, 2) if stat == "fantasy" else t


def market_of(rec):
    pd = _pd()
    import dota_history
    cols = pd.stat_columns(rec["market"].get("stat"))
    stat = "fantasy" if dota_history.is_ud_fantasy(rec) else {(pd.KILLS,): "kills", (pd.ASSISTS,): "assists", (pd.DEATHS,): "deaths",
                                                               (pd.KILLS, pd.ASSISTS): "kills_assists"}.get(cols)
    maps = dota_history.scope_numbers(rec["market"].get("period") or "") or []
    return stat, maps, None if stat is None or not maps else f"{stat}:{''.join(str(m) for m in maps)}"


def series_rows(series, maps, slider=None):
    # Keep the three existing series columns, plus the offer and requested
    # slider. Do not multiply every 600-map response by all possible periods.
    scopes = dict.fromkeys(("1", "12", "123"))
    if maps:
        scopes["".join(map(str, maps))] = None
    if slider:
        scopes[slider.split(":")[1]] = None
    out = []
    for s in series:
        r = dict(s)
        r["values"] = {f"{st}:{d}": scope_value(s["games"], st, SCOPES[d]) for st in STATS for d in scopes}
        counted = [g for g in s["games"] if g["n"] in maps]
        r["maps_played"] = len(s["games"])
        r["maps_counted"] = len(counted)
        r["counted_maps"] = [g["hero"] for g in counted if g.get("hero")]
        r["blowout"] = any(g["team_kills"] is not None and g["opp_kills"] is not None and abs(g["team_kills"] - g["opp_kills"]) >= BLOWOUT_KILLS
                           for g in counted if g.get("full_board"))
        r.update(result=None, win_p=None, opp_rank=None, tier=None, env=None, bo=None, high_round=None, rounds=None)
        out.append(r)
    return out


def gamelog(rec, entry):
    stat, maps, market = market_of(rec)
    rows = series_rows(build(rec, entry), maps)
    doc = {"sport": "dota", "source": "DLTV (the board refresh's own read)", "market": market, "line": rc.num(rec["offer"].get("line")),
           "game_fields": list(GAME_FIELDS), "rules": {"blowout": BLOWOUT_RULE,
                                                       "fantasy": "Underdog fantasy: kills 3, assists 2, deaths -1, last hits 0.02.",
                                                       "available": "Only games that ended, and were first stored, before the offer's start."},
           "coverage": {"series": len(rows), "with_price": 0, "with_rank": 0, "with_tier": 0, "with_result": 0},
           "not_available": ["result", "win_p", "opp_rank", "tier", "env", "bo", "high_round"],
           "series": [{"id": r["id"], "date": r["date"], "opp": r["opp"], "maps_played": r["maps_played"], "blowout": r["blowout"],
                       "values": {k: v for k, v in r["values"].items() if v is not None},
                       "games": [[g[f] for f in GAME_FIELDS] for g in r["games"]]} for r in rows]}
    return rc.budget(doc)


def split(rec, entry, q):
    stat, maps, market = market_of(rec)
    f = rc.parse_filters(q, MARKETS)
    slider = f.get("stat") or market
    rows = series_rows(build(rec, entry), maps, slider)
    for k in NOT_STORED:
        f.pop(k, None)
    kept = rc.apply_filters(rows, f, market)
    line = rc.num(q.get("line")) if rc.num(q.get("line")) is not None else rc.num(rec["offer"].get("line"))
    out = rc.split_summary(rows, kept, slider, line if slider == market else rc.num(q.get("line")),
                           maps_of=lambda r: len(SCOPES[slider.split(":")[1]]))
    out.update(sport="dota", market=market, slider_market=f.get("stat") or market, filters=dict(f), split_chance=NO_CHANCE,
               not_available=list(NOT_STORED), notes={"map": "a hero played on a counted map"})
    return out


def role(rec, entry):
    pd = _pd()
    stat, maps, market = market_of(rec)
    rows = rows_of(rec, entry)
    series = build(rec, entry, rows)
    games = [g for s in series for g in s["games"]]
    roles = {}
    for g in games:
        if g.get("role"):
            roles[g["role"]] = roles.get(g["role"], 0) + 1
    main = max(roles.items(), key=lambda kv: kv[1])[0] if roles else None
    recent = [g.get("role") for s in series[:3] for g in s["games"] if g.get("role")]
    heroes = {}
    for g in games:
        v = g.get(stat) if stat else None
        if not g.get("hero") or v is None:
            continue
        e = heroes.setdefault(g["hero"], {"games": 0, "total": 0.0})
        e["games"] += 1
        e["total"] += v
    k = sum(g["kills"] for g in games if g["kills"] is not None and g["deaths"] is not None)
    d = sum(g["deaths"] for g in games if g["kills"] is not None and g["deaths"] is not None)
    complete = [g for g in games if all(g[col] is not None for col in ("kills", "deaths", "assists"))]
    ka = sum(g["kills"] + g["assists"] for g in complete)
    deaths = sum(g["deaths"] for g in complete)
    gp = [g["gpm"] for g in games if g.get("gpm") is not None]
    try:
        sh = pd.shares(rows)
    except Exception:                                  # noqa: BLE001 - shares need the engine's helper: absent, never zero
        sh = None
    return {"sport": "dota", "market": market, "games": len(games), "series": len(series), "role": main, "roles": roles,
            "role_change": bool(recent and main and any(r != main for r in recent)), "shares": sh,
            "kda": round(ka / deaths, 2) if deaths else None, "kd": round(k / d, 2) if d else None,
            "gpm": round(sum(gp) / len(gp)) if gp else None,
            "heroes": sorted(({"hero": h, "games": e["games"], "avg": round(e["total"] / e["games"], 1)} for h, e in heroes.items()),
                             key=lambda e: (-e["games"], str(e["hero"])))[:15],
            "not_available": {"spot": "History rows carry no teammates' lines.", "finish": "History rows carry no teammates' lines.",
                              "wins_losses": "History rows carry no series result.", "if_win_lose": "No stored win chance."}}


UNAVAILABLE = {
    "defense": "Dota defense needs a league-wide DLTV read the board refresh does not make.",
    "form": "Dota history rows carry no series results.",
    "similar": "Dota defense / similar need a league-wide DLTV read the board refresh does not make.",
    "odds": "No Dota match prices are stored.",
    "matchup": "No Dota match prices are stored.",
    "maps": "Dota has no map pool; the hero pool is on the Role tab.",
}
