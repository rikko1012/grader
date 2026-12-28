"""Astra 4 snapshot diagnostics for the Sports worker.

Runs after the existing player, quote and availability guards. Only reads
existing in-memory inputs. Never mutates an offer, member grade or ticket.
The private rolling table is bounded, per league and independent of the
immutable forecast and settlement ledgers.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone

VERSION = "astra-snapshot-1"
MAX_ROWS = 2500
MAX_BYTES = 2_000_000
MAX_SECONDS = 1.5


def _at(x):
    try:
        dt = x if isinstance(x, datetime) else datetime.fromisoformat(x)
        if dt.utcoffset() is not None:
            return dt.astimezone(timezone.utc).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _probabilities(league, r, q, forecasts, now):
    """Only the actual offer's view, never a line read or a sibling forecast."""
    f = forecasts.get(q.get("forecast_id"))
    if (not f or not f.get("forecast_id") or f["forecast_id"] != q.get("forecast_id")
            or not q.get("record_id") or f.get("offer_record_id") != q["record_id"]
            or not q.get("revision") or f.get("for_revision") != q["revision"]
            or f.get("model_version") != "sm-1" or f.get("research_only") is not False
            or f.get("line") != q["line"] or f.get("league") != league
            or not (at := _at(f.get("forecast_at"))) or at > now
            or any(f.get(k) != r[k] for k in ("event_id", "player_id", "stat", "scope"))):
        return {}
    cal = q.get("cal")
    ps = [cal.get(k) for k in ("po", "pu", "pp")] if cal else [
        f.get(k) for k in ("p_over", "p_under", "p_push")]
    if (not all(_number(x) and 0 <= x <= 1 for x in ps)
            or abs(sum(ps) - 1) >= 1e-6 or ps[-1] >= 1):
        return {}
    return dict(zip(("p_over", "p_under", "p_push"), ps))


def _played(g, team, before):
    # player_games only reads final box scores. observed_at is when the final
    # was first known to this data store, never an inferred match duration.
    t, a = _at(g.get("start_utc")), _at(g.get("observed_at"))
    return bool(g.get("event_id") and g.get("participation") == "played"
                and team and (g.get("team") or {}).get("team_id") == team
                and t and a and t < a < before)


def _observations(league, pid, games):
    out = []
    for g in games:
        src = g.get("source")
        if not isinstance(src, (list, tuple)) or not src or not all(isinstance(x, str) and x for x in src):
            continue
        # Raw parts use vendor abbreviations (pts, reb, ast). Only the canonical
        # mapped fields can be aligned with a per-player market.
        parts = {k: int(x) for k, x in (g.get("values") or {}).items()
                 if _number(x) and abs(x) < 1e6 and int(x) == x}
        out.append(dict(sport=league, event_id=g["event_id"], period="full_game", status="final",
                        source="+".join(src), start_utc=g["start_utc"], final_at=g["observed_at"],
                        observed_at=g["observed_at"], players=[dict(player_id=pid, played=True,
                        team_id=g["team"]["team_id"], stats=parts)]))
    return out


def _context(league, r, ev, at, past, injured, lines):
    team = r["team_id"]
    if not team or team not in (ev.home_team_id, ev.away_team_id):
        return {}
    ctx, script = {}, {}
    if injured:
        ctx["injuries"] = injured
    if league == "nba" and past:
        latest = max(past, key=lambda g: _at(g["start_utc"]))
        script.update(last_start_utc=latest["start_utc"], source="player_box", observed_at=latest["observed_at"])
    touched = _at(lines.get("observed_at"))
    if touched and 0 <= at - touched < 600 and _number(lines.get("spread")):
        sign = 1 if team == ev.home_team_id else -1
        script.update(spread=sign * lines["spread"], source="espn_pickcenter", observed_at=lines["observed_at"])
    if script:
        ctx["script"] = dict(script, event_id=r["event_id"], team=team, player_id=r["player_id"])
    return ctx


def ruled_out(pid, team, eid, roster, current, designations, events, now):
    """Use the live availability ruling for the exact scheduled game.

    An absent report never implies that a teammate is out. Do not convert a
    lineup-only flag into an injury, or reuse next-game news for a later event.
    """
    from .. import availability
    ev = events[eid][1]
    if not team or team not in (ev.home_team_id,ev.away_team_id):
        return []
    out = []
    for mate in roster.get(team, ()):
        c = current.get(mate)
        if (mate == pid or not c or c.source != "espn" or not _at(c.observed_at)
                or _at(c.observed_at) > _at(now) or not availability.ruling(c,designations.get(mate),ev.start_utc)):
            continue
        out.append(dict(event_id=eid, team=team, player_id=mate, source="espn",
                        observed_at=c.observed_at, known_at=now, confirmed=True,
                        status="ir" if c.status == "injured_reserve" else c.status))
    return out


def _impact(r, games, boxes, injuries):
    """Within-player comparison. Missing teammates in a box are unknown.

    Require all of tonight's confirmed absences explicitly absent vs all
    explicitly present. Use the same team, each game once, and shrink the
    small-sample difference. No fixed injury boost or stacking of absences.
    """
    from .situations import contrast
    from .correlation import COMBO_COMPONENTS
    pid, stat = r["player_id"], r["stat"]
    mates = {p["player_id"] for p in injuries if p.get("confirmed") and p["player_id"] != pid}
    if not mates or not boxes:
        return
    counts = Counter(g["event_id"] for g in games)
    starts = Counter(_at(g["start_utc"]) for g in games)
    groups = [[], []]
    for g in games:
        eid = g["event_id"]
        if not isinstance(g.get("source"), (list, tuple)) or not g["source"] or not all(
                isinstance(k, str) and k.strip() for k in g["source"]):
            continue
        pieces = COMBO_COMPONENTS.get(("nba", stat), (stat,))
        parts = [(g.get("values") or {}).get(k) for k in pieces]
        if not all(_number(x) and 0 <= x < 1e6 and int(x) == x for x in parts):
            continue
        v = sum(parts)
        if stat in g["values"] and (not _number(g["values"][stat]) or g["values"][stat] != v):
            continue
        own = boxes.get((pid, eid))
        if (not _number(v) or counts[eid] != 1 or starts[_at(g["start_utc"])] != 1
                or own is None or own["played"] != 1 or not _number(own["min"]) or own["min"] <= 0
                or own["team"] != (g.get("team") or {}).get("abbr")
                or _at(g["start_utc"]) != _at(own["start_utc"])):
            continue
        present = set()
        for mate in mates:
            b = boxes.get((mate, eid))
            if (b is None or b["team"] != own["team"] or b["opp"] != own["opp"]
                    or _at(b["start_utc"]) != _at(own["start_utc"])
                    or b["game_id"] != own["game_id"] or b["played"] not in (0, 1)
                    or (b["played"] == 1 and (not _number(b["min"]) or b["min"] <= 0))
                    or (b["played"] == 0 and b["min"] not in (0, None))):
                break
            present.add(b["played"])
        else:
            if len(present) == 1:
                groups[present.pop()].append(v)
    away, together = groups
    a, b = len(away), len(together)
    delta = contrast(away, together)
    if delta is None:
        return
    no, yes = sum(away)/a, sum(together)/b
    # Only the share of control games is shifted. The full-sample baseline
    # already accounts for games with the absences being studied.
    base = (sum(away) + sum(together)) / (a+b)
    return dict(without_n=a, with_n=b, without_mean=round(no, 4), with_mean=round(yes, 4),
                baseline=round(base, 4), adjusted_mean=round(base + delta*b/(a+b), 4),
                shrunk_difference=round(delta, 4), teammates=len(mates), stat=stat)


def _match_pair(prior, q, r, at):
    if not prior:
        return None
    if (prior.get("revision") != q.get("revision") or prior.get("platform") != q.get("platform")
            or prior.get("offer_id") != q.get("offer_id") or not q.get("revision")
            or prior.get("rule_version") != q.get("rule_version")
            or prior.get("observed_at") != q.get("observed_at")
            or not _number(prior.get("until")) or at >= prior["until"]):
        return None
    pair = prior.get("current_pair")
    if not pair or at - pair["first"] >= 600:
        return None
    t = pair["target"]
    if t.get("line") == q.get("line") and all(t.get(k) == r[k] for k in ("player_id","event_id","stat","team_id")):
        return pair


def _earliest(q, start):
    deadlines = [_at(start), _at(q.get("last_seen_at"))]
    if not all(deadlines):
        return None
    deadlines[-1] += 600
    for k in ("expires_at", "lock_utc", "listed_start_utc"):
        if q.get(k) is not None:
            if not (v := _at(q[k])):
                return None
            deadlines.append(v)
    return min(deadlines)


def _dump(row):
    return json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(",",":"))


class Board:
    """Kept out of every HTTP request and every funding path."""

    def __init__(self, root, league, now, edge, corr, proj):
        self.league, self.now, self.at = league, now, _at(now)
        self.path = root / "astra.sqlite"
        self.edge, self.corr, self.proj = edge, corr, proj
        self.records, self.old, self.counts = {}, {}, Counter()
        self.duplicates = set()
        self.size, self.spent = 0, 0.
        if edge and self.path.is_file():
            try:
                with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro", uri=True, timeout=.05)) as c:
                    if c.execute("SELECT 1 FROM sqlite_master WHERE name='astra_board'").fetchone():
                        hit = c.execute("SELECT body FROM astra_board WHERE league=? AND ts<? AND ts>? "
                                        "AND length(body)<=?", (league,self.at,self.at-600,MAX_BYTES)).fetchone()
                        if hit:
                            old = json.loads(hit[0])
                            if old.get("version") == VERSION and type(old.get("records")) is dict:
                                self.old = old["records"]
            except (sqlite3.Error, ValueError, OSError, AttributeError):
                self.counts["prior_unavailable"] += 1

    def player(self, rows, games, views, events, forecasts, glines, boxes, injuries, held):
        began = time.monotonic()
        try:
            if not rows:
                return
            from . import correlation, universal_projector as up
            pid, team = rows[0]["player_id"], rows[0].get("team_id")
            past = [g for g in games if _played(g, team, self.at)]
            obs, absences = None, {}
            for r in rows:
                if self.spent + time.monotonic() - began >= MAX_SECONDS or self.size >= MAX_BYTES-4096 or len(self.records) >= MAX_ROWS:
                    self.counts["deferred_players"] += 1
                    return
                eid = r["event_id"]
                ev = events[eid][1]
                if (r["player_id"] != pid or team != r.get("team_id") or ev.status != "scheduled"
                        or not (_at(ev.start_utc) or 0) > self.at or r["scope"] != "full_game" or held(pid, eid)):
                    continue
                combo = self.corr and (self.league, r["stat"]) in correlation.COMBO_COMPONENTS
                ctx, effect = {}, None
                if self.edge:
                    if eid not in absences:
                        absences[eid] = injuries(eid)
                    absent = absences[eid]
                    ctx = _context(self.league, r, ev, self.at, past, absent, glines.get(eid) or {})
                    if self.league == "nba" and ctx.get("injuries"):
                        effect = _impact(r, past, boxes, absent)
                for q in r.get("quotes", ()):
                    if q["platform"] not in ("prizepicks","underdog"):
                        continue
                    if self.spent + time.monotonic() - began >= MAX_SECONDS or len(self.records) >= MAX_ROWS or self.size >= MAX_BYTES-4096:
                        self.counts["deferred_players"] += 1
                        return
                    try:
                        target = up._snapshot_target(self.league,r,q,self.now,ev.start_utc,ev.status)
                        until = _earliest(q, ev.start_utc)
                        if not until or until <= self.at:
                            continue
                        record = dict(target, platform=q["platform"], offer_id=q["offer_id"], observed_at=q["observed_at"],
                                      revision=q.get("revision"), rule_version=q.get("rule_version"), until=until)
                        rid = q["record_id"]
                        if self.edge:
                            context = dict(ctx, **_probabilities(self.league,r,q,forecasts,self.at))
                            pair = _match_pair(self.old.get(rid),q,r,self.at)
                            if pair:
                                context["prior_pair"] = pair
                            s = up.snapshot_signals(self.league,r,q,self.now,start_utc=ev.start_utc,context=context)
                            if pair and not s.get("available"):
                                context.pop("prior_pair")
                                s = up.snapshot_signals(self.league,r,q,self.now,start_utc=ev.start_utc,context=context)
                            if s.get("available"):
                                for k in ("coin_flip","why","edge_tags","current_pair","steam","components"):
                                    if s.get(k) is not None:
                                        record[k] = s[k]
                                if effect and "injury_cascade" in s["edge_tags"]:
                                    record["absence_split"] = effect
                                    record["why"] += (
                                        f" In {effect['without_n']} games without the same teammate group, "
                                        f"the player averaged {effect['without_mean']:g} {effect['stat']}. "
                                        f"With them, the average was {effect['with_mean']:g} "
                                        f"over {effect['with_n']} games.")
                        if self.proj and not q.get("forecast_id"):
                            a = up.for_snapshot(self.league,r,q,views.get(r["key"]),self.now,start_utc=ev.start_utc)
                            if a["projected"]:
                                record["point"] = a["point"]
                        if combo:
                            if obs is None:
                                obs = _observations(self.league,pid,past)
                            cov = correlation.combo_joint_projection(self.league, r["stat"], None, q["line"],
                                target=target, observations=obs, as_of=self.now)
                            if cov["available"]:
                                record["paired_games"] = cov["n_games"]
                                record["variance"] = cov["joint_variance"]
                                record["independent_variance"] = cov["independent_variance"]
                        if not any(k in record for k in ("why","point","paired_games")):
                            self.counts["insufficient"] += 1
                            continue
                        if rid in self.records or rid in self.duplicates:
                            self.duplicates.add(rid)
                            self.records.pop(rid,None)
                            self.counts["duplicate"] += 1
                            continue
                        length = len(_dump(record)) + len(_dump(rid)) + 2
                        if length > 4096:
                            self.counts["oversize"] += 1
                            continue
                        self.size += length
                        self.records[rid] = record
                    except (KeyError, ValueError, TypeError, ArithmeticError):
                        self.counts["rejected"] += 1
        except Exception:
            # Diagnostic-only code cannot block publication of a player's real data.
            self.counts["player_error"] += 1
        finally:
            self.spent += time.monotonic() - began

    def finish(self):
        totals = dict(version=VERSION, flags=[self.edge,self.corr,self.proj], as_of=self.now,
                      stats=dict(self.counts), ms=round(1000*self.spent), saved=False)
        try:
            totals.update(records=len(self.records), near_even=sum(r.get("coin_flip") is True for r in self.records.values()),
                          projections=sum("point" in r for r in self.records.values()),
                          paired=sum("paired_games" in r for r in self.records.values()),
                          steam=sum("stale_steam" in r.get("edge_tags",()) for r in self.records.values()))
            body = _dump(dict(version=VERSION, as_of=self.now, flags=totals["flags"], records=self.records))
            if len(body) > MAX_BYTES:
                totals["error"] = "size_limit"
                return totals
            with closing(sqlite3.connect(self.path, timeout=.1)) as c, c:
                c.execute("CREATE TABLE IF NOT EXISTS astra_board(league TEXT PRIMARY KEY, ts REAL, body TEXT)")
                cur = c.execute("INSERT INTO astra_board VALUES (?,?,?) ON CONFLICT(league) DO UPDATE "
                                "SET ts=excluded.ts,body=excluded.body WHERE excluded.ts>astra_board.ts",
                                (self.league,self.at,body))
                totals["saved"] = cur.rowcount == 1
        except Exception as exc:
            totals["error"] = type(exc).__name__
        return totals


def begin(root, league, now):
    from . import correlation, edge_signals, universal_projector
    flags = edge_signals.enabled(), correlation.enabled(), universal_projector.enabled()
    if league in ("nba","nfl") and any(flags) and _at(now):
        return Board(root, league, now, *flags)
