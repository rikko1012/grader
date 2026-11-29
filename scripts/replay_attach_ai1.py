"""ai-1 replay (SPORTS_ATTACH_IDENTITY): how many board quotes would lose (or change) their attached forecast.

Read-only on the canonical store (opened mode=ro). Mirrors the attach step of sports/snapshots.build for the current
slate: for each (current offer, model) the old rule's winning forecast is found; it is counted as MOVED when it was
attached through an older offer revision whose game or player differs from the forecast's. For a moved key the
script also reports whether another older-revision forecast of the same model would take its place under ai-1.

  python scripts/replay_attach_ai1.py nba nfl [--now 2026-11-29T01:30:00Z] [--db <canonical.db>]
Run in the scout-sports-api Shell (the store is on that disk); never on a downloaded production database."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def replay(con, league, now):
    from sports import snapshots as S
    from sports.contracts import parse_utc
    horizon = (parse_utc(now) + timedelta(days=S.SLATE_DAYS[league])).strftime("%Y-%m-%dT%H:%M:%SZ")
    keep = (parse_utc(now) - timedelta(hours=S.STARTED_KEEP_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    events = sorted(e.event_id for _, e, _ in S._latest(con, "event", "league = ?", [league], now)
                    if e.start_source == "espn" and e.start_utc and keep <= e.start_utc <= horizon
                    and e.status != "cancelled")
    offers = [(rid, o) for rid, o, _ in S._slate_offers(con, league, events, now)
              if o.event_id in set(events) and o.availability == "open"]
    revs = S._offer_revisions(con, league, now, events)
    by_rid = {rid: o for rid, o in offers}
    by_ident = {(o.platform, o.offer_id): (rid, o) for rid, o in offers}
    best = {False: {}, True: {}}
    for fc in S._all_forecasts(con, league, now, events):
        for orid in fc.offer_snapshot_ids:
            if orid in by_rid:
                crid, via_rev, same = orid, False, True
            else:
                r = revs.get(orid)
                cur = by_ident.get((r[0], r[1])) if r else None
                if cur is None:
                    continue
                crid, co = cur
                if not (co.line == fc.line and co.stat == fc.stat and co.scope == fc.scope
                        and tuple(sorted(co.offered_sides())) == tuple(sorted(fc.sides_available))):
                    continue
                via_rev, same = True, co.event_id == fc.event_id and co.player_id == fc.player_id
            for on in (False, True):
                if on and not same:
                    continue
                k = (crid, fc.model_version)
                if k not in best[on] or fc.forecast_at > best[on][k][0].forecast_at:
                    best[on][k] = (fc, via_rev)
    moved = [k for k, (fc, _) in best[False].items() if (best[True].get(k) or (None,))[0] is not fc]
    by_model = {}
    for k in moved:
        by_model[k[1]] = by_model.get(k[1], 0) + 1
    return {"league": league, "as_of": now, "current_offers": len(offers), "attached_keys_off": len(best[False]),
            "moved": len(moved), "moved_to_no_forecast": sum(1 for k in moved if k not in best[True]),
            "moved_to_another_forecast": sum(1 for k in moved if k in best[True]), "moved_by_model": by_model,
            "examples": [{"record_id": k[0], "model": k[1], "forecast_id": best[False][k][0].forecast_id,
                          "forecast_player": best[False][k][0].player_id, "offer_player": by_rid[k[0]].player_id,
                          "forecast_event": best[False][k][0].event_id, "offer_event": by_rid[k[0]].event_id}
                         for k in moved[:10]]}


def main(argv=None):
    from sports import store
    from sports.contracts import now_utc
    ap = argparse.ArgumentParser(prog="python scripts/replay_attach_ai1.py")
    ap.add_argument("leagues", nargs="*", default=["nba", "nfl"])
    ap.add_argument("--now")
    ap.add_argument("--db")
    a = ap.parse_args(argv)
    con = store.connect(a.db, read_only=True)
    try:
        out = [replay(con, lg, a.now or now_utc()) for lg in a.leagues]
    finally:
        con.close()
    print(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    main()
