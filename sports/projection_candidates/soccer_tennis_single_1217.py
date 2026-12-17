"""Fresh single-sided Underdog point comparisons after publication.

Independent of two-sided trials and member grading. The existing one-sided
observer owns outcomes, corrections and voids in its own journal. Current
and carried baseline cohorts cannot be pooled or scored as wagers.
"""
from __future__ import annotations

from collections import Counter
import os
import sqlite3
import time
from types import SimpleNamespace

from forecast_feedback import opportunity as op, single_offer as single
from .. import expansion_offers as adapters, opportunity_expansion as exp
from . import soccer_tennis_capture_1217 as paired


REGISTERED = "2026-12-17T14:02:00Z"
DESIGN = {
    "parent": single.PROTOCOL,
    "model_spec": paired.PROTOCOL,
    "clock": "Live scheduled match, fresh publication and quote observed after registration. No backfill.",
    "eligibility": "Exactly one verified non-promotional Underdog side. Exact native revision and offered side.",
    "arms": "Separate new and still-open carried controls. Use only information available at native issue.",
    "outcome": "Paired point error and bias by version, offered side, sport, stat and period, clustered by event.",
    "abstentions": "Retain the native control on missing projections. Report voids, pushes and missing reasons.",
    "limits": "No probability, opposite-price inference, staking, entry return or promotion.",
}
PROTOCOL = op.digest([REGISTERED, DESIGN])
MAX_ROWS = 64
MAX_SCAN = 256
SWITCH = "SCOUT_SINGLE_ROLES_1217"


def _versions(sport, policy):
    base = paired._version(sport, policy)
    source = op.version("single-roles", __file__, single.__file__, adapters.__file__)
    prefix = base.split("@", 1)[0] + "-single-"
    return {name: prefix + name + "@" + op.digest([base, source, PROTOCOL, name])[:20]
            for name in ("new", "carried")}


def _offer(o, now):
    """Validate the exact supplied terms again, including the price revision."""
    if o.get("single_checked") is not True or not single.offered(o["sport"], o["platform"], o):
        return False
    observed = op.ts(o["observed_at"])
    if (observed < op.ts(REGISTERED) or not 0 <= now - observed < exp.boards.MAX_AGE
            or any(o.get(k) and op.ts(o[k]) > now for k in ("source_updated_at", "known_at"))):
        return False
    source = {k: v for k, v in o.items() if k != "revision"}
    return adapters.finish(source)["revision"] == o["revision"]


def _queue(root, journal, sport, offers, doc, now, stats, deadline, offset):
    current = exp._read(root / "current-matches.json", 3_000_000, [])
    keys = [(m.get("competition"), m.get("event_id")) for m in current]
    counts = Counter(keys)
    matches = {k: m for k, m in zip(keys, current) if counts[k] == 1}
    facts = exp.research.saved(sport).get("players", {})
    if sport == "tennis":
        links = paired.native.tennis_draw_links.checked(offers, current, op.iso(now))
        near = exp.history.kickoff_filter(current)
    # Rotate the starting point on large slates. Reserve most of the slice
    # for the actual history reads, simulations and the pregame commit.
    pending, versions = {}, {}
    for index in range(min(len(offers), MAX_SCAN)):
        if time.monotonic() >= deadline:
            break
        o = offers[(offset + index) % len(offers)]
        stats["visited"] += 1
        try:
            if len(o.get("sides") or {}) != 1:
                continue
            if sport == "soccer":
                if o["scope"] not in ("regulation", "full_game") or o["stat"] not in paired.soccer.MARKETS:
                    stats["unsupported_market"] += 1
                    continue
            elif o["stat"] not in paired.tennis.MARKETS.get(o["scope"], ()):
                stats["unsupported_market"] += 1
                continue
            if not _offer(o, now):
                stats["ineligible_quote"] += 1
                continue
            join = exp._join(sport, o, doc, facts, matches, now, single=True)
            if not join:
                stats["missing_native_join"] += 1
                continue
            f, context, game = join
            issued = op.ts(f["made_at"])
            if (issued > op.ts(doc["at"]) or any(game.get(k) and op.ts(game[k]) > now
                                                  for k in ("observed_at", "known_at"))):
                stats["invalid_clock"] += 1
                continue
            if sport == "tennis":
                people = paired.native._binding(o, f, context, game, near, links, now)
                policy = "bo3"
            else:
                people = paired._soccer_binding(o, f, context, game, now)
                policy = paired.soccer.verified_scope(f)
            if not people:
                stats["unverified_fixture_or_scope"] += 1
                continue
            if policy not in versions:
                versions[policy] = _versions(sport, policy)
            cohort = "new" if issued >= op.ts(REGISTERED) else "carried"
            other = "carried" if cohort == "new" else "new"
            version = versions[policy]
            shell = exp._row(sport, o, f, game, version[cohort], now, op.skip("not_computed"), single=True)
            # A later revision cannot create a second comparison just by
            # crossing the registration date. Identity excludes the revision.
            alternate = dict(shell, candidate_version=version[other])
            key = tuple(sorted((op.identity(shell), op.identity(alternate))))
            pending.setdefault(key, (shell, alternate, o, f, game, people, cohort))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            stats["invalid_publication"] += 1
    stats["scan_deferred"] = len(offers) - stats["visited"]
    seen = op.recorded(journal, [row for value in pending.values() for row in value[:2]])
    queue = [v for keys, v in pending.items() if seen.isdisjoint(keys)]
    stats.update(eligible=len(pending), repeat=len(pending) - len(queue))
    return sorted(queue, key=lambda v: (op.ts(v[0]["start"]), v[6] == "carried", v[0]["event"], v[5], v[3]["made_at"]))


def _estimate(root, checked, sport, game, people, f, now, deadline, catalogs, pages, cache):
    comp = game["competition"]
    local = root / comp / "canonical.db"
    if not local.is_file():
        return None, "history_not_local"
    path = checked(comp)
    if path.resolve() != local.resolve():
        raise ValueError("unexpected competition store")
    sig = exp.history._file_signature(path)
    key = (comp, game["event_id"], people, f["made_at"], sig, None if sport == "tennis" else f["stat"])
    if key not in cache:
        if comp not in catalogs:
            catalogs.clear()
            catalogs[comp] = exp._read(path.parent / "matches.json", 5_000_000, {})
        with exp.research._research_reader(exp.history, path, sig) as con:
            data = paired._inputs(con, path, sig, sport, game, people, f, now, catalogs[comp], deadline, pages)
        if exp.history._file_signature(path) != sig:
            return None, "changed_history"
        cache.clear()  # sorted by event and player, never retain a full slate
        cache[key] = data
    data = cache[key]
    if data is None:
        return None, "changed_fixture"
    result, _ = paired.tennis.project(f, data) if sport == "tennis" else paired.soccer.project(f, *data)
    return result, None


def observe(root, sport, doc, *, clock=time.time, budget=.6):
    if (sport not in paired.SWITCH or not doc or doc.get("sport") != sport or budget <= 0
            or os.getenv(SWITCH, "1") != "1" or os.getenv(paired.SWITCH[sport], "1") != "1"
            or not op.on(sport) or not single.enabled() or root.resolve() != exp.boards.root(sport).resolve()):
        return {}
    now, deadline = clock(), time.monotonic() + budget
    if op.ts(doc["at"]) < op.ts(REGISTERED):
        return {}
    if not 0 <= now - op.ts(doc["at"]) <= 300:
        return {"stale_publication": 1}
    status, board = exp.boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        return {"board_unavailable": 1}
    if not any(len(o.get("sides") or {}) == 1 for o in board["offers"]):
        return {"no_single_offers": 1}
    journal = single.journal(root)
    file = journal / op.FILE
    # Leave the original worker and timing evidence room as this supplement fills.
    if file.exists() and file.stat().st_size >= op.CAP * .70:
        return {"reserve_full": 1}
    stats, rows, catalogs, pages, cache = Counter(), [], {}, {}, {}
    # Resumable, bounded scan. An older worker can exhaust its entire time
    # joining thousands of offers and write none. This cursor is scoped to
    # this module alone, never used by result/correction readers.
    name = sport + ":single-roles-1217"
    offset = op.cursor(journal, name)
    queue = _queue(root, journal, sport, board["offers"], doc, now, stats, deadline - .6 * budget, offset)
    stats["join_ms"] = int((time.monotonic() - (deadline - budget)) * 1000)
    checked = exp.research._checked_paths(root.parent, exp.history)
    stop = deadline - min(.1, budget / 5)
    for shell, _, o, f, game, people, cohort in queue:
        if time.monotonic() >= stop or len(rows) >= MAX_ROWS:
            break
        try:
            result, reason = _estimate(root, checked, sport, game, people, f, now, stop, catalogs, pages, cache)
            if reason:
                stats[reason] += 1
                continue
            # No over/under pricing, implicit side, tail scoring or stake fields.
            evidence = {k: v for k, v in result["evidence"].items()
                        if k not in ("hold_probability", "serve_point_win", "baseline_observed_over_under_push")}
            evidence.update(scope_protocol=PROTOCOL, cohort=cohort, input_cutoff=f["made_at"])
            row = exp._row(sport, o, f, game, shell["candidate_version"], now,
                           dict(result, evidence=evidence), single=True)
            rows.append(row)
        except TimeoutError:
            break
        except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError, OSError,
                sqlite3.Error, RuntimeError) as exc:
            stats["input_error_" + type(exc).__name__] += 1
    remaining = deadline - time.monotonic()
    cursor = None
    if stats["visited"] and (offset or stats["scan_deferred"]):
        cursor = (name, offset + stats["visited"])
    if (rows or cursor) and remaining > 0:
        for key, value in op.write(journal, rows, cursor=cursor, clock=clock, budget=min(.1, remaining)).items():
            stats[key] = value
    stats["queued"] = len(queue) - stats["forecast"] - sum(
        n for k, n in stats.items() if k.startswith("missing:")
    )
    stats["elapsed_ms"] = int((time.monotonic() - (deadline - budget)) * 1000)
    return dict(stats)
