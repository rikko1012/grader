"""Resolve a first prediction only from a verified, identical sporting outcome.

An offer can be repriced before lock. The settlement queue follows the last
forecast and the experiment retains the first. A different input hash is
never itself evidence of a match. Require both immutable prospective receipts,
the exact participant and event proof and an independent settlement of the
ORIGINAL offer using the same official revisions. No rewrites or payout use.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, nullcontext

from forecast_feedback import opportunity as op

from . import forecast, settle
from .opponent_trials import reference


def _verified(row, sport, original, expected, receipt):
    f = json.loads(row)
    ident = f["identity"]
    shadow = f["shadow"]
    o = shadow["offer"]
    q, digest, observed = forecast.quote_of(o, f["forecast_at"])
    made = op.ts(f["forecast_at"])
    if (
        f["sport"] != sport
        or o["sport"] != sport
        or f["inputs_hash"] != expected
        or f["evidence"] != "prospective"
        or f["availability_mode"] != "observed"
        or f["status"] != "ok"
        or shadow["clock"] != "wall"
        or not q["fresh"]
        or q != f["quote"]
        or f["quote_hash"] != digest
        or observed != f["quote_known_at"]
        or op.ts(f["inputs_known_through"]) > made
        or not made <= op.ts(f["captured_at"]) < min(op.ts(f["start_at"]), op.ts(ident["source_start"]))
        or settle.identity_problem(o, ident, at=f["forecast_at"])
        or ident["event_id"] != f["event_id"]
        or ident["player_id"] != f["player_id"]
        or list(reference(f)) != original
        or any(o[k] != receipt["provider_" + k] for k in ("event_id", "player_id"))
        or any(q[k] != receipt[k] for k in ("platform", "offer_id", "scope", "stat", "line"))
        or q["start"] != f["start_at"]
        or receipt["side"] not in q["sides"]
    ):
        raise ValueError("forecast evidence differs")
    return f


def confirms(root, sport, link, receipt, end_time, *, sources=None):
    path = root / forecast.DB_NAME
    old = link["inputs"]
    new = receipt["shadow"].get("forecast_inputs_hash")
    if (
        not old
        or not new
        or old == new
        or not path.is_file()
        or time.monotonic() >= end_time
        or receipt.get("settle_version") != settle.VERSION
        or receipt.get("sport") != sport
    ):
        return False
    try:
        # The offer index restricts both reads to one book and native offer.
        # No table scan or selection of an arbitrary matching revision.
        db = (nullcontext(sources.forecasts()) if sources else
              closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.02)))
        with db as con:
            con.set_progress_handler(lambda: int(time.monotonic() >= end_time), 1000)
            data = con.execute(
                """SELECT inputs_hash,payload FROM forecasts INDEXED BY forecast_offer
                        WHERE sport=? AND platform=? AND offer_id=? AND inputs_hash IN (?,?)
                        AND status='ok' LIMIT 3""",
                (sport, receipt["platform"], receipt["offer_id"], old, new),
            ).fetchall()
        if len(data) != 2 or len(dict(data)) != 2:
            return False
        found = dict(data)
        before, after = (_verified(found[key], sport, link["identity"], key, receipt) for key in (old, new))
        if (
            op.ts(before["captured_at"]) > op.ts(after["captured_at"])
            or op.ts(before["forecast_at"]) > op.ts(after["forecast_at"])
            or time.monotonic() >= end_time
        ):
            return False
        # Reuse the official settlement code on the exact retained quote. A
        # missing box, a later correction or a difference in the rules fails closed.
        checked = settle.settle_from_history(
            root,
            before["shadow"]["offer"],
            before["identity"],
            receipt["side"],
            settled_at=receipt["settled_at"],
            event_reader=sources.event if sources else None,
        )
        return checked["status"] in settle.DECIDED and all(
            checked.get(k) == receipt.get(k)
            for k in (
                "status",
                "outcome",
                "value",
                "reason",
                "rule",
                "rule_basis",
                "rule_ref",
                "revisions",
                "rules_applied",
                "participation",
                "participation_facts",
            )
        )
    except (KeyError, AttributeError, TypeError, ValueError, IndexError, OverflowError, sqlite3.Error, OSError):
        return False
