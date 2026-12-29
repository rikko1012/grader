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
import re
import time
from datetime import timedelta
from pathlib import Path

# The forecaster (sports/new_sports/forecast.py) is loaded inside the functions that build a snapshot: member pages import this
# module for on() and serves() and must not load it.


VERSION = "cfb-role-1"
CDF_VERSION = "cfb-role-cdf-1"
CDF_SHOWN_DB = "cfb-role-cdf-shown.db"
STATS = frozenset({"pass_att", "pass_cmp", "pass_td", "pass_int", "rush_att"})
START_SHARE = 0.75
PASS = {"half": 12.0, "k": 2.0, "team_half": 4.0, "team_k": 5.0, "disp": 2.22}
RUSH = {"half": 1.5, "k": 0.5, "disp": 2.83}
QB_STARTS = 3                      # a quarterback's rushing counts only his starts once he has this many
RATE_K, RATE_GAMES = 60.0, 20      # as ns-base-3
# every team game Aug 29 - Dec 6 2026 (1,802): attempts by the leading passer, and results per attempt
LEAGUE = {"lead": 27.46, "rates": {"pass_cmp": 0.6189, "pass_td": 0.0508, "pass_int": 0.0241}}
DRAWS = 12                         # equal-chance attempt counts a per-attempt stat is spread over
PULL = 0.46
MIN_GAMES = 5                      # as ns-base-3
KNOWN_AFTER = timedelta(hours=12)  # a game counts 12 h after its start
DAYS = 400

TABLE_FILE = "cfb-role.json"
TABLE_TTL_S = 1800
SHOWN_DB = "cfb-role-shown.db"
MAX_SECONDS = 6.0
LAST_S = 24 * 3600                 # a build that runs out of time shows a row's last numbers, not ns-base-3's
REREAD_DAYS, TEAM_TTL_S = 10, 6 * 3600     # a box score can be corrected for a while; a team's list of games grows weekly
CHUNK = 40
_SQL = ("SELECT event, player, team, att FROM (SELECT event, player, json_extract(payload,'$.team') AS team, "
        "json_extract(payload,'$.stats.pass_att') AS att, "
        "ROW_NUMBER() OVER (PARTITION BY event, player ORDER BY observed DESC, rowid DESC) AS rn FROM observations "
        "WHERE sport='cfb' AND scope='full_game' AND observed<=? AND event IN ({}){}) WHERE rn=1 AND att>0")


def on(env=None):
    return ((os.environ if env is None else env).get("SPORTS_CFB_ROLE") or "").strip() == "1"


def serves(sport, stat, f):
    """True for a row whose shown chance is this model's."""
    return sport == "cfb" and stat in STATS and (f or {}).get("shown_model") in (VERSION, CDF_VERSION)


def table(passes):
    """(event, player, start, team, attempts) rows -> games {event|team: [attempts, leading passer]} and
    teams {team: [each starter's attempts, newest first]}."""
    sides = {}
    for ev, pl, start, team, att in passes:
        # SQLite compares JSON text above all numeric values. In particular
        # att > 0 alone can admit "0", missing markers and digit strings.
        if isinstance(att, str) and re.fullmatch(r"[0-9]{1,3}(?:\.0+)?", att):
            att = float(att)
        if type(att) not in (float, int) or not math.isfinite(att) or att < 0 or att != int(att):
            raise ValueError("invalid passing attempts")
        if att:
            sides.setdefault((ev, str(team)), []).append((att, pl, start))
    games, teams = {}, {}
    for (ev, team), xs in sides.items():
        top = max(xs, key=lambda x: (x[0], x[1]))
        games[f"{ev}|{team}"] = [sum(x[0] for x in xs), top[1]]
        teams.setdefault(team, []).append((top[2], top[0]))
    return {"games": games, "teams": {t: [a for _, a in sorted(xs, reverse=True)] for t, xs in teams.items()}, **LEAGUE}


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
    return {"mean": att * rate, "pmf": base.per_unit_pmf("binomial", min(rate, 1.0), draws, 1.0), "games": len(kept),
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


def cdf_shown(pmf, line):
    """Preserve the calibrated tail at each half line, including on either side of a push.

    These are unconditional masses. For a whole line k, Over wins exactly when Over k+0.5
    wins and Under wins exactly when Under k-0.5 wins. The residual is the mass on k.
    Leave degenerate or clipped-flat cases with the prior model and its own identity.
    """
    if not float(line).is_integer():
        return shown(pmf, line)
    if not 0 < line < len(pmf) - 1 or not 0 < pmf[int(line)] < 1:
        return None
    over = shown(pmf, line + 0.5)["over"]
    under = shown(pmf, line - 0.5)["under"]
    push = 1.0 - (under + over)
    if not 0 < push < 1:
        return None
    return {"over": over, "under": under, "push": push}


class _Passers:
    """Who threw how often, for the games of the teams on the board only (production holds 255 MB of history: reading all of it
    never ended inside the limit). Games already read are kept in TABLE_FILE, so each build goes on from the last one."""

    def __init__(self, folder, now, until, counts):
        self.folder, self.now, self.until, self.counts, self.changed = folder, now, until, counts, False
        try:
            doc = json.loads((folder / TABLE_FILE).read_text(encoding="utf-8"))
            ok = (doc.get("version") == VERSION and doc.get("cutoff") == 1
                  and self._age(doc["saved_at"]) >= 0)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            ok = False
        self.events, self.teams, self.last = [(ok and doc.get(k)) or {} for k in ("events", "teams", "last")]

    def _age(self, at):
        from . import forecast as base
        return (self.now - base.instant(at)).total_seconds()

    def _due(self, ev, start):
        e = self.events.get(ev)
        return e is None or (self._age(start) - self._age(e["at"]) < REREAD_DAYS * 86400 and self._age(e["at"]) > TABLE_TTL_S)

    def load(self, starts):
        """Read the games of {event: start} that are missing or may still change. -> True when every one of them is on file."""
        from . import physical_history, source_archive
        need = sorted((e for e in starts if self._due(e, starts[e])), key=lambda e: starts[e], reverse=True)
        for k in range(0, len(need), CHUNK):
            part = need[k:k + CHUNK]
            if time.monotonic() >= self.until:
                break
            marks = ",".join("?" * len(part))
            try:
                with source_archive.view(self.folder / "history.db", "history", f"sport=? AND event IN ({marks})",
                                         ("cfb", *part), start_from=min(starts[e] for e in part)) as con:
                    stamp = self.now.isoformat()
                    where, params = physical_history.imported_by(con, stamp)
                    rows = con.execute(_SQL.format(marks, where), (stamp, *part, *params)).fetchall()
            except Exception as exc:                    # noqa: BLE001 - the games on file, or ns-base-3's rows, stand
                self.counts["cfb_role_table"] = type(exc).__name__
                break
            at = self.now.isoformat()
            for e in part:
                self.events[e] = {"at": at, "start": starts[e], "rows": []}
            for ev, pl, team, att in rows:
                self.events[ev]["rows"].append([pl, str(team), att])
            self.changed = True
        return all(e in self.events for e in starts)

    def team(self, team, mine, games_of):
        """{event: start} of the team's games: this player's, and those of every other passer in them."""
        kept = self.teams.get(team) or {"at": None, "events": {}}
        # The cache survives the season boundary. Expire team games on the
        # same schedule as personal history, including a replay at an earlier time.
        previous = {e: st for e, st in kept["events"].items()
                    if KNOWN_AFTER.total_seconds() <= self._age(st) <= DAYS * 86400}
        if kept["at"] and 0 <= self._age(kept["at"]) <= TEAM_TTL_S and mine.items() <= previous.items():
            return previous
        found = {**previous, **mine}
        for pl in sorted({p for e in mine for p, t, _ in self.events[e]["rows"] if t == team}):
            if time.monotonic() >= self.until:
                return None
            found.update((g["event_id"], g["start"]) for g in games_of(pl) if str(g.get("team")) == team)
        self.teams[team] = {"at": self.now.isoformat(), "events": found}
        self.changed = True
        return found

    def table(self, starts):
        return table([(e, p, starts[e], t, a) for e in starts for p, t, a in self.events[e]["rows"]])

    def save(self):
        if not self.changed:
            return
        old = (self.now - timedelta(days=DAYS)).isoformat()
        doc = {"version": VERSION, "cutoff": 1, "saved_at": self.now.isoformat(),
               "events": {e: v for e, v in self.events.items() if v["start"] >= old}, "teams": self.teams,
               "last": {k: v for k, v in self.last.items() if 0 <= self._age(v["at"]) <= LAST_S}}
        path = self.folder / TABLE_FILE
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)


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
    at, old, known, tabs, done, record = now.isoformat(), (now - timedelta(days=DAYS)).isoformat(), {}, {}, 0, []
    want.sort(key=lambda r: -max(r["forecast"].get("p_over") or 0, r["forecast"].get("p_under") or 0))    # the surest rows first
    passers = _Passers(folder, now, until, counts)
    invalid = set()
    use_cdf = (os.environ if env is None else env).get("SPORTS_CFB_ROLE_CDF") == "1"
    cdf_record = []

    def keep_base(key):
        if passers.last.pop(key, None) is not None:
            passers.changed = True
        counts["cfb_role_kept_base"] = counts.get("cfb_role_kept_base", 0) + 1

    with store.history_batch() as read:
        def games_of(pid):
            if pid not in known:
                known[pid] = [g for g in read(folder / "history.db", "cfb", pid, 200, as_of=at)
                              if base.scope_ok("cfb", g) and g["start"] >= old
                              and base.instant(g["start"]) + KNOWN_AFTER <= now and not (g.get("context") or {}).get("did_not_play")]
            return known[pid]

        def tab_of(pid):
            """The table for this player's games and his team's, or None while they are still being read."""
            mine = {g["event_id"]: g["start"] for g in games_of(pid)}
            if not mine or not passers.load(mine):
                return None
            team = str(max(known[pid], key=lambda g: base.instant(g["start"])).get("team"))
            group = passers.team(team, {g["event_id"]: g["start"] for g in games_of(pid) if str(g.get("team")) == team}, games_of)
            return passers.table({**group, **mine}) if group and passers.load(group) else None

        for row in want:
            if room < 512:
                counts["cfb_role_limited"] = 1
                break
            f, o, pid = row["forecast"], row["offer"], row["identity"]["player_id"]
            # A second opponent, postponement or changed model receipt may
            # have the same stat and line. Never transfer an old fallback.
            key = "|".join((row["identity"]["event_id"], pid, f["id"], o["stat"], str(o["line"])))
            if pid in invalid:
                keep_base(key)
                continue
            if pid not in tabs and time.monotonic() < until:
                try:
                    tabs[pid] = tab_of(pid)
                except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
                    # A malformed game or passer table must not stop other players
                    # or revive this player's cached role forecast.
                    invalid.add(pid)
                    key_error = "cfb_role_inputs_" + type(exc).__name__
                    counts[key_error] = counts.get(key_error, 0) + 1
                    keep_base(key)
                    continue
            if tabs.get(pid):
                try:
                    pr = project(o["stat"], known[pid], tabs[pid])
                    ch = pr and shown(pr["pmf"], float(o["line"]))
                except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
                    key_error = "cfb_role_model_" + type(exc).__name__
                    counts[key_error] = counts.get(key_error, 0) + 1
                    ch = None
                if not ch:
                    keep_base(key)
                    continue
                got = passers.last[key] = {"at": at, "ch": ch, **{k: pr[k] for k in ("mean", "games", "starts")}}
                if use_cdf and float(o["line"]).is_integer():
                    # Same identity and deadline. Never relabel a cached v1 result on upgrade.
                    revised = cdf_shown(pr["pmf"], float(o["line"]))
                    if revised is not None:
                        got[CDF_VERSION] = revised
                passers.changed = True
            else:                                       # out of time, or games still to be read
                got = passers.last.get(key)
                if not got or not 0 <= passers._age(got["at"]) <= LAST_S:
                    counts["cfb_role_pending"] = counts.get("cfb_role_pending", 0) + 1
                    continue
                counts["cfb_role_last"] = counts.get("cfb_role_last", 0) + 1
            pr, ch, version = got, got["ch"], VERSION
            if use_cdf and got.get(CDF_VERSION) and float(o["line"]).is_integer():
                ch, version = got[CDF_VERSION], CDF_VERSION
            new = dict(f, p_over=ch["over"], p_under=ch["under"], p_push=ch["push"], projection=round(pr["mean"], 4),
                       sample=pr["games"], shown_model=version, starts=pr["starts"],
                       base={k: f.get(k) for k in ("p_over", "p_under", "p_push", "projection", "sample")})
            used = [{"event_id": i, "used_for": ["rate"]} for i in range(pr["games"])]
            pol = member._policy("cfb", o, {"outcome_probs": ch, "projection": new["projection"], "inputs": used,
                                            "shown_model": version, "version": f["version"],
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
            receipts = cdf_record if version == CDF_VERSION else record
            receipts.append((f["id"], str(o.get("revision") or ""), str(o["offer_id"]), o["platform"], o["stat"], float(o["line"]),
                           ch["over"], ch["under"], ch["push"], new["projection"], f.get("p_over"), f.get("p_under"), at))
    counts["cfb_role"] = done
    try:
        passers.save()
    except Exception as exc:                            # noqa: BLE001 - the next build reads those games again
        counts["cfb_role_save"] = type(exc).__name__
    try:
        if record:
            counts["cfb_role_new"] = mlbwnba.record_shown(folder, record, SHOWN_DB, VERSION)
    except Exception as exc:                            # noqa: BLE001 - bookkeeping never blocks the board
        counts["cfb_role_record"] = type(exc).__name__
    if cdf_record:
        counts["cfb_role_cdf"] = len(cdf_record)
        try:
            counts["cfb_role_cdf_new"] = mlbwnba.record_shown(folder, cdf_record, CDF_SHOWN_DB, CDF_VERSION)
        except Exception as exc:                        # independent ledger, same fail-soft contract
            counts["cfb_role_cdf_record"] = type(exc).__name__
    return done
