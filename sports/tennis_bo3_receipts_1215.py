"""Optional, atomic BO3 controls during the existing expansion feedback pass.

Checks a committed publication against its immutable native payload, local
fixture and current two-sided quote proof. Only the opportunity journal is
written. No settlement reads, network calls, public forecasts or model fits.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from types import SimpleNamespace

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail

from . import expansion_offers as offers
from . import opportunity_expansion as exp
from . import tennis_bo3_terms_1215 as terms
from . import tennis_draw_links
from . import tennis_matchup as native
from .projection_candidates import tennis_bo3_reconciliation_1215 as model

SWITCH = "SCOUT_TENNIS_BO3_RECONCILE"
DISALLOWED = (
    "cancelled",
    "canceled",
    "retirement",
    "retired",
    "walkover",
    "abandoned",
    "void",
    "short_sets",
    "doubles",
    "is_double",
    "no_ad",
    "promotional",
    "boost",
    "live_event",
)


def version():
    return (
        op.version(
            "tennis-bo3-reconciliation-1",
            __file__,
            model.__file__,
            native.__file__,
            exp.__file__,
            exp.history.__file__,
            tennis_draw_links.__file__,
            offers.__file__,
            op.__file__,
            tail.__file__,
            terms.__file__,
        )
        + "-"
        + native.version("sets").split("@")[1]
    )


def _require(ok):
    if not ok:
        raise ValueError("ineligible BO3 evidence")


def _eligible(o, doc, research, matches, near, links, now):
    label, lines = model.MARKETS[o["stat"]]
    game_id = o["event_id"]
    link, mid, kind = o["ud_ids"]
    sides = o["sides"]
    _require(
        o["sport"] == "tennis"
        and o["platform"] == "underdog"
        and o["variant"] == "balanced"
        and o["label"] == label
        and o["line"] in lines
        and o["scope"] == "full_game"
        and link
        and kind == "SoloGame"
        and game_id == "tennis:underdog:" + str(mid)
        and o["player_id"].startswith("tennis:underdog:")
        and o["player_id"].split(":")[-1]
        and set(sides) == {"over", "under"}
        and all(
            v.get("offered", True) is True
            and op.number(v.get("multiplier"))
            and v["multiplier"] > 0
            and not any(v.get(k) for k in DISALLOWED)
            for v in sides.values()
        )
        and o["revision"] == offers.finish({k: v for k, v in o.items() if k != "revision"})["revision"]
    )
    proof = exp._join("tennis", o, doc, research, matches, now)
    _require(proof)
    f, h, game = proof
    comp = game["competition"]
    _require(
        comp in native.LOWER
        and native.LOWER[comp] == o["tour"]
        and offers.tour_label(o["competition"]).startswith(
            "ATP Challenger " if o["tour"] == "atp" else "WTA 125K "
        )
        and f["context_used"]["best_of"] == 3
        and f["history_scope"] == "full_game"
        and f.get("distribution") == "finite-score-dirichlet"
        and f.get("grade")
        and type(f.get("sample")) is int
        and f["sample"] >= exp.forecasts.MIN_GAMES
        and re.fullmatch(r"[a-f0-9]{64}", f["id"])
        and f["p_side"] == f["p_" + f["side"]]
        and not any(d.get(k) for d in (o, game, f, h, h["event"]) for k in DISALLOWED)
        and not (h.get("draw_withdrawn") or h.get("stats_complete") is False)
        and op.ts(o["start"]) == op.ts(game["start"])
        and op.ts(model.REGISTERED) <= op.ts(o["observed_at"]) <= now
        and now + 3 < op.ts(o["observed_at"]) + exp.boards.MAX_AGE
        and op.ts(model.REGISTERED) <= op.ts(f["made_at"]) <= op.ts(doc["at"]) <= now
        and op.ts(o["source_updated_at"]) <= min(op.ts(o["observed_at"]), op.ts(f["made_at"]))
    )
    people = native._binding(o, f, h, game, near, links, now)
    _require(people)
    return o, f, game, people


def _trio(group, tag, now):
    wins = sorted(
        (g for g in group if g[0]["stat"] == "sets_won"), key=lambda g: g[1]["identity"]["player_id"]
    )
    totals = [g for g in group if g[0]["stat"] == "sets_played"]
    _require(len(wins) == 2 and len(totals) == 1)
    group = wins + totals
    people = group[0][3]
    a, b, t = [x[0] for x in group]
    ids = [x[1]["identity"]["player_id"] for x in group]
    _require(
        tuple(ids[:2]) == people
        and all(x[3] == people for x in group)
        and a["player"] == b["opponent"]
        and b["player"] == a["opponent"]
        and a["player"] != b["player"]
        and a["player_id"] != b["player_id"]
        and any(
            ids[i] == ids[2] and all(t[k] == x[k] for k in ("player", "player_id", "opponent"))
            for i, x in enumerate((a, b))
        )
        and all(
            len({o[k] for o, _, _, _ in group}) == 1
            for k in ("platform", "event_id", "tour", "competition", "observed_at", "start")
        )
        and all(len({f[k] for _, f, _, _ in group}) == 1 for k in ("model_version", "made_at"))
        and len({g["event_id"] for _, _, g, _ in group}) == 1
        and all(len({o[k] for o, _, _, _ in group}) == 3 for k in ("offer_id", "revision"))
        and len({o["ud_ids"][0] for o, _, _, _ in group}) == 3
        and len({f["id"] for _, f, _, _ in group}) == 3
    )
    result = model.reconcile(*(f for _, f, _, _ in group))
    batch = op.digest(
        [model.PROTOCOL, tag, people, [(o["offer_id"], o["revision"], f["id"]) for o, f, _, _ in group]]
    )
    rows = []
    for i, (o, f, game, _) in enumerate(group):
        price = result["prices"][i]
        projection = op.estimate(
            price["projection"],
            coherence_protocol=model.PROTOCOL,
            group=batch,
            slot=i,
            players=people,
            provider_match=o["event_id"],
            input_cutoff=f["made_at"],
            book_label=o["label"],
            payout={k: v["multiplier"] for k, v in o["sides"].items()},
            source_updated=o["source_updated_at"],
            quote_key=terms.key(o),
            publication_digest=op.digest(f),
            score_mass=result["score_mass"],
            native_third=result["original_third"],
            implied_third=result["implied_third"],
            distance_squared=result["distance_squared"],
            settlement="completed_bo3_only",
        )
        row = exp._row("tennis", o, f, game, tag, now, projection)
        row["quote_until"] = op.iso(op.ts(o["observed_at"]) + exp.boards.MAX_AGE)
        tail.attach(row, tail.triple(f), "bo3_brier_projection", lambda price=price: tail.triple(price))
        _require(row.get("raw_candidate_over") is not None and not row.get("tail_missing"))
        rows.append(row)
    return rows


def groups(board, doc, research, current, now, tag, deadline):
    counts = Counter((m["competition"], m["event_id"]) for m in current)
    matches = {
        (m["competition"], m["event_id"]): m
        for m in current
        if counts[m["competition"], m["event_id"]] == 1
    }
    near = exp.history.kickoff_filter(current)
    links = tennis_draw_links.checked(board, current, op.iso(now))
    by_game = defaultdict(list)
    for o in board:
        if (
            o.get("platform") == "underdog"
            and o.get("variant") == "balanced"
            and o.get("scope") == "full_game"
            and o.get("stat") in model.MARKETS
        ):
            by_game[o.get("event_id")].append(o)
    for pack in by_game.values():
        if time.monotonic() >= deadline:
            return
        if len(pack) != 3:
            continue
        try:
            group = [_eligible(o, doc, research, matches, near, links, now) for o in pack]
            yield _trio(group, tag, now)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError):
            continue


def _controls(root, rows, proof, deadline):
    """Read three primary keys in one snapshot. Bind the published view back
    to its native model inputs. Only the original ID omitted made_at and the
    optional post-hash payout record. The publication digest checks made_at.
    """
    uri = (root / "forecasts.db").resolve().as_uri() + "?mode=ro"
    source = exp.forecasts
    checked = []
    with closing(sqlite3.connect(uri, uri=True, timeout=0.025)) as con:
        con.execute("BEGIN")
        _require(con.execute("SELECT sport FROM owner LIMIT 2").fetchall() == [("tennis",)])
        for r in rows:
            _require(time.monotonic() < deadline)
            ev = r["evidence"]
            _require(proof["observed"] == ev["quote_observed"])
            stamps = proof["lines"][ev["quote_key"]]
            _require(
                set(stamps) == {"over", "under"}
                and min(map(op.ts, stamps.values())) == op.ts(ev["source_updated"])
                and max(map(op.ts, stamps.values())) <= min(op.ts(r["quote_at"]), op.ts(r["baseline_at"]))
            )
            oid = r["locator"]
            db = con.execute(
                """SELECT offer_key,competition,event_id,start,payload
                            FROM forecasts WHERE id=? AND length(payload)<=250000""",
                (oid,),
            ).fetchone()
            _require(
                db
                and db[0] == op.digest(["tennis", "underdog", r["offer"], r["revision"]])
                and db[1] + ":" + db[2] == r["event"]
                and op.ts(db[3]) == op.ts(r["start"])
            )
            saved = json.loads(db[4])
            payout = saved.pop(source.PAYOUT_CAPTURE_KEY, None)
            _require(
                saved["id"]
                == oid
                == source.digest({k: v for k, v in saved.items() if k not in ("id", "made_at")})
                and op.digest({k: v for k, v in saved.items() if k != "inputs"}) == ev["publication_digest"]
                and r["ref"] == op.digest(["tennis", oid])
            )
            if payout is not None:
                _require(
                    payout["multipliers"] == ev["payout"]
                    and payout["line_type"] == "balanced"
                    and payout["side"] == ev["baseline_side"]
                    and payout["platform"] == "underdog"
                )
            checked.append(
                dict(r, evidence=dict(ev, side_updates=stamps, unboosted=True, native_checked=True))
            )
    return checked


def _seal(root, rows, clock, deadline, proof=None):
    """All three receipts or none, even at deadline or if one offer was previously seen."""
    if (
        len(rows) != 3
        or len({r["evidence"]["group"] for r in rows}) != 1
        or {r["evidence"]["slot"] for r in rows} != {0, 1, 2}
    ):
        return "invalid_group"
    if shutil.disk_usage(root).free < op.MIN_FREE:
        return "disk_reserve"
    end = min(op._deadline(row) for row in rows)
    if clock() + 2 >= end or time.monotonic() >= deadline:
        return "late"
    try:
        if proof is None:
            proof = exp._read(root / terms.FILE, terms.LIMIT, {})
        rows = _controls(root, rows, proof, deadline)
    except (ValueError, TypeError, KeyError, AttributeError, OSError, sqlite3.Error, ArithmeticError):
        return "unverified_control"
    # Do not create a database if the regular opportunity worker has not initialized it.
    uri = (root / op.FILE).resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.06)) as con:
        con.execute("BEGIN IMMEDIATE")
        pages = con.execute("PRAGMA page_count").fetchone()[0]
        size = con.execute("PRAGMA page_size").fetchone()[0]
        if size * pages >= op.CAP * 0.8:
            return "reserve_full"
        for row in rows:
            if time.monotonic() >= deadline:
                return "deferred"
            status = op._freeze(con, row, clock)
            if status != "forecast":
                return status
        if clock() >= end or time.monotonic() >= deadline:
            return "late"
        con.commit()
    return "sealed_trios"


def observe(root, sport, doc, *, clock=time.time, budget=0.20):
    if (
        sport != "tennis"
        or os.getenv(SWITCH, "1") != "1"
        or not op.on(sport)
        or budget <= 0
        or not doc
        or doc.get("sport") != sport
        or root.resolve() != exp.boards.root(sport).resolve()
        or not (root / op.FILE).is_file()
    ):
        return {}
    now, deadline = clock(), time.monotonic() + budget
    if now < op.ts(model.REGISTERED) or not 0 <= now - op.ts(doc["at"]) <= exp.boards.MAX_AGE:
        return {}
    status, board = exp.boards.board(SimpleNamespace(query={"sport": sport}))
    if status != 200:
        return {"board_unavailable": 1}
    proof = exp._read(root / terms.FILE, terms.LIMIT, {})
    source = board.get("sources", {}).get("underdog") or {}
    if (
        not proof
        or not source.get("ok")
        or source.get("carried")
        or source.get("checked_at") != proof.get("observed")
    ):
        return {"missing_source_proof": 1}
    current = exp._read(root / "current-matches.json", 3000000, [])
    research = exp.research.saved(sport).get("players", {})
    pending = list(groups(board["offers"], doc, research, current, now, version(), deadline))
    seen = op.recorded(root, [r for group in pending for r in group])
    stats = Counter(eligible_trios=len(pending))
    for pack in pending:
        if time.monotonic() >= deadline:
            break
        if any(op.identity(r) in seen for r in pack):
            stats["prior_offer"] += 1
            continue
        stats[_seal(root, pack, clock, deadline, proof)] += 1
    return dict(stats)
