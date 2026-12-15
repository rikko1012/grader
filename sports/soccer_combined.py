"""One independent soccer count trial, after publication and before kickoff.

The shared exposure model deliberately abstains on component markets. Preserve
that receipt. Use only *complete* component histories in a second version, and
route the saved comparison through the same review as its native forecast.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections import Counter
from types import SimpleNamespace

from forecast_feedback import opportunity as op, single_offer, tail_probability as tail
from . import expansion_stats as components, opportunity_expansion as exp
from .projection_candidates import opportunity_soccer as pitch

REGISTERED = "2026-12-15T03:05:19Z"
PROTOCOL = "69a2c617c799d911150a7c98e2ec5c456faeb1a555e60859a8a77dad46525013"

# Source and unit-weight parts from the locked trial. Fail closed if the
# native rule changes: e.g. weighting red cards would change the outcome.
PARTS = {
    "goals_assists": ("espn", ("goals", "assists")),
    "cards": ("espn", ("yellow_cards", "red_cards")),
    "shots_assisted": ("fotmob", ("chances_created",)),
}


def version():
    return op.version(
        "soccer-components-1",
        __file__,
        exp.__file__,
        pitch.__file__,
        components.__file__,
        exp.history.__file__,
        op.__file__,
        single_offer.__file__,
        tail.__file__,
    )


def _exact(rows, ident, stat, source, before):
    """Player and scope are already constrained by the canonical history reader."""
    kept, seen = {}, set()
    for r in rows:
        key = r.get("event_id")
        if not pitch._espn_event(key, ident["competition"]) or key == ident["event_id"]:
            continue
        if key in seen:
            kept.pop(key, None)
            continue
        seen.add(key)
        val = r.get("value")
        if (
            r.get("source") != source
            or r.get("scope", "regulation") != "regulation"
            or r.get("player_id", ident["player_id"]) != ident["player_id"]
            or r.get("stat", stat) != stat
            or r.get("final", True) is not True
            or r.get("participation", "played") != "played"
            or not (op.number(val) and val >= 0 and float(val).is_integer())
            or (stat == "minutes" and not 1 <= val <= 90)
        ):
            continue
        try:
            date, known = op.ts(r["date"]), op.ts(r["known_at"])
        except (ValueError, KeyError, TypeError):
            continue
        if before - 365 * 86400 <= date < known <= before:
            kept[key] = (date, val, known)
    return kept


def _complete(ident, stat, load, before):
    source, parts = PARTS[stat]
    specs = [(name, source) for name in parts] + [("minutes", "fotmob")]
    columns = [_exact(load(ident["player_id"], k, "regulation"), ident, k, s, before) for k, s in specs]
    values, proof = [], {}
    for eid in set.intersection(*(set(col) for col in columns)):
        observations = [col[eid] for col in columns]
        if len({d for d, _, _ in observations}) != 1:
            continue
        proof[eid] = observations
        total = sum(v for _, v, _ in observations[:-1])
        values.append((observations[0][0], eid, total, observations[-1][1]))
    rows = sorted(values, reverse=True)[:20]
    return rows, op.digest([specs, [(r[1], proof[r[1]]) for r in rows]])


def project(f, facts, game, catalog, load, *, distribution=None):
    ident, stat = f["identity"], f["stat"]
    pid = ident["player_id"]
    suffix = str(pid).removeprefix("soccer:player:espn:")
    if (
        f.get("sport") != "soccer"
        or f.get("identity") != facts.get("identity")
        or facts.get("error")
        or (facts.get("gated_link") or {}).get("complete") is False
        or suffix == pid
        or not suffix.isascii()
        or not suffix.isdigit()
        or int(suffix) <= 0
        or not pitch._espn_event(ident["event_id"], ident["competition"])
        or game.get("event_id") != ident["event_id"]
        or game.get("competition") != ident["competition"]
    ):
        return op.skip("unverified_identity")
    if (
        stat not in PARTS
        or stat not in components.SETTLED
        or (stat == "cards" and (not op.number(f.get("line")) or f["line"] >= components.CARDS_MAX_LINE))
        or f.get("component_model") != stat
        or f.get("model_version") != components.VERSION
        or components.MODELS.get(stat) != ("soccer", "count_sum", dict.fromkeys(PARTS[stat][1], 1))
    ):
        return op.skip("unverified_components")
    if (
        f.get("scope") not in ("full_game", "regulation")
        or f.get("history_scope") != "regulation"
        or f.get("extra_time")
        or f.get("settlement_scope", "regulation") != "regulation"
    ):
        return op.skip("regulation_only")

    before = op.ts(f["made_at"])
    rows, proof = _complete(ident, stat, load, before)
    minutes = sum(x[3] for x in rows)
    details = dict(
        scope_protocol=PROTOCOL,
        appearances=len(rows),
        minutes=minutes,
        history_hash=proof,
        components=PARTS[stat][1],
        count_source=PARTS[stat][0],
        minutes_source="fotmob",
        input_cutoff=f["made_at"],
    )
    if len(rows) < 3 or minutes < 90:
        return op.skip("insufficient_complete_appearances", **details)

    # Identical per-minute shrinkage and exposure regimes to the standalone
    # trial. All terms use the SAME appearances, including explicit zero games.
    weights = [0.5 ** (i / 6) for i in range(len(rows))]
    general = [(x[3], w) for x, w in zip(rows, weights)]
    wmin = sum(m * w for m, w in general)
    typical = wmin / sum(weights)
    status = pitch.lineup(facts, before)
    regimes = general
    if status:
        regimes = [(m, w) for m, w in general if (m >= 45) == (status == "start")]
        if not regimes:
            return op.skip("lineup_outside_minutes_history", lineup=status, **details)
        regimes.append((typical, 0.5))
    expected = sum(m * w for m, w in regimes) / sum(w for _, w in regimes)
    rate = (sum(x[2] * w for x, w in zip(rows, weights)) + 180 * sum(x[2] for x in rows) / minutes) / (
        wmin + 180
    )
    clubs = pitch.opponent(game, pid)
    rematches = [x for x in rows if clubs and pitch.opponent(catalog.get(x[1], {}), pid) == clubs]
    adjusted = (540 * rate + 0.5 * sum(x[2] for x in rematches)) / (540 + 0.5 * sum(x[3] for x in rematches))
    if distribution is not None:
        distribution.update(observations=rows, minutes_weights=regimes)
    return op.estimate(
        adjusted * expected,
        rate90=round(90 * rate, 4),
        adjusted90=round(90 * adjusted, 4),
        expected_minutes=round(expected, 3),
        lineup=status or "unconfirmed",
        opponent_matches=len(rematches),
        **details,
    )


def observe(root, sport, doc, *, clock=time.time, budget=0.7):
    if (
        sport != "soccer"
        or budget <= 0
        or os.getenv("SCOUT_SOCCER_COMBINED", "1") != "1"
        or os.getenv("SCOUT_SOCCER_LINKED_MINUTES", "1") != "1"
        or not op.on(sport)
        or root.resolve() != exp.boards.root(sport).resolve()
        or not doc
        or doc.get("sport") != sport
    ):
        return {}
    now, deadline = clock(), time.monotonic() + budget
    if now < op.ts(REGISTERED) or not 0 <= now - op.ts(doc["at"]) <= 300:
        return {}
    if not any(x.get("stat") in PARTS for x in doc["forecasts"].values()):
        return {}
    status, board = exp.boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        return {"board_unavailable": 1}
    facts = exp.research.saved(sport).get("players", {})
    current = exp._read(root / "current-matches.json", 3_000_000, [])
    ids = [(m.get("competition"), m["event_id"]) for m in current]
    freq = Counter(ids)
    matches = {k: m for k, m in zip(ids, current) if freq[k] == 1}
    journals = {False: root}
    if single_offer.enabled():
        journals[True] = single_offer.journal(root)
    tag, work, stats = version(), {k: {} for k in journals}, Counter()
    for offer in board["offers"]:
        if offer.get("stat") not in PARTS or offer.get("promotional"):
            continue
        try:
            single = len(offer["sides"]) == 1
            if (
                single not in journals
                or op.ts(offer["observed_at"]) < op.ts(REGISTERED)
                or not 0 <= now - op.ts(offer["observed_at"]) < exp.boards.MAX_AGE
                or any(v.get("offered", True) is not True for v in offer["sides"].values())
            ):
                continue
            ctx = exp._join(sport, offer, doc, facts, matches, now, single=single)
            if not ctx:
                continue
            f, ps, game = ctx
            key = exp._row(sport, offer, f, game, tag, now, op.skip("not_computed"), single=single)
            work[single].setdefault(op.identity(key), (key, offer, f, ps, game))
        except (KeyError, TypeError, ValueError, AttributeError):
            stats["invalid_publication"] += 1
    queue = []
    for single, items in work.items():
        seen = op.recorded(journals[single], [v[0] for v in items.values()])
        stats.update(eligible=len(items), repeat=len(seen))
        queue.extend((op.ts(v[0]["start"]), single, *v[1:]) for k, v in items.items() if k not in seen)
    checked = exp.research._checked_paths(root.parent, exp.history)
    results = {k: [] for k in journals}
    active, cache = None, {}
    for _, single, o, f, ps, g in sorted(queue, key=lambda c: c[0]):
        if time.monotonic() >= deadline or stats["processed"] >= 96:
            break
        try:
            comp = f["identity"]["competition"]
            if active != comp:
                file = root / comp / "canonical.db"
                if not file.is_file():
                    stats["history_not_local"] += 1
                    continue
                path = checked(comp)
                if path.resolve() != file.resolve():
                    raise ValueError("unexpected store")
                signature = exp.history._file_signature(path)
                catalog = exp._read(path.parent / "matches.json", 5_000_000, {})
                active = comp
            cutoff = f["made_at"]

            def load(player, stat, scope):
                k = (comp, player, stat, scope, cutoff)
                if k not in cache:
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    cache[k] = exp.history._history(str(path), signature, player, stat, scope, cutoff, 40)
                return cache[k]

            dist = {}
            result = project(f, ps, g, catalog, load, distribution=dist)
            result["evidence"]["scope_protocol"] = PROTOCOL
            row = exp._row(sport, o, f, g, tag, now, result, single=single)
            if not single:
                tail.attach(
                    row,
                    tail.triple(f),
                    "minutes_mixture",
                    lambda: tail.soccer(target=row["candidate"], line=row["line"], **dist),
                )
            results[single].append(row)
            stats["processed"] += 1
        except TimeoutError:
            break
        except (ValueError, TypeError, KeyError, RuntimeError, OSError, sqlite3.Error) as exc:
            stats["input_error_" + type(exc).__name__] += 1
            active = None
    stats["queued"] = len(queue) - stats["processed"]
    for single, rows in results.items():
        if rows:
            summary = op.write(journals[single], rows, clock=clock)
            for key, value in summary.items():
                if isinstance(value, int):
                    stats[("single_" if single else "paired_") + key] += value
    return dict(stats)
