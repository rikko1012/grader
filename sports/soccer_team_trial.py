"""A separate pregame opponent comparison for regulation passes and saves."""

from __future__ import annotations

import os
import sqlite3
import time
from collections import Counter
from types import SimpleNamespace

from forecast_feedback import opportunity as op
from forecast_feedback import single_offer
from forecast_feedback import tail_probability as tail

from . import expansion_exchanges as exchanges
from . import opportunity_expansion as exp
from . import soccer_team_boxes as boxes
from . import store
from .projection_candidates import opportunity_soccer as pitch

STATS = {"passes_attempted": "fotmob", "saves": "espn"}


def version():
    return op.version(
        "soccer-team-pressure-1",
        __file__,
        boxes.__file__,
        exp.__file__,
        pitch.__file__,
        exp.history.__file__,
        boxes.fd.__file__,
        exchanges.__file__,
        op.__file__,
        single_offer.__file__,
        tail.__file__,
    )


def _market(entries, clubs, start, before):
    """Diagnostic only. Never infer a team from a price label, or use a closing quote."""
    found = []
    for venue in ("kalshi", "polymarket"):
        try:
            item = entries[venue]
            at = op.ts(item["checked_at"])
            prices = item["outcomes"]
            if (
                item["venue"] != venue
                or op.ts(item["start"]) != start
                or not 0 <= before - at < exchanges.FRESH_S
                or len(prices) != 3
                or {p["participant_id"] for p in prices} != {*clubs, None}
                or len({p["market_id"] for p in prices if p["market_id"]}) != 3
            ):
                continue
            values = {}
            for p in prices:
                q = exchanges.quote(p["bid"], p["ask"])
                pid = p["participant_id"]
                if not q or q["mid"] != p.get("mid") or (pid is None and p["label"] != "Draw"):
                    break
                values[pid] = q["mid"]
            if len(values) == 3:
                found.append(
                    (
                        at,
                        venue,
                        {
                            "venue": venue,
                            "checked": item["checked_at"],
                            "win_draw_loss": [values[k] for k in (clubs[0], None, clubs[1])],
                            "proof": op.digest(item),
                        },
                    )
                )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return max(found)[2] if found else None


def _time(r):
    return max(op.ts(r.known_at), op.ts(r.observed_at))


def _target(f, facts, game, e, before):
    ident = f["identity"]
    player, code, event = ident["player_id"], ident["competition"], ident["event_id"]
    clubs = pitch.opponent(game, player)
    players = [p for p in game.get("players", []) if p.get("id") == player]
    if (
        not e
        or not clubs
        or len(game["participants"]) != 2
        or len(players) != 1
        or not all(boxes.valid_id(k, boxes.TEAM) for k in clubs)
        or not boxes.valid_id(player, boxes.PLAYER)
        or not pitch._espn_event(event, code)
        or game["event_id"] != event
        or game["competition"] != code
        or game["status"] != "scheduled"
        or f["sport"] != e.league
        or e.league != "soccer"
        or e.start_source != "espn"
        or e.event_id != event
        or e.status != "scheduled"
        or {e.home_team_id, e.away_team_id} != set(clubs)
        or facts.get("error")
        or facts.get("identity") != ident
        or (facts.get("event") or {}).get("event_id", event) != event
        or (facts.get("event") or {}).get("status", "scheduled") != "scheduled"
        or op.ts((facts.get("event") or {}).get("start", game["start"])) != op.ts(game["start"])
        or not facts.get("checked_at")
        or (facts.get("gated_link") or {}).get("complete") is False
        or max(_time(e), op.ts(facts["checked_at"]), op.ts(f["made_at"])) > before
        or not before < op.ts(e.start_utc) == op.ts(game["start"]) == op.ts(f["start"])
    ):
        return None
    p = players[0]
    stamp = (
        p.get("identity_known_at")
        if p.get("identity_source") == "espn_team_roster"
        else (game.get("summary_checked_at") if not p.get("identity_source") else None)
    )
    if not stamp or op.ts(stamp) > before:
        return None
    return clubs, max(op.ts(stamp), _time(e), op.ts(facts["checked_at"]))


def _lineup(records, game, before):
    """A single, complete, club-verified pregame XI on each side, including explicit bench facts."""
    by_club = {p["id"]: 0 for p in game["participants"]}
    cohort = {}
    for r in records:
        if (
            r.kind != "starter"
            or r.source != "espn"
            or r.league != "soccer"
            or r.event_id != game["event_id"]
            or r.status != "source_listed"
            or r.present not in ("yes", "no")
            or _time(r) > before
        ):
            continue
        cohort.setdefault(_time(r), []).append(r)
    if not cohort:
        return {}, 0
    latest = max(cohort)
    out = {}
    for r in cohort[latest]:
        players = [p for p in game["players"] if p["id"] == r.subject_id]
        if (
            r.subject_id in out
            or len(players) != 1
            or players[0]["team_id"] not in by_club
            or not boxes.valid_id(r.subject_id, boxes.PLAYER)
        ):
            return {}, 0
        by_club[players[0]["team_id"]] += int(r.present == "yes")
        out[r.subject_id] = "start" if r.present == "yes" else "bench"
    return (out, latest) if len(by_club) == 2 and set(by_club.values()) == {11} else ({}, 0)


def _verified(d, code, target, clubs, event, before):
    """The canonical as-of event must corroborate both clubs, kickoff and finality."""
    if (
        d["event"] == target
        or not pitch._espn_event(d["event"], code)
        or d["competition"] != code
        or not before - 365 * 86400 <= d["start"] < d["known"] <= before
        or not (set(clubs) & {d["home"], d["away"]})
        or d["home"] == d["away"]
        or not all(boxes.valid_id(k, boxes.TEAM) for k in (d["home"], d["away"]))
    ):
        return False
    e = event(d["event"])
    if not (
        e
        and e.league == "soccer"
        and e.start_source == "espn"
        and e.event_id == d["event"]
        and e.status == "final"
        and op.ts(e.start_utc) == d["start"]
        and _time(e) <= before
        and (e.home_team_id, e.away_team_id) == (d["home"], d["away"])
    ):
        return False
    return _time(e)


def _counts(rows, stat, pid, before):
    clean = {}
    seen = set()
    for r in rows:
        if r.scope != "regulation":
            continue
        key = r.event_id
        if key in seen:
            clean.pop(key, None)
            continue
        seen.add(key)
        if (
            r.source != STATS.get(stat, "fotmob")
            or r.participant_type != "player"
            or r.participant_id != pid
            or r.stat != stat
            or r.league != "soccer"
            or r.includes_overtime != "no"
            or r.final is not True
            or r.participation != "played"
            or not op.number(r.value)
            or r.value < 0
            or not float(r.value).is_integer()
            or (stat == "minutes" and not 0 < r.value <= 90)
            or _time(r) > before
        ):
            continue
        clean[key] = (r.value, _time(r))
    return clean


def _series(rows, clubs, saves):
    own, opp = clubs
    a, b = [], []
    for d in sorted(rows, key=lambda x: (x["start"], x["event"]), reverse=True):
        for team, series in ((own, a), (opp, b)):
            if team not in (d["home"], d["away"]) or len(series) >= 20:
                continue
            other = d["home"] if team == d["away"] else d["away"]
            # Own passes + passes conceded by the opponent. Own shots faced + shots generated by the opponent.
            side = (other if team == own else team) if saves else (team if team == own else other)
            stats = d["teams"][side]
            count = stats.get("sot" if saves else "passes")
            share = stats.get("possession")
            if not op.number(count) or count < 0 or not float(count).is_integer():
                continue
            if not saves and (not count or not op.number(share) or not 0 < share < 1):
                continue
            series.append((d, count, share if not saves else None))
    return a, b


def _average(items):
    weights = [0.5 ** (i / 6) for i in range(len(items))]
    return sum(x * w for x, w in zip(items, weights)) / sum(weights)


def estimate(series, counts, minutes, clubs, pid, saves, lineup, *, distribution):
    own, opp = series
    rows, proof = [], []
    for d, total, _ in own:
        event = d["event"]
        if (
            event not in counts
            or event not in minutes
            or pid not in d["players"].get(clubs[0], [])
            or any(pid in p for k, p in d["players"].items() if k != clubs[0])
        ):
            continue
        x, xc = counts[event]
        m, mc = minutes[event]
        if (saves and m != 90) or x > total or min(xc, mc) <= d["start"]:
            continue
        rows.append((d["start"], event, x, m, total * m / 90))
        proof.append((event, xc, mc))
    minutes_played = sum(r[3] for r in rows)
    games = {d["event"]: d for entries in series for d, _, _ in entries}
    details = {
        "team": clubs[0],
        "opponent": clubs[1],
        "own_games": len(own),
        "opponent_games": len(opp),
        "team_sources": dict(Counter(x["source"] for x in games.values())),
        "appearances": len(rows),
        "minutes": minutes_played,
        "lineup": lineup or "unconfirmed",
        "history_hash": op.digest([games, rows, proof]),
        "latest_history": max(
            [max(g["known"], g.get("event_known", 0)) for g in games.values()] + [max(x[1:]) for x in proof],
            default=None,
        ),
    }
    if min(len(own), len(opp)) < 3:
        return op.skip("insufficient_team_history", **details)
    if len(rows) < 3 or minutes_played < 90:
        return op.skip("insufficient_matched_team_minutes", **details)
    mass = sum(x[4] for x in rows)
    if mass <= 0:
        return op.skip("no_player_opportunity_denominator", **details)
    levels = [_average([r[1] for r in entries]) for entries in series]
    expected = sum(levels) / 2
    if not saves:
        shares = [_average([r[2] for r in entries]) for entries in series]
        possession = sum(shares) / 2
        expected = possession * sum(v / p for v, p in zip(levels, shares)) / 2
        details["expected_possession"] = round(possession, 5)
    details.update(
        own_opportunities=round(levels[0], 4),
        opponent_opportunities=round(levels[1], 4),
        expected_opportunities=round(expected, 4),
    )
    weights = [0.5 ** (i / 6) for i in range(len(rows))]
    # The prior is denominated in opportunities at the same player’s historical volume.
    prior = 180 * mass / minutes_played
    ratio = (sum(r[2] * w for r, w in zip(rows, weights)) + prior * sum(r[2] for r in rows) / mass) / (
        sum(r[4] * w for r, w in zip(rows, weights)) + prior
    )
    regimes = [(r[3], w) for r, w in zip(rows, weights)]
    if lineup:
        typical = _average([r[3] for r in rows])
        regimes = [(m, w) for m, w in regimes if (m >= 45) == (lineup == "start")]
        if not regimes:
            return op.skip("lineup_outside_minutes_history", **details)
        regimes.append((typical, 0.5))
    exp_minutes = sum(m * w for m, w in regimes) / sum(w for _, w in regimes)
    distribution.update(observations=[r[:4] for r in rows], minutes_weights=regimes)
    return op.estimate(
        ratio * expected * exp_minutes / 90,
        expected_minutes=round(exp_minutes, 3),
        player_share=round(ratio, 6),
        **details,
    )


class Reader:
    """A single worker run. Cache only the same cutoff, competition, fixture and club pair."""

    def __init__(self, root, before, deadline):
        self.root = root
        self.before = before
        self.asof = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(before))
        self.deadline = deadline
        self.checked = exp.research._checked_paths(root.parent, exp.history)
        self.prices = exp._read(root / "market-prices.json", exchanges.PRICES_BYTES, {})
        self.frames = {}
        self.lineups = {}
        self.catalogs = {}

    def project(self, f, ps, game, dist):
        if (
            f["scope"] not in ("full_game", "regulation")
            or f.get("history_scope") != "regulation"
            or f.get("settlement_scope", "regulation") != "regulation"
            or f.get("extra_time")
            or f.get("component_model")
        ):
            return op.skip("regulation_only")
        ident = f["identity"]
        code, eid, pid = ident["competition"], ident["event_id"], ident["player_id"]
        file = self.root / code / "canonical.db"
        if not file.is_file() or self.checked(code).resolve() != file.resolve():
            return op.skip("history_not_local")
        sig = exp.history._file_signature(file)
        saves = f["stat"] == "saves"
        if saves and os.getenv("SCOUT_SOCCER_LINKED_MINUTES", "1") != "1":
            return op.skip("linked_minutes_disabled")
        with exp.research._research_reader(exp.history, file, sig) as con:

            def event(key):
                if time.monotonic() >= self.deadline:
                    raise TimeoutError
                return exp.history._event(con, str(file), sig, key, self.asof)

            target = _target(f, ps, game, event(eid), self.before)
            if not target:
                return op.skip("unverified_team_identity")
            clubs, roster_known = target
            key = (eid, sig)
            if key not in self.lineups:
                data = store._latest_rows(con, "context", "event_id=?", [eid], self.asof, 256)
                self.lineups[key] = (
                    _lineup([store._rec(r) for r in data], game, self.before) if len(data) < 256 else ({}, 0)
                )
            lineup, stamp = self.lineups[key]
            status = lineup.get(pid)
            frame = (eid, sig, clubs, saves)
            if frame not in self.frames:
                if saves and code not in self.catalogs:
                    self.catalogs[code] = exp._read(file.parent / "matches.json", 5_000_000, {})
                rows = boxes.histories(
                    self.root, clubs, code, eid, self.before, self.catalogs.get(code, {}), saves=saves
                )
                good = []
                for k, d in rows.items():
                    stamp_final = _verified(d, code, eid, clubs, event, self.before)
                    if k == d["event"] and stamp_final:
                        good.append(dict(d, event_known=stamp_final))
                self.frames[frame] = _series(good, clubs, saves)
            series = self.frames[frame]

            def counts(stat):
                if not series[0]:
                    return {}
                raw = store._latest_rows(con, "stat", "player_id=? AND stat=?", [pid, stat], self.asof, 2000)
                return _counts((store._rec(r) for r in raw), stat, pid, self.before)

            result = estimate(
                series, counts(f["stat"]), counts("minutes"), clubs, pid, saves, status, distribution=dist
            )
        details = result["evidence"]
        market = _market(self.prices.get(eid, {}), clubs, op.ts(game["start"]), self.before)
        if market:
            details["market_diagnostic"] = market
        if status:
            details["lineup_known"] = op.iso(stamp)
        newest = max(roster_known, stamp if status else 0, details["latest_history"] or 0)
        details.update(identity_known=op.iso(roster_known), newer_input=newest > op.ts(f["made_at"]))
        return result


def observe(root, sport, doc, *, clock=time.time, budget=0.7):
    if (
        sport != "soccer"
        or budget <= 0
        or not boxes.enabled(root)
        or not doc
        or doc.get("sport") != sport
        or not any(f.get("stat") in STATS for f in doc.get("forecasts", {}).values())
    ):
        return {}
    now, deadline = clock(), time.monotonic() + budget
    registered = op.ts(boxes.REGISTERED)
    if now < registered or not 0 <= now - op.ts(doc["at"]) <= 300:
        return {}
    status, board = exp.boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        return {"board_unavailable": 1}
    facts = exp.research.saved(sport).get("players", {})
    current = exp._read(root / "current-matches.json", 3_000_000, [])
    freq = Counter((g["competition"], g["event_id"]) for g in current)
    matches = {
        (g["competition"], g["event_id"]): g for g in current if freq[g["competition"], g["event_id"]] == 1
    }
    journals = {False: root}
    if single_offer.enabled():
        journals[True] = single_offer.journal(root)
    tag, stats, work = version(), Counter(), {k: {} for k in journals}
    for offer in board["offers"]:
        if offer.get("stat") not in STATS or offer.get("promotional"):
            continue
        try:
            single = len(offer["sides"]) == 1
            observed = op.ts(offer["observed_at"])
            if (
                single not in journals
                or observed < registered
                or not 0 <= now - observed < exp.boards.MAX_AGE
                or any(v.get("offered", True) is not True for v in offer["sides"].values())
            ):
                continue
            context = exp._join(sport, offer, doc, facts, matches, now, single=single)
            if not context:
                continue
            f, ps, game = context
            preview = exp._row(sport, offer, f, game, tag, now, op.skip("pending"), single=single)
            work[single].setdefault(op.identity(preview), (preview, offer, f, ps, game))
        except (TypeError, ValueError, AttributeError, KeyError):
            stats["invalid_publication"] += 1
    queue = []
    for single, items in work.items():
        seen = op.recorded(journals[single], [v[0] for v in items.values()])
        stats.update(eligible=len(items), repeat=len(seen))
        queue.extend((op.ts(v[0]["start"]), single, *v[1:]) for key, v in items.items() if key not in seen)
    if not queue:
        return dict(stats)
    reader = Reader(root, now, deadline)
    output = {key: [] for key in journals}
    for _, single, offer, f, ps, game in sorted(queue, key=lambda x: x[0]):
        if time.monotonic() >= deadline or stats["processed"] >= 96:
            break
        try:
            dist = {}
            result = reader.project(f, ps, game, dist)
            result["evidence"].update(scope_protocol=boxes.PROTOCOL, input_cutoff=op.iso(now))
            row = exp._row(sport, offer, f, game, tag, now, result, single=single)
            if not single:
                row["quote_until"] = op.iso(op.ts(offer["observed_at"]) + exp.boards.MAX_AGE)
                tail.attach(
                    row,
                    tail.triple(f),
                    "minutes_mixture",
                    lambda row=row, dist=dist: tail.soccer(target=row["candidate"], line=row["line"], **dist),
                )
            output[single].append(row)
            stats["processed"] += 1
            evidence = row["evidence"]
            for flag, present in (
                ("verified_clubs", evidence.get("team")),
                ("complete_market", evidence.get("market_diagnostic")),
                ("pregame_lineup", evidence.get("lineup_known")),
                ("newer_input", evidence.get("newer_input")),
                ("team_history", evidence.get("expected_opportunities") is not None),
            ):
                if present:
                    stats[f"{f['stat']}_{flag}"] += 1
        except TimeoutError:
            break
        except (ValueError, TypeError, AttributeError, KeyError, OSError, RuntimeError, sqlite3.Error) as error:
            stats["input_error_" + type(error).__name__] += 1
    stats["queued"] = len(queue) - stats["processed"]
    for single, rows in output.items():
        if rows:
            for key, value in op.write(journals[single], rows, clock=clock).items():
                if type(value) is int:
                    stats[("single_" if single else "paired_") + key] += value
    return dict(stats)
