"""research-1220 NBA / NFL research data (Track A2): gamelog and split sample numbers from the player's history file the card
already reads (workspace_sports._player: one shared, cached read per player across members - the same cache key as the card,
so a research tab costs no extra sports-service read when the card was opened). The member app never imports sports
(sports/tests/test_sports_isolation.py): this module only shapes the file's JSON.

The file holds the board build's newest games (at most workspace_sports.SPLIT_GAMES = 82): date, opponent, home / away, season
type, played, every stat's value and the opportunity parts (minutes, targets, rush / pass attempts). It carries no game result,
no win chance, no opponent rank and no distribution that can be re-read on a filtered sample, so those blocks say so."""
import research_core as rc
from game_day import game_day

NOT_STORED = ("result", "won", "winp_lo", "winp_hi", "tier", "env", "rank_lo", "rank_hi", "rounds_lo", "rounds_hi", "no_high",
              "no_blowout", "bo", "played", "map")
NO_CHANCE = {"available": False, "reason": "Split chance is built for CS2 and LoL only."}
PARTS = ("min", "targets", "rush_att", "pass_att")
EXTRA_KEYS = ("home", "season_type", "min_lo", "min_hi")      # the sports split's own parameters beside research_core's


def rows_of(hist):
    """Newest-first played games: {"id", "date", "opp", "home", "season", "season_type", "values", "parts"}."""
    out = []
    for i, g in enumerate((hist or {}).get("games") or ()):
        if not g.get("played"):
            continue
        vals = {k: v for k, v in (g.get("values") or {}).items() if rc.num(v) is not None}
        out.append({"id": f"{str(g.get('start_utc') or '')[:10]}:{g.get('opp_id') or g.get('opponent') or i}",
                    "date": game_day(g.get("start_utc"), "nba") or None, "opp": g.get("opponent") or None, "opp_id": g.get("opp_id"),
                    "home": g.get("home"), "season": g.get("season"), "season_type": g.get("season_type"), "values": vals,
                    "parts": {k: v for k, v in (g.get("parts") or {}).items() if k in PARTS and v is not None},
                    "maps_counted": 1, "minutes": rc.num((g.get("parts") or {}).get("min"))})
    return out


def gamelog(x, hist, league):
    rows = rows_of(hist)
    stat = x.get("st")
    full = x.get("scope") == "full_game"
    doc = {"sport": league, "source": "Grader sports history (ESPN game logs)", "market": stat,
           "line": rc.num(x.get("l")) if full else None,           # full-game values are never set against a period line
           "scope": x.get("scope"), "coverage": {"games": len(rows), "with_value": sum(1 for r in rows if stat in r["values"]),
                                                 "with_price": 0, "with_rank": 0, "with_result": 0},
           "not_available": ["result", "win_p", "opp_rank", "blowout"],
           "note": None if full else "Values are full-game; this line's period is not in the saved history.",
           "series": [{k: r[k] for k in ("id", "date", "opp", "home", "season", "season_type", "values", "parts")} for r in rows]}
    return rc.budget(doc)


PERIOD_SPLIT = "The saved history holds full-game values only; a split for this line's period is not available."


def split(x, hist, q, league):
    if x.get("scope") != "full_game":            # the card refuses history for period lines too (workspace_sports series_of)
        return {"sport": league, "market": x.get("st"), "available": False, "reason": PERIOD_SPLIT, "split_chance": NO_CHANCE}
    rows = rows_of(hist)
    stat = x.get("st")
    markets = tuple(sorted({k for r in rows for k in r["values"]}))
    f = rc.parse_filters(q, markets)
    for k in NOT_STORED:
        f.pop(k, None)
    home = str(q.get("home") or "").strip().lower()
    if home in ("home", "away"):
        f["home"] = home
    st_ = str(q.get("season_type") or "").strip().lower()
    if st_ and st_.replace("_", "").isalpha() and len(st_) <= 20:
        f["season_type"] = st_
    mlo, mhi = rc.num(q.get("min_lo")), rc.num(q.get("min_hi"))
    if mlo is not None:
        f["min_lo"] = mlo
    if mhi is not None:
        f["min_hi"] = mhi
    kept = rc.apply_filters(rows, {k: v for k, v in f.items() if k not in ("home", "season_type", "min_lo", "min_hi", "last")}, stat)
    if "home" in f:
        kept = [r for r in kept if r.get("home") is (f["home"] == "home")]
    if "season_type" in f:
        kept = [r for r in kept if str(r.get("season_type") or "").lower() == f["season_type"]]
    if "min_lo" in f or "min_hi" in f:
        kept = [r for r in kept if rc._in(r.get("minutes"), f.get("min_lo"), f.get("min_hi"))]
    n = rc.LASTS.get(f.get("last") or "all")
    kept = kept[:n] if n else kept
    line = rc.num(q.get("line")) if rc.num(q.get("line")) is not None else rc.num(x.get("l"))
    out = rc.split_summary(rows, kept, f.get("stat") or stat, line)
    out.update(sport=league, market=stat, slider_market=f.get("stat") or stat, filters=dict(f), split_chance=NO_CHANCE,
               not_available=list(NOT_STORED), extra_filters={"home": "home | away", "season_type": "as stored (regular, post...)",
                                                              "min_lo/min_hi": "minutes played"})
    out["thin"] = out["n"] < rc.MIN_SPLIT_MAPS
    return out


UNAVAILABLE = {
    "role": "Sports role and usage are on the player card (sports_card).",
    "defense": "Sports defense rankings are on the sports board (opponent factors); not rebuilt here.",
    "form": "The saved history carries no team results.",
    "similar": "Needs a league-wide read the sports service does not offer.",
    "odds": "The saved history carries no match prices.",
    "matchup": "Team odds are on the card (team odds); no exact-score prices are stored.",
    "maps": "Not a map sport.",
}
