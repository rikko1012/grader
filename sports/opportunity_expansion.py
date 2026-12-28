"""Bounded post-publication worker for soccer and tennis. No forecast-store writes."""
from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from forecast_feedback import opportunity as op, single_offer
from forecast_feedback import tail_probability as tail
from . import expansion_board as boards, expansion_forecasts as forecasts
from . import expansion_history as history, expansion_research as research
from .expansion import COMPETITIONS
from .projection_candidates import opportunity_soccer, opportunity_tennis


def version(sport):
    engine = opportunity_soccer if sport == "soccer" else opportunity_tennis
    extra = [] if sport == "soccer" else [Path(engine.__file__).with_name("tennis.py"),
                                           Path(__file__).with_name("expansion_formats.py")]
    from .model import soccer_bridge, tennis_bridge
    bridge = soccer_bridge if sport == "soccer" else tennis_bridge
    if bridge.enabled():
        extra.append(bridge.__file__)
    return op.version(sport + "-exposure-1", __file__, op.__file__, engine.__file__, tail.__file__, *extra)


def _read(path, size, fallback):
    if not path.is_file() or path.stat().st_size > size:
        return fallback
    return json.loads(path.read_text(encoding="utf-8"))


def _join(sport, o, doc, research_doc, matches, now, *, single=False):
    if single:
        if (o.get("single_checked") is not True or not single_offer.offered(sport, o.get("platform"), o)
                or not 0 <= now - op.ts(o["observed_at"]) < boards.MAX_AGE):
            return None
    elif set(o.get("sides") or {}) != {"over", "under"}:
        return None
    if (o.get("sport") != sport
            or (o["platform"], o["variant"]) not in {("prizepicks", "standard"),
                                                     ("underdog", "balanced"), ("underdog", "standard")}
            or not 0 <= now - op.ts(o["observed_at"]) <= 1800):
        return None
    f = doc["forecasts"].get(forecasts.offer_key(o))
    if (not f or f.get("archived") or f.get("doubles_model") or f.get("side") not in o["sides"]
            or any(f.get(k) != o[k] for k in ("sport", "platform", "offer_id", "start", "line", "stat", "scope"))
            or f.get("offer_revision") != o["revision"]):
        return None
    facts = research_doc.get(research.key(o)) or {}
    ident = f.get("identity") or {}
    comp = ident.get("competition")
    game = matches.get((comp, ident.get("event_id")))
    if (not game or game.get("status") != "scheduled" or not ident.get("player_id")
            or (COMPETITIONS.get(comp) or ("",))[0] != sport or ident != facts.get("identity")
            or facts.get("error") or (facts.get("gated_link") or {}).get("complete") is False
            or not op.ts(single_offer.REGISTERED if single else op.REGISTERED) <= op.ts(f["made_at"]) <= now
            or not now + 3 < min(op.ts(f["start"]), op.ts(game["start"]))):
        return None
    return f, facts, game


def _row(sport, o, f, game, version_id, cutoff, result, *, single=False):
    ident = f["identity"]
    start = min((game["start"], f["start"]), key=op.ts)
    # A skipped session can be shared between multiple lines. Copy the offer
    # details so a later quote cannot rewrite an earlier abstention in memory.
    result = dict(result, evidence=dict(result["evidence"]))
    result["evidence"].update(variant=o["variant"], sides=sorted(o["sides"]), quote_observed=o["observed_at"],
                              quote_start=o["start"], scheduled=game["start"], baseline_side=f["side"])
    row = op.prediction(sport=sport, event=ident["competition"] + ":" + str(ident["event_id"]),
                         player=ident["player_id"], stat=f["stat"], period=f["scope"], platform=f["platform"],
                         offer=f["offer_id"], revision=f["offer_revision"], line=f["line"], base=f["projection"],
                         model=f["model_version"], variant=version_id, baseline_at=f["made_at"],
                         known=op.iso(cutoff), start=start, ref=f["id"], result=result, locator=f["id"],
                         quote=None if single else (o["variant"], o["sides"], o["observed_at"]))
    if single:
        return single_offer.tag(row, o, o["observed_at"], boards.MAX_AGE)
    return row


def _outputs(root, sport, doc, now, deadline, counts, *, single=False, all_courts=False):
    if not doc or doc.get("sport") != sport or not 0 <= now - op.ts(doc["at"]) <= 300:
        return []
    status, board = boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        counts["board_unavailable"] += 1
        return []
    facts_by_offer = research.saved(sport).get("players", {})
    current = _read(root / "current-matches.json", 3_000_000, [])
    keys = [(m.get("competition"), m["event_id"]) for m in current]
    duplicates = Counter(keys)
    matches = {k: m for k, m in zip(keys, current) if duplicates[k] == 1}
    version_id = version(sport)
    if all_courts:
        if sport != "tennis" or single or now < op.ts(opportunity_tennis.ALL_REGISTERED):
            return []
        version_id = version_id.replace("tennis-exposure-1@", "tennis-all-courts-1@", 1)
        if not version_id.startswith("tennis-all-courts-1@"):
            raise ValueError("all-court comparison needs a separate version")
    linked_version = version_id.replace("soccer-exposure-1@", "soccer-linked-minutes-1@", 1)
    candidates = {}
    for offer in board["offers"]:
        try:
            pair = _join(sport, offer, doc, facts_by_offer, matches, now, single=single)
            if pair:
                f, facts, game = pair
                if all_courts and op.ts(f["made_at"]) < op.ts(opportunity_tennis.ALL_REGISTERED):
                    continue
                use_link = sport == "soccer" and opportunity_soccer.linked_minutes(f, facts, now)
                trial = linked_version if use_link else version_id
                record = _row(sport, offer, f, game, trial, now, op.skip("not_computed"), single=single)
                candidates.setdefault(op.identity(record), (offer, f, facts, game, record))
        except (KeyError, TypeError, ValueError):
            counts["invalid_publication"] += 1
    seen = op.recorded(single_offer.journal(root) if single else root, [v[-1] for v in candidates.values()])
    counts.update(eligible=len(candidates), repeat=len(seen))
    checked = research._checked_paths(root.parent, history)
    rows, simulations, cache = [], {}, {}
    cutoff = op.iso(now)

    def history_loader(player, stat, scope):
        k = (comp, player, stat, scope)
        if k not in cache:
            if time.monotonic() >= deadline:
                raise TimeoutError("history budget")
            cache[k] = history._history(str(path), signature, player, stat, scope, cutoff, 40)
        return cache[k]

    # Work through near starts first. Seen offers cost no history reads on later passes.
    catalog, active = {}, None
    for k, (o, f, facts, game, record) in sorted(candidates.items(), key=lambda x: op.ts(x[1][-1]["start"])):
        if k in seen:
            continue
        if time.monotonic() >= deadline or len(rows) >= 150:
            break
        try:
            comp = f["identity"]["competition"]
            if active != comp:
                if not (root / comp / "canonical.db").is_file():
                    counts["history_not_local"] += 1
                    continue
                path = checked(comp)
                if path.resolve() != (root.resolve() / comp / "canonical.db"):
                    raise ValueError("unexpected store")
                signature = history._file_signature(path)
                catalog = _read(path.parent / "matches.json", 5_000_000, {})
                active = comp
            dist = {}
            if sport == "soccer":
                result = opportunity_soccer.project(f, facts, game, catalog, history_loader, now,
                                                    distribution=dist)
            else:
                event = (comp, game["event_id"])
                if event not in simulations:
                    simulations[event] = opportunity_tennis.simulate(
                        f, game, catalog, history_loader, now, all_courts=all_courts)
                result = opportunity_tennis.projection(f, simulations[event], distribution=dist)
                if all_courts:
                    result = dict(result, evidence=dict(result["evidence"],
                                                        scope_protocol=opportunity_tennis.ALL_PROTOCOL))
            pair = _row(sport, o, f, game, record["candidate_version"], now, result, single=single)
            if not single:
                if sport == "tennis":
                    tail.attach(pair, tail.triple(f), "match_simulation",
                                lambda: tail.from_counts(Counter(float(x) for x in dist["ys"]), pair["line"]))
                else:
                    tail.attach(pair, tail.triple(f), "minutes_mixture",
                                lambda: tail.soccer(target=pair["candidate"], line=pair["line"], **dist))
            rows.append(pair)
        except TimeoutError:
            break
        except (ValueError, TypeError, KeyError, RuntimeError, OSError, sqlite3.Error) as exc:
            counts["input_error_" + type(exc).__name__] += 1
            active = None
    counts["queued"] = len(candidates) - len(seen) - len(rows)
    return rows


def _reviews(root, sport, now, *, single=False):
    due = op.due(single_offer.journal(root) if single else root, sport, limit=64, clock=lambda: now)
    results, checked = [], []
    if not due:
        return results, checked
    with closing(sqlite3.connect((root / "forecasts.db").resolve().as_uri() + "?mode=ro",
                                 timeout=.05, uri=True)) as con:
        for ref, native in due:
            if op.digest([sport, native]) != ref:
                continue
            saved = con.execute("""SELECT f.payload,r.payload FROM forecasts f JOIN reviews r ON f.id=r.forecast_id
                                    WHERE f.id=? ORDER BY r.rowid DESC LIMIT 1""", (native,)).fetchone()
            checked.append(ref)
            if not saved:
                continue
            try:
                f, review = map(json.loads, saved)
                if (f.get("sport") != sport or f["id"] != native or review["forecast_id"] != native
                        or op.ts(review["known_at"]) > now or not review.get("result_ids")):
                    continue
                actual = review["actual"]
                void = actual is None and review.get("participation") == ["did_not_play"]
                if actual is not None and (not op.number(actual) or review.get("participation") != ["played"]):
                    continue
                results.append(op.resolution(sport, native, actual, review["known_at"],
                                             void=void, pending=actual is None and not void))
            except (KeyError, TypeError, ValueError):
                continue
    return results, checked


def observe(root, sport, doc, *, clock=time.time, budget=.8, single=False):
    if budget <= 0 or (single and not single_offer.enabled()):
        return {}
    if sport not in {"soccer", "tennis"} or not op.on(sport) or root.resolve() != boards.root(sport).resolve():
        return {}
    now, counts = clock(), Counter()
    deadline = time.monotonic() + budget
    journal = single_offer.journal(root) if single else root
    reviews, checked = _reviews(root, sport, now, single=single)
    result = op.write(journal, outcomes=reviews, checked=checked, clock=clock)
    if result.get("paused"):
        return result
    rows = _outputs(root, sport, doc, now, deadline, counts, single=single)
    return {**result, **counts, **op.write(journal, rows, clock=clock)}


def observe_all_courts(root, sport, doc, *, clock=time.time, budget=1.5):
    """Independent same-offer alternative. The shared native reference settles both arms."""
    import os
    if (budget <= 0 or sport != "tennis" or os.getenv("SCOUT_TENNIS_ALL_COURTS", "1") != "1"
            or not op.on(sport) or root.resolve() != boards.root(sport).resolve()):
        return {}
    now, counts = clock(), Counter()
    if now < op.ts(opportunity_tennis.ALL_REGISTERED):
        return {}
    rows = _outputs(root, sport, doc, now, time.monotonic() + budget, counts, all_courts=True)
    return {**counts, **op.write(root, rows, clock=clock)}
