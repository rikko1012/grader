"""Verified Underdog LoL fantasy history and results for the exact offered maps.

The LoL worker records the quote and canonical link independently of its count
model. These rows use the same complete series for history and for receipts.
"""
from collections import defaultdict
from datetime import datetime, timezone
from math import isfinite

import esports_stale
from history_point import estimate, ud_esports


def _instant(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else None
    except (TypeError, ValueError):
        return None


def candidate(srv, r, key, board, now):
    terms, link = r.get("ud_fantasy") or {}, r.get("link") or {}
    if not isinstance(terms, dict) or not isinstance(link, dict):
        return None
    start, posted = _instant(r.get("series_start")), _instant(terms.get("posted"))
    scope = ud_esports.lol_scope(r.get("scope"), r.get("stat_label"))
    if (r.get("platform") != "underdog" or r.get("stat") != ud_esports.LOL
            or r.get("sport") not in (None, "lol") or not isinstance(r.get("sides"), dict)
            or not ud_esports.lol_format(scope, r.get("best_of"))
            or r.get("market_type") != "single" or r.get("odds_type") != "balanced"
            or r.get("forecast") or r.get("hold") or link.get("status") != "matched"
            or not all((link.get("sid"), link.get("pid"), terms.get("tid"), r.get("line_id"), r.get("player")))
            or not start or not posted or min(start, posted).timestamp() <= now
            or type(r.get("line")) not in (int, float) or not isfinite(r["line"])
            or not esports_stale.lol_row_fresh(r.get("quote_checked_at"), board, now)):
        return None
    if any(not isinstance(r["sides"].get(k, {}), dict) for k in ("higher", "lower")):
        return None
    sides = srv._lol_sides("underdog", r["sides"])
    if not any(side["offered"] for side in sides):
        return None
    row = dict(key=key, platform="underdog", platform_label="Underdog", player=r["player"],
               team=r.get("team"), role=r.get("role"), opponent=r.get("opponent"),
               event=r.get("competition"), best_of=r["best_of"], start=min(start, posted).isoformat(),
               stat=ud_esports.LOL, stat_name="Fantasy points", scope=r["scope"], fantasy_scope=scope,
               line_type="Standard", line=r["line"], sides=sides, line_checked=r["quote_checked_at"],
               line_seen=r.get("quote_seen_at"), one_sided=srv.lol_one_sided_label("underdog", r["sides"]))
    if getattr(srv, "PP_OPEN_LINK", False):
        import pplink
        row["ud_app_link"] = pplink.ud_link(r.get("ud_over_under_id"), r.get("ud_match_id"), r.get("ud_match_type"))
    return row


_SELECT = """
    SELECT s.sid, s.status, s.best_of, s.team1, s.team2, s.score1, s.score2, s.ff, s.nullified,
           s.first_game_utc, g.gid, g.game_n, g.start_utc, g.remake, g.ff AS game_ff, g.n_players, g.flags,
           p.pid, p.tid, p.opp_tid, p.kills, p.deaths, p.assists, p.cs, p.champion,
           p.sid AS player_sid, p.game_n AS player_slot, {participants},
           CASE WHEN p.pid IS NULL THEN EXISTS (
               SELECT 1 FROM c_player_games other
               WHERE other.sid=s.sid AND other.game_n=g.game_n AND other.pid=?1
           ) ELSE 0 END AS wrong_game
    FROM c_series s JOIN c_games g ON g.sid=s.sid
    LEFT JOIN c_player_games p ON p.gid=g.gid AND p.pid=?1
"""


def _select(con):
    # Some read-only archives predate the per-game team columns.
    cols = {r[1] for r in con.execute("PRAGMA table_info(c_games)")}
    teams = "g.team1 AS blue, g.team2 AS red" if {"team1", "team2"} <= cols else "NULL AS blue, NULL AS red"
    return _SELECT.format(participants=teams)


def _game_rows(con, sql, args, canonical):
    ids = {}
    for r in con.execute(sql, args):
        if canonical:
            r = dict(r)
            for k in ("team1", "team2", "tid", "opp_tid", "blue", "red"):
                if r[k]:
                    if r[k] not in ids:
                        ids[r[k]] = canonical(con, r[k])
                    r[k] = ids[r[k]]
        yield r


def _read(rows, goal, team=None, posted=None, *, scope="maps_1_2_3"):
    """A 2–0 best-of-three has two games. No missing played map may count as zero."""
    if not rows or not ud_esports.lol_format(scope, goal):
        return None
    s = rows[0]
    if s["status"] != "complete" or s["nullified"] or not ud_esports.lol_format(scope, s["best_of"]):
        return None
    if team and (s["best_of"] != goal or team not in (s["team1"], s["team2"])):
        return None
    started = _instant(s["first_game_utc"])
    if not started:
        return None
    if posted and (started - posted).total_seconds() > 36 * 3600:
        return "void"
    if s["ff"] or any(r["game_ff"] for r in rows):
        return "void"
    scores = s["score1"], s["score2"]
    needed = s["best_of"] // 2 + 1
    if (not all(type(v) is int and 0 <= v <= needed for v in scores)
            or max(scores) != needed or min(scores) >= needed):
        return None
    n = ud_esports.LOL_SCOPES[scope].count
    if n == 3 and goal == s["best_of"] == 3 and sum(scores) == 2:
        n = 2  # Only a completed BO3 sweep can end the three-map offer early.
    if sum(scores) < n:
        return None
    if [r["game_n"] for r in rows] != list(range(1, n + 1)):
        return None
    if any(r["remake"] or r["n_players"] != 10 or "players_incomplete" in (r["flags"] or "") for r in rows):
        return None
    # A conflicting source link cannot prove that this player missed a map.
    expected = {s["team1"], s["team2"]}
    if any(r["wrong_game"] or (r["pid"] and (r["player_sid"] != s["sid"] or r["player_slot"] != r["game_n"]))
           or (r["blue"] and r["red"] and {r["blue"], r["red"]} != expected) for r in rows):
        return None
    named = {(r["tid"], r["opp_tid"]) for r in rows if r["pid"]}
    if (len(expected) != 2 or not all(expected) or len(named) > 1
            or any({own, opp} != expected or (team and team != own) for own, opp in named)):
        return None
    if any(not r["pid"] for r in rows):
        return "void"
    cents = [ud_esports.cents(r["kills"], r["deaths"], r["assists"], r["cs"]) for r in rows]
    if None in cents:
        return None
    return dict(value=sum(cents) / 100, values=[v / 100 for v in cents],
                date=started.date().isoformat(), maps=[f"Game {i}" for i in range(1, n + 1)])


def history(con, pid, sid, target, before, team_name, *, scope="maps_1_2_3", canonical=None):
    """Only finals from the previous player appearances. Keep source IDs private."""
    if not ud_esports.lol_format(scope, target):
        return [], None
    count = ud_esports.LOL_SCOPES[scope].count
    sql = _select(con) + """ WHERE s.status='complete' AND s.sid IN (
        SELECT sid FROM c_player_games WHERE pid=? AND sid<>? AND start_utc>=?
        ORDER BY start_utc DESC LIMIT 90
    ) AND (g.game_n BETWEEN 1 AND ? OR g.game_n IS NULL) ORDER BY s.first_game_utc DESC, g.game_n"""
    groups = defaultdict(list)
    since = datetime.fromtimestamp(before - 400 * 86400, timezone.utc).date().isoformat()
    for r in _game_rows(con, sql, (pid, pid, sid, since, count), canonical):
        groups[r["sid"]].append(r)
    values, samples = [], []
    for event, rows in groups.items():
        game = _read(rows, target, scope=scope)
        if not isinstance(game, dict):
            continue
        first = rows[0]
        times = [_instant(r["start_utc"]) for r in rows]
        if _instant(first["first_game_utc"]).timestamp() >= before or any(not t or t.timestamp() >= before for t in times):
            continue
        game["opponent"] = team_name(first["opp_tid"])
        values.append(game)
        samples.append((event, first["first_game_utc"], game["value"]))
        if len(samples) == 20:
            break
    cutoff = datetime.fromtimestamp(before, timezone.utc).isoformat()
    return values, estimate(samples, sid, before=cutoff)


def result(con, watch, canonical, fingerprint):
    import every_track
    ref = watch.get("ref") or {}
    if (not ud_esports.valid(ref, "lol") or ref.get("side") not in ("over", "under")
            or watch.get("settle_key") != every_track.box_key(ref)):
        return None
    sid, pid = ud_esports.ids(ref)
    posted = _instant(ref.get("posted"))
    if not posted:
        return None
    count = ud_esports.LOL_SCOPES[ref["scope"]].count
    sql = _select(con) + " WHERE s.sid=? AND (g.game_n BETWEEN 1 AND ? OR g.game_n IS NULL) ORDER BY g.game_n"
    rows = list(_game_rows(con, sql, (canonical(con, pid), sid, count), canonical))
    game = _read(rows, ref["best_of"], canonical(con, ref["team"]), posted, scope=ref["scope"])
    if not game:
        return None
    value = None if game == "void" else game["value"]
    # Underdog Pick'em voids ties. https://help.underdogsports.com/en/articles/8974260-tied-or-voided-picks
    result = "void" if value is None or value == ref["line"] else every_track.leg_result(value, ref["side"], ref["line"])
    return dict(result=result, actual=None if result == "void" else value, source="LoL final games",
                final=True, settled_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                mark=fingerprint("lol-fantasy", result, value))
