"""cfb-role-1: college football passing and rushing chances from the games a player started. No network request.

ns-base-3 averages every game with an attempt, so a quarterback who took over in November is forecast from his bench games.
Luke Moga, Dec 22 2026: 17, 9, 8, 4 and 2 attempts off the bench, then 40, 26 and 44 as the starter. ns-base-3 projected 18.7
against a 34.5 line and printed Under 96%. Here the projection is 32.3.

  start         he led his team in pass attempts with START_SHARE or more of them. ESPN's college box score has no starter flag.
  pass_att      average of his starts, recent ones counting more, plus PASS k games at his team's own starter average.
  pass_cmp, _td, _int   his rate per attempt (as ns-base-3) times that number of attempts.
  rush_att      average of his games, recent ones counting far more; a quarterback's rushing counts his starts.
  PULL          the shown chance is pulled toward 50% (its log-odds times PULL), so the further a line sits from his own number,
                the more points it gives back.

Evidence (cs2_scout_ops/logs/ungate_1222: cfb_role_fit*.txt, cfb_final.txt). Settings chosen on games before Nov 1:
  starters, Nov 1 - Dec 6, 454 games: pass attempts missed by 6.4 instead of 7.5; ns-base-3 was 4.6 too low on average.
  rushers, same weeks, 1,230 games: missed by 4.1 instead of 4.2.
  PULL was fitted on 3,271 settled college basketball and hockey lines of the same baseline. On 100 settled college football lines
  (9 games, Dec 15-19), used for neither: log loss 0.950 -> 0.726, better by 0.224 [0.106, 0.372]. Lines printed at 80%+ had
  won 2 of 13; none is printed that high now. Sides won 27 -> 30 of 74 props: too few to call the picks better.

SPORTS_CFB_ROLE=0 shows ns-base-3 again. The receipt keeps ns-base-3's own numbers (forecast.base); cfb-role-shown.db keeps the
first chance shown for each forecast and line.
"""
from __future__ import annotations

import json
import math
import os
import time
from datetime import timedelta
from pathlib import Path

# The forecaster (sports/new_sports/forecast.py) is loaded inside the functions that build a snapshot: member pages import this
# module for on() and serves() and must not load it.


VERSION = "cfb-role-1"
STATS = frozenset({"pass_att", "pass_cmp", "pass_td", "pass_int", "rush_att"})
START_SHARE = 0.75
PASS = {"half": 12.0, "k": 2.0, "team_half": 4.0, "team_k": 5.0, "disp": 2.22}
RUSH = {"half": 1.5, "k": 0.5, "disp": 2.83}
QB_STARTS = 3                      # a quarterback's rushing counts only his starts once he has this many
RATE_K, RATE_GAMES = 60.0, 20      # as ns-base-3
DRAWS = 12                         # equal-chance attempt counts a per-attempt stat is spread over
PULL = 0.46
MIN_GAMES = 5                      # as ns-base-3
KNOWN_AFTER = timedelta(hours=12)  # a game counts 12 h after its start
DAYS = 400

TABLE_FILE = "cfb-role.json"
TABLE_TTL_S, TABLE_MAX_S = 1800, 24 * 3600
SHOWN_DB = "cfb-role-shown.db"
MAX_SECONDS = 6.0
_SQL = ("SELECT event, player, start, team, att, cmp, td, picks FROM (SELECT event, player, start, "
        "json_extract(payload,'$.team') AS team, json_extract(payload,'$.stats.pass_att') AS att, "
        "json_extract(payload,'$.stats.pass_cmp') AS cmp, json_extract(payload,'$.stats.pass_td') AS td, "
        "json_extract(payload,'$.stats.pass_int') AS picks, "
        "ROW_NUMBER() OVER (PARTITION BY event, player ORDER BY observed DESC, rowid DESC) AS rn FROM observations "
        "WHERE sport='cfb' AND scope='full_game' AND start>=? AND start<=? AND observed<=?) WHERE rn=1 AND att>0")


def on(env=None):
    return ((os.environ if env is None else env).get("SPORTS_CFB_ROLE") or "").strip() == "1"


def serves(sport, stat, f):
    """True for a row whose shown chance is this model's."""
    return sport == "cfb" and stat in STATS and (f or {}).get("shown_model") == VERSION


def table(passes):
    """(event, player, start, team, attempts, completions, touchdowns, interceptions) rows ->
    games {event|team: [attempts, leading passer]}, teams {team: [each starter's attempts, newest first]}, league numbers."""
    sides = {}
    for ev, pl, start, team, *n in passes:
        sides.setdefault((ev, str(team)), []).append((n[0], pl, start))
    games, teams = {}, {}
    for (ev, team), xs in sides.items():
        top = max(xs, key=lambda x: (x[0], x[1]))
        games[f"{ev}|{team}"] = [sum(x[0] for x in xs), top[1]]
        teams.setdefault(team, []).append((top[2], top[0]))
    if not games:
        return None
    leads = [a for xs in teams.values() for _, a in xs]
    att = sum(r[4] for r in passes)
    return {"version": VERSION, "games": games,
            "teams": {t: [a for _, a in sorted(xs, reverse=True)] for t, xs in teams.items()},
            "lead": sum(leads) / len(leads),
            "rates": {s: sum(r[i] or 0 for r in passes) / att for i, s in ((5, "pass_cmp"), (6, "pass_td"), (7, "pass_int"))}}


def _mean(values, half, k, prior):
    """Weighted average of `values` (newest first, the weight halving every `half` games) with `k` games at `prior`."""
    w = [0.5 ** (i / half) for i in range(len(values))]
    return (sum(a * b for a, b in zip(w, values)) + k * prior) / (sum(w) + k)


def project(stat, history, tab):
    """-> {"mean", "pmf", "games", "starts"} or None. `history`: the player's own finished games, any order."""
    from . import forecast as base
    rows = sorted((r for r in history if base.scope_ok("cfb", r)), key=lambda r: base.instant(r["start"]), reverse=True)
    num = lambda r, k: base.number((r.get("stats") or {}).get(k))
    thrown = [r for r in rows if (num(r, "pass_att") or 0) > 0]

    def started(r):
        total, lead = tab["games"].get(f"{r['event_id']}|{r.get('team')}") or (0, None)
        return total > 0 and lead == r["player_id"] and num(r, "pass_att") >= START_SHARE * total

    starts = [r for r in thrown if started(r)]
    if stat == "rush_att":
        ran = [r for r in rows if (num(r, "rush_att") or 0) > 0]
        if len(ran) < MIN_GAMES:
            return None
        ids = {r["event_id"] for r in starts}
        led = [r for r in ran if r["event_id"] in ids]
        used = led if 2 * len(thrown) >= len(rows) and len(led) >= QB_STARTS else ran
        y = [num(r, "rush_att") for r in used]
        mean = _mean(y, RUSH["half"], RUSH["k"], sum(y) / len(y))
        return {"mean": mean, "pmf": base.per_unit_pmf("count", mean, [1.0], RUSH["disp"]), "games": len(used), "starts": len(led)}
    if len(thrown) < MIN_GAMES:
        return None
    team = _mean(tab["teams"].get(str(thrown[0].get("team"))) or [], PASS["team_half"], PASS["team_k"], tab["lead"])
    att = _mean([num(r, "pass_att") for r in starts], PASS["half"], PASS["k"], team)
    spread = base.per_unit_pmf("count", att, [1.0], PASS["disp"])
    if stat == "pass_att":
        return {"mean": att, "pmf": spread, "games": len(thrown), "starts": len(starts)}
    kept = [r for r in thrown if num(r, stat) is not None][:RATE_GAMES]
    if len(kept) < MIN_GAMES:
        return None
    rate = ((sum(num(r, stat) for r in kept) + RATE_K * tab["rates"][stat])
            / (sum(num(r, "pass_att") for r in kept) + RATE_K))
    draws, total, n = [], 0.0, 0
    for i in range(DRAWS):
        while total + spread[n] < (i + 0.5) / DRAWS and n < len(spread) - 1:
            total += spread[n]
            n += 1
        draws.append(max(1.0, float(n)))
    return {"mean": att * rate, "pmf": base.per_unit_pmf("binomial", min(rate, 1.0), draws, 1.0), "games": len(thrown),
            "starts": len(starts)}


def shown(pmf, line):
    """The chances at the line with the pull toward 50%; the push chance is unchanged."""
    from . import forecast as base
    c = base.at_line(pmf, line)
    left = c["over"] + c["under"]
    if left <= 0:
        return None
    p = min(max(c["over"] / left, 1e-6), 1 - 1e-6)
    p = 1 / (1 + math.exp(-PULL * math.log(p / (1 - p))))
    return {"over": p * left, "under": (1 - p) * left, "push": c["push"]}


def _table(folder, now, until, counts):
    """The table beside the store, read again every TABLE_TTL_S; a read that fails keeps the last one for a day."""
    from . import forecast as base
    from . import source_archive
    path, old = folder / TABLE_FILE, None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        age = (now - base.instant(doc["built_at"])).total_seconds()
        if doc.get("version") == VERSION and 0 <= age <= TABLE_MAX_S:
            old = doc
            if age <= TABLE_TTL_S:
                return doc
    except (OSError, ValueError, KeyError, TypeError):
        pass
    since = (now - timedelta(days=DAYS)).isoformat()
    try:
        with source_archive.view(folder / "history.db", "history", "sport=? AND start>=?", ("cfb", since), start_from=since) as con:
            con.set_progress_handler(lambda: 1 if time.monotonic() > until else 0, 20000)
            try:
                doc = table(con.execute(_SQL, (since, (now - KNOWN_AFTER).isoformat(), now.isoformat())).fetchall())
            finally:
                con.set_progress_handler(None, 0)
    except Exception as exc:                            # noqa: BLE001 - the last table, or ns-base-3's rows, stand
        counts["cfb_role_table"] = type(exc).__name__
        return old
    if doc is None:
        return old
    doc["built_at"] = now.isoformat()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)
    return doc


def attach(root, doc, now, env=None, room=10 ** 9, seconds=60.0):
    """Background only (member.build). Replaces the shown chance, projection and letter of the rows it covers; a row it cannot
    forecast keeps ns-base-3's. Letters stay at 0 units: a release judged on ns-base-3's chances says nothing about these."""
    from . import forecast as base
    from . import member, mlbwnba, store
    counts = doc.setdefault("counts", {})
    want = [r for r in doc.get("rows") or [] if r.get("forecast") and r["offer"].get("stat") in STATS
            and r["offer"].get("scope") == "full_game" and r["offer"].get("variant") == "standard"]
    if doc.get("sport") != "cfb" or not on(env) or not want:
        return 0
    folder = Path(root) / "cfb"
    until = time.monotonic() + min(MAX_SECONDS, max(0.0, seconds))
    tab = _table(folder, now, until, counts)
    if tab is None:
        return 0
    at, known, done, record = now.isoformat(), {}, 0, []
    with store.history_batch() as read:
        for row in want:
            if time.monotonic() > until or room < 512:
                counts["cfb_role_limited"] = 1
                break
            f, o, pid = row["forecast"], row["offer"], row["identity"]["player_id"]
            if pid not in known:
                known[pid] = [g for g in read(folder / "history.db", "cfb", pid, 200, as_of=at)
                              if base.instant(g["start"]) + KNOWN_AFTER <= now and not (g.get("context") or {}).get("did_not_play")]
            pr = project(o["stat"], known[pid], tab)
            ch = pr and shown(pr["pmf"], float(o["line"]))
            if not ch:
                counts["cfb_role_kept_base"] = counts.get("cfb_role_kept_base", 0) + 1
                continue
            new = dict(f, p_over=ch["over"], p_under=ch["under"], p_push=ch["push"], projection=round(pr["mean"], 4),
                       sample=pr["games"], shown_model=VERSION, starts=pr["starts"],
                       base={k: f.get(k) for k in ("p_over", "p_under", "p_push", "projection", "sample")})
            used = [{"event_id": i, "used_for": ["rate"]} for i in range(pr["games"])]
            pol = member._policy("cfb", o, {"outcome_probs": ch, "projection": new["projection"], "inputs": used,
                                            "shown_model": VERSION, "version": f["version"],
                                            "artifact_sha256": f["artifact_sha256"]}, env)
            if pol is None:
                continue
            cost = len(member._canon([new, pol])) - len(member._canon([f, row["policy"]]))
            if cost > room:
                counts["cfb_role_limited"] = 1
                break
            room -= max(0, cost)
            row["forecast"], row["policy"] = new, pol
            done += 1
            record.append((f["id"], str(o.get("revision") or ""), str(o["offer_id"]), o["platform"], o["stat"], float(o["line"]),
                           ch["over"], ch["under"], ch["push"], new["projection"], f.get("p_over"), f.get("p_under"), at))
    counts["cfb_role"] = done
    try:
        if record:
            counts["cfb_role_new"] = mlbwnba.record_shown(folder, record, SHOWN_DB, VERSION)
    except Exception as exc:                            # noqa: BLE001 - bookkeeping never blocks the board
        counts["cfb_role_record"] = type(exc).__name__
    return done
