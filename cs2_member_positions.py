"""CS2 comparison on the card. Never feed the alternate mean back into a grade."""
import os
import time

import picklog
from forecast_feedback import opportunity as op


# The grading version this worker runs. It was a fixed tag, so perf-3 on 2026-12-22 took the comparison off every card.
BASE = picklog.MODEL_VERSION
# Hash of the comparison's own files (cs2_veto_marginals.version); a change to one of them needs the new value here, or the
# comparison leaves every card. 2026-12-22: cs2_rounds.py also accepts perf-cm3, the arithmetic is the same.
MODEL = "cs2-mr12-positions-1@284d93be2e03800a68e5"


def enabled():
    return (os.getenv("SCOUT_CS2_POSITION_DISPLAY", "1") == "1"
            and os.getenv("SCOUT_CS2_POSITION_TRIAL", "1") == "1" and op.on("cs2"))


def capture(row, offer, points):
    """Only take the exact result produced in this grade's worker, never another worker's row."""
    if not enabled() or row.get("graded_model") != BASE:
        return
    for p in points:
        if (p.get("version") != BASE or p.get("candidate_version") != MODEL
                or p.get("sport") != "cs2" or p.get("period") != "maps12" or p.get("stat") != "kills"
                or p.get("variant") != "standard" or p.get("sides_offered") != ["over", "under"]
                or p.get("missing") or not op.number(p.get("candidate")) or p["candidate"] < 0
                or p.get("baseline") != row.get("proj") or p.get("line") != row.get("graded_line")
                or p.get("player") != str(row.get("player_id"))
                or p.get("offer") != str(offer.get("market_id") or offer.get("id"))
                or p.get("platform") != row.get("book")):
            continue
        import workspace_api
        row["_map_total"] = dict(model=MODEL, base=BASE, total=p["candidate"],
                                 rev=workspace_api.offer_rev(dict(offer, book=row["book"])),
                                 expires=min(op.ts(p["start"]), op.ts(p["quote_at"]) + 1800))
        return


def comparison(board, x, rec):
    """A moved price or stale card snapshot must not inherit another offer's comparison."""
    row = board.get(x.get("id")) or {}
    c = row.get("_map_total")
    if not c or not enabled():
        return None
    sc, offer = rec["scout"], rec["offer"]
    if (c.get("model") != MODEL or c.get("base") != BASE or sc.get("model_version") != BASE
            or not op.number(c.get("expires")) or time.time() >= c["expires"]
            or not op.number(c.get("total")) or not op.number(sc.get("projection"))
            or offer.get("revision") != c.get("rev") or x.get("prop") != "kills"
            or (x.get("scope") or "12") != "12" or x.get("maps_known") or x.get("alt")
            or x.get("odds_type") not in (None, "standard")
            or not offer["over"]["offered"] or not offer["under"]["offered"]
            or sc.get("side") not in ("over", "under") or sc.get("hold") or sc.get("chance_withheld")
            # sel-1 withholds letters on kills, but explicitly preserves research
            # totals. Fail closed on contradictory held decisions.
            or (sc.get("letter_held") and (sc.get("grade") or sc.get("units") != 0))
            or x.get("unavailable") or rec["state"]["kind"] != "ok"
            or any(x.get(k) != row.get(k) for k in (
                "book", "graded_model", "graded_line", "graded_at", "player_id", "match_start",
                "settle_slug", "proj", "side"))):
        return None
    return {"total": c["total"], "model": MODEL}
