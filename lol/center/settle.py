"""
Settlement of one LoL player market from the canonical tables, by the platform's own rules (rules.py) - exact scope:

- scope "maps_1_2_3" = the series' games numbered 1, 2 and 3 by the schedule's game order (remakes are not games),
  counting the ones played: a best-of-3 that ends 2-0 settles on games 1 + 2 (owner, 2026-10-17: same as CS2)
- a forfeit inside the scope: Underdog voids (verified); PrizePicks provisional void (unverified)
- the player must have played every game in scope (Underdog, verified); missing from all of them = DNP (both)
- stat = line: push (a void-like tie on both platforms)
- Underdog: the first game more than 36 h after the line's original posted start = void (verified reschedule rule)
- kills / assists / deaths summed over the games; fantasy points = 3K + 2A - D + 0.02 CS (Underdog, verified)

Results are versioned (lol_settlements): a later different result - an upstream stat correction becomes a new
Leaguepedia revision - is a NEW settlement version that supersedes the earlier one; the saved forecast is never touched.
"""
import json
from history_point import ud_esports

from . import rules, store

def scope_games(scope):
    if not scope or not str(scope).startswith("maps_"):
        return None
    try:
        positions = [int(x) for x in str(scope)[5:].split("_")]
        return positions if len(positions) == len(set(positions)) and min(positions) > 0 else None
    except ValueError:
        return None


def _value(stat, rows):
    if stat == "fantasy_points":
        cents = [ud_esports.cents(r["kills"], r["deaths"], r["assists"], r["cs"]) for r in rows]
        return None if not cents or None in cents else sum(cents) / 100
    if stat not in ("kills", "assists", "deaths"):
        return None
    if any(r[stat] is None for r in rows):
        return None
    return sum(r[stat] for r in rows)


LINK_MISMATCH = "forecast team not in the linked series (superseded or wrong series link)"


def _ts(v):
    from datetime import datetime, timezone
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def reschedule_void(platform, original_start, actual_start):
    """Underdog's verified reschedule rule (rules.UNDERDOG['reschedule'], as CS2's platform_rules.reschedule_decision): the
    series' first game started more than RESCHEDULE_VOID_H after the line's ORIGINAL posted start -> the reason (void),
    else None. Unknown starts, other platforms (PrizePicks' LoL rule is in-app only) and an unverified rule: None (the
    settlement is unchanged)."""
    r = rules.rule(platform, "reschedule")
    if platform != "underdog" or not r.get("verified"):
        return None
    o, a = _ts(original_start), _ts(actual_start)
    if o is None or a is None:
        return None
    late_h = (a - o).total_seconds() / 3600
    if late_h > RESCHEDULE_VOID_H:
        return (f"rescheduled: first game started {late_h:.1f} h after the original posted start {o.strftime('%Y-%m-%dT%H:%M:%SZ')} "
                f"(more than {RESCHEDULE_VOID_H} h: void)")
    return None


RESCHEDULE_VOID_H = 36


def settle(con, platform, stat, scope, pid, sid, line, tid=None, original_start=None):
    """-> {status: pending | graded | push | void | dnp | link_mismatch | rule_unverified | unsupported, actual, over_hit,
    games, reasons}. tid (the forecast's team, canonical): a series his team is not in is a wrong / superseded link
    (link_mismatch), never a DNP - 2026-11-09 audit: all 17 recorded DNPs were lines settled on an outdated series link.
    link_mismatch, like dnp and void, is never a hit or a miss. original_start: the line's first posted start (the
    platform's own start time on its first archived event) for the reschedule rule; None = not checked."""
    want = scope_games(scope)
    if stat == "fantasy_points" and (platform != "underdog" or scope not in ud_esports.LOL_SCOPES):
        return {"status": "unsupported", "reasons": ["No verified fantasy formula for this provider and map scope."]}
    if want is None or stat not in ("kills", "assists", "deaths", "fantasy_points"):
        return {"status": "unsupported", "reasons": [f"scope {scope} / stat {stat} not mapped"]}
    s = con.execute("SELECT * FROM c_series WHERE sid = ?", (sid,)).fetchone()
    if not s:
        return {"status": "pending", "reasons": ["series not in the data center"]}
    if stat == "fantasy_points" and not ud_esports.lol_format(scope, s["best_of"]):
        return {"status": "unsupported", "reasons": ["Fantasy map scope does not match the series format."]}
    if s["nullified"]:
        return {"status": "pending", "reasons": ["series nullified in the data center"]}
    if s["status"] != "complete":
        return {"status": "pending", "reasons": ["series not complete"]}
    if tid and not _team_in(con, tid, s):
        return {"status": "link_mismatch", "reasons": [LINK_MISMATCH], "games": []}
    late = reschedule_void(platform, original_start, s["first_game_utc"])
    if late:
        return {"status": "void", "reasons": [late], "rule": "reschedule"}
    games = [dict(g) for g in con.execute("SELECT * FROM c_games WHERE sid = ? ORDER BY game_n", (sid,))]
    # audit-1215 #26: two non-remake games in scope with one number would settle on whichever row came last - left
    # unresolved until the data is corrected. A game with no number elsewhere in the series does not block a line whose
    # games are all present; it does while a wanted game is absent (the unnumbered game could be that one).
    in_scope = [g["game_n"] for g in games if not g["remake"] and g["game_n"] in want]
    if len(in_scope) != len(set(in_scope)):
        return {"status": "pending", "reasons": ["game order invalid in the data (two games with one game number)"]}
    played = {g["game_n"]: g for g in games if not g["remake"] and g["game_n"] in want}
    if any(g["game_n"] is None for g in games if not g["remake"]) and not all(n in played for n in want):
        return {"status": "pending", "reasons": ["game order invalid in the data (a game without a game number)"]}
    reasons, unverified = [], []
    if s["ff"] or any(g["ff"] for g in games if g["game_n"] in want):
        r = rules.rule(platform, "forfeit")
        out = {"status": "void" if r["verified"] else "rule_unverified", "reasons": ["forfeit in scope"], "rule": "forfeit"}
        if not r["verified"]:
            out["alternatives"] = {"void": True}
        return out
    if any(g["remake"] for g in games if g["game_n"] in want):
        unverified.append("remake")
    if any(g["chronobreak"] for g in played.values()):
        reasons.append("chronobreak in scope (stats as recorded after the revert)")
    missing = [n for n in want if n not in played]
    scores = s["score1"], s["score2"]
    needed = s["best_of"] // 2 + 1 if s["best_of"] in (1, 3, 5) else None
    terminal = (needed is not None and all(type(v) is int and v >= 0 for v in scores)
                and max(scores) == needed and min(scores) < needed)
    # An upstream winner alone can mark a series complete while scoreboards
    # are still arriving. A missing game is unplayed only with score proof.
    if (missing or stat == "fantasy_points") and not terminal:
        return {"status": "pending", "reasons": ["waiting for the final series score"]}
    played_count = sum(scores) if terminal else 0
    if terminal and any(n > played_count for n in played):
        return {"status": "pending", "reasons": ["game number conflicts with the final series score"]}
    absent_but_played = [n for n in missing if n <= played_count]
    if absent_but_played:
        return {"status": "pending", "reasons": [f"game(s) {absent_but_played} were played (series {s['score1']}-{s['score2']}) "
                                                 f"but are missing from the data"]}
    if any(store.game_teams_conflict(con, s, g) for g in played.values()):
        return {"status": "pending", "reasons": ["scoreboard teams do not match the series"]}
    # A remake can have the same game number. Grade only the played game's
    # exact player row. A contradictory row is not evidence that someone sat.
    rows = {}
    for n, g in played.items():
        row = con.execute("SELECT * FROM c_player_games WHERE gid = ? AND pid = ?", (g["gid"], pid)).fetchone()
        if row is not None and row["sid"] == sid and row["game_n"] == n:
            if store.player_teams_conflict(con, s, g, row, tid):
                return {"status": "pending", "reasons": [f"player teams conflict with the linked match for map {n}"]}
            rows[n] = dict(row)
        elif row is not None or con.execute("SELECT 1 FROM c_player_games WHERE sid = ? AND game_n = ? AND pid = ?",
                                           (sid, n, pid)).fetchone():
            return {"status": "pending", "reasons": [f"player row is linked to a different game for map {n}"]}
    # audit 43: a game whose scoreboard does not have its 10 player rows yet says nothing about this player - absence (DNP,
    # Underdog void, PrizePicks partial) is read only from complete scoreboards
    unknown = [n for n in played if n not in rows and ((played[n].get("n_players") or 0) < 10
                                                         or "players_incomplete" in (played[n].get("flags") or ""))]
    if unknown:
        return {"status": "pending", "reasons": [f"player rows of game(s) {unknown} are incomplete in the data"]}
    in_games = [n for n in want if n in played and n in rows]
    if not in_games:
        return {"status": "dnp", "reasons": ["player in none of the games in scope"], "games": []}
    absent = [n for n in played if n not in rows]
    if absent:
        r = rules.rule(platform, "player_active")
        if platform == "underdog" and r["verified"]:
            return {"status": "void", "reasons": [f"player missed game(s) {absent} in scope (must play every stated game)"],
                    "games": in_games}
        unverified.append("partial_participation")
    actual = _value(stat, [rows[n] for n in in_games])
    if actual is None:
        return {"status": "pending", "reasons": ["a stat value is missing upstream"], "games": in_games}
    gids = [played[n]["gid"] for n in in_games]
    if missing:
        if not rules.rule(platform, "unplayed_game_in_scope")["verified"]:
            unverified.append("unplayed_game_in_scope")
        reasons.append(f"game(s) {missing} not played (series {s['score1']}-{s['score2']}, best of {s['best_of']}): "
                       f"settled on the games played")
    res = {"actual": actual, "over_hit": int(actual > line), "push": int(actual == line), "games": gids, "game_numbers": in_games}
    if unverified:
        return dict(res, status="rule_unverified", reasons=reasons + [f"unverified rule: {u}" for u in unverified],
                    alternatives={"sum_of_games_played": actual, "void": True})
    return dict(res, status="push" if actual == line else "graded", reasons=reasons)


def _team_in(con, tid, s):
    canon = lambda x: store.canonical_id(con, x) if x else x
    return canon(tid) in {canon(s["team1"]), canon(s["team2"])}


def record(con, unit_key, platform, stat, scope, pid, sid, line, at=None, tid=None, original_start=None):
    """Store the settlement; a different result than the latest version becomes a new version (never an edit)."""
    res = settle(con, platform, stat, scope, pid, sid, line, tid=tid, original_start=original_start)
    if res["status"] == "pending":
        return res
    fp = store.sha({k: res.get(k) for k in ("status", "actual", "over_hit", "push", "games", "alternatives")})
    last = con.execute("SELECT id, version, fingerprint FROM lol_settlements WHERE unit_key = ? ORDER BY version DESC LIMIT 1",
                       (unit_key,)).fetchone()
    if last and last["fingerprint"] == fp:
        return dict(res, version=last["version"], unchanged=True)
    v = (last["version"] + 1) if last else 1
    con.execute("INSERT INTO lol_settlements (unit_key, version, settled_at, platform, sid, pid, stat, scope, line, status, actual, "
                "over_hit, push, games, detail, fingerprint, supersedes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (unit_key, v, at or store.now_iso(), platform, sid, pid, stat, scope, line, res["status"], res.get("actual"),
                 res.get("over_hit"), res.get("push"), json.dumps(res.get("games")), json.dumps(res, default=str), fp,
                 last["id"] if last else None))
    con.commit()
    return dict(res, version=v)
