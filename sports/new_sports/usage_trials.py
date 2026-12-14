"""Independent workload estimates for signed and exposure-limited markets.

These compare with the card's history-p1 estimate only. They never identify it
as a production forecast. No touch of the PG-09 tables or the served snapshot.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
import math
from pathlib import Path
import time

from forecast_feedback import opportunity as op, period_receipts, single_offer
from . import period_model as proof, period_outcomes, settle, splits, store

VERSION = op.version("box-exposure-1", __file__, proof.__file__, op.__file__)
BASE = "research:history-p1"
FOOTBALL = {
    "rush_yds": "rush_att", "pass_yds": "pass_att", "rec_yds": "rec",
    "rec_td": "rec", "rush_td": "rush_att", "pass_td": "pass_att", "rec": "targets",
    "longest_reception": "rec", "longest_rush": "rush_att", "longest_completion": "pass_cmp",
}
COMBO = {"pass_rush_yds": ("pass_yds", "rush_yds"),
         "rush_rec_yds": ("rush_yds", "rec_yds"), "rush_rec_td": ("rush_td", "rec_td")}
HOCKEY = {"plus_minus": "minutes", "minutes": "shifts", "faceoffs_won": "minutes",
          "penalty_minutes": "minutes", "power_play_points": "power_play_minutes"}


def _part(values, stat, field):
    """Use the same games for the numerator and denominator. No inferred zero."""
    if len(values) < 3:
        return op.skip("short_matched_" + field, matches=len(values))
    weights = [2 ** (-i/3) for i in range(len(values))]
    units = sum(x*w for (x, _), w in zip(values, weights)) / sum(weights)
    if stat.startswith("longest_"):
        # A maximum does not grow proportionally with the number of attempts.
        # Give more weight to games with similar opportunity, never multiply a
        # historical maximum by expected carries.
        k = [w/(1+abs(math.log1p(x)-math.log1p(units))) for (x, _), w in zip(values, weights)]
        pred = sum(y*w for (_, y), w in zip(values, k)) / sum(k)
        method = "similar_volume_maxima"
    else:
        den = sum(x for x, _ in values)
        if den <= 0:
            return op.skip("no_recorded_" + field)
        pred = units * sum(y for _, y in values) / den
        method = "exposure_times_rate"
    return op.estimate(pred, exposure=field, expected=round(units, 4), method=method, n=len(values))


def estimate(rec, log, boxes):
    sport, stat = rec["sport"], rec["stat"]
    people = rec["players"]
    if len(people) != 1 or rec["scope"] != "full_game":
        return op.skip("unsupported_scope")
    columns = FOOTBALL if sport == "cfb" else HOCKEY
    parts = COMBO.get(stat, (stat,))
    if any(k not in columns for k in parts):
        return op.skip("no_exposure_basis")
    pid, at = people[0], proof.instant(rec["as_of"])
    rows = {}
    for r in boxes:
        if (r.get("scope") != "full_game" or r.get("event_id") == rec["event"]
                or not proof.same_game_result(r, pid, sport, proof.SOURCES[sport], at)):
            continue
        if r["event_id"] in rows:
            return op.skip("conflicting_box_revisions")
        rows[r["event_id"]] = r
    values = {p: [] for p in parts}
    revisions = []
    if len({g[0] for g in log}) != len(log):
        return op.skip("duplicate_observations")
    for eid, start, opponent, observed in log:
        r = rows.get(eid)
        if (not r or proof.instant(r["start"]) != proof.instant(start) or r["opponent"] != opponent
                or not proof.number(observed)):
            return op.skip("history_revision_changed")
        if sport == "cfb" and (not rec["team_tag"] or r["team"] != rec["team_tag"]):
            continue  # a transfer is a different workload regime
        if sport == "nhl" and str(r["team"]) != rec["team"]:
            continue
        stats = r["stats"]
        # Verified split-only metrics, e.g. faceoffs, are already bound to
        # this full box by history_pair. Use its numerator, never invent one.
        whole = [stats.get(k) for k in parts]
        if not all(proof.number(y) for y in whole):
            if len(parts) != 1 or not splits.supported(sport, rec):
                continue
            whole = [observed]
        if abs(sum(whole) - observed) > 1e-6:
            return op.skip("mismatched_components")
        exposures = [stats.get(columns[k]) for k in parts]
        if (not all(proof.number(x) and x >= 0 for x in exposures)
                or any((x == 0 and y != 0) for x, y in zip(exposures, whole))):
            continue
        if any(k == "rec" and x < y for k, x, y in zip(parts, exposures, whole)):
            continue
        for k, x, y in zip(parts, exposures, whole):
            values[k].append((x, y))
        revisions.append(r["_revision"])
    forecasts = {k: _part(values[k], k, columns[k]) for k in parts}
    blocked = next((r for r in forecasts.values() if r.get("missing")), None)
    if blocked:
        return blocked
    return op.estimate(sum(v["candidate"] for v in forecasts.values()),
                       components={k: v["evidence"] for k, v in forecasts.items()},
                       history=op.digest(revisions), opponent=rec["opponent"],
                       condition="same_team_appearance", comparison="research_only")


def _key(sport, row):
    o, log = row["offer"], row["research_log"]
    return tuple(str(x) for x in (sport, log["event_id"], log["player_id"], o["stat"],
                                  o["scope"], o["platform"], o["offer_id"]))


def _seal(rec, log, rows, expires, *, group=None):
    sport, pid = rec["sport"], rec["players"][0]
    if group:
        from . import period_workload
        result = period_workload.estimate(rec, log, rows)
        variant = period_workload.VERSION + ":" + group
    else:
        result = estimate(rec, log, rows)
        variant = VERSION
    single = group in ("over", "under")
    locator = {k: rec[k] for k in ("sport", "event", "players", "team", "opponent",
                                   "team_tag", "opponent_tag", "stat", "scope", "start")}
    locator.update(expires=expires, proof=rec["identity_digest"])
    row = op.prediction(sport=sport, event=rec["event"], player=pid, stat=rec["stat"],
                         period=rec["scope"], platform=rec["platform"], offer=rec["offer"],
                         revision=rec["revision"], line=rec["line"], base=rec["predictions"]["p1"]["projection"],
                         model=BASE, variant=variant, baseline_at=rec["as_of"], known=rec["as_of"],
                         start=rec["start"], result=result, ref=locator, locator=locator,
                         quote=None if single else ("standard", rec["sides"], rec["observed_at"]))
    if not group:
        return dict(row, quote_until=expires)
    if single:
        terms = dict(platform=rec["platform"], sides=rec["sides"], variant="standard")
        row = single_offer.tag(row, terms, rec["observed_at"], 1800)
    row.update(period_protocol=period_receipts.PROTOCOL, history_digest=rec["input_digest"],
               revisions_digest=rec["revisions_digest"], identity_digest=rec["identity_digest"],
               quote_until=op.iso(min(op.ts(expires), op.ts(rec["observed_at"]) + 1800)))
    proof.require(period_receipts.valid(row) and len(op.encode(row)) <= 6000, "invalid_period_receipt")
    return row


def _results(directory, sport, deadline, now, *, journal=None):
    journal = directory if journal is None else journal
    due = op.due(journal, sport, clock=lambda: now.timestamp(), limit=48)
    sealed = op.sealed_times(journal, sport, [ref for ref, _ in due])
    checked, outcomes = [], []
    stamp = now.isoformat()

    @lru_cache(maxsize=2)
    def read(event, detail):
        root = directory / "splits" if detail else directory
        return settle.event_rows(root / "history.db", sport, event, stamp)

    for ref, locator in due:
        if time.monotonic() >= deadline:
            break
        if ref not in sealed or op.digest([sport, locator]) != ref or locator["sport"] != sport:
            continue
        rec = dict(locator, issued_at=op.iso(sealed[ref]))
        raw = read(rec["event"], False)
        detail = read(rec["event"], True) if splits.supported(sport, rec) else []
        if max(len(raw), len(detail)) >= 2000:
            continue
        r = period_outcomes.numeric(rec, raw, detail, {}, stamp)
        # A missing box does not establish a book void. Preserve corrections
        # and retract unverifiable results without inferring a zero.
        final = r["status"] == "final"
        outcomes.append(op.resolution(sport, locator, r["result"] if final else None, stamp, pending=not final))
        checked.append(ref)
    return outcomes, checked


def run_one(root, sport, *, clock=lambda: datetime.now(timezone.utc), budget=.55, known=None, supplemental=False):
    from . import member
    directory = Path(root) / sport
    if sport not in {"cfb", "nhl"} or not op.on(sport) or not (directory / "history.db").is_file():
        return {}
    deadline = time.monotonic() + budget
    now = clock()
    journal = directory
    if supplemental:
        if not period_receipts.enabled(sport):
            return {}
        from . import period_workload
        journal = directory / period_receipts.STORE
        journal.mkdir(exist_ok=True)
    # Limit settlement work so late corrections cannot starve today's new offers.
    end = min(deadline, time.monotonic() + budget * .45) if supplemental else deadline
    outcomes, checked = _results(directory, sport, end, now, journal=journal)
    seconds = lambda: clock().timestamp()
    report = op.write(journal, outcomes=outcomes, checked=checked, clock=seconds)
    if report.get("paused") or time.monotonic() >= deadline:
        return report
    doc = member.read_snapshot(root, sport, now, cache=False)
    if (not doc or doc.get("sport") != sport
            or not 0 <= (now - proof.instant(doc["built_at"])).total_seconds() <= 180):
        return dict(report, snapshot="unavailable")
    if supplemental and op.ts(doc["built_at"]) < op.ts(period_receipts.REGISTERED):
        return dict(report, snapshot="before_registration")
    ready, ignored, groups = {}, Counter(), {}
    columns = set(FOOTBALL) | set(COMBO) if sport == "cfb" else set(HOCKEY)
    for row in doc["rows"]:
        o = row.get("offer", {})
        group = None
        if supplemental:
            group = period_receipts.kind(sport, o)
            if not group or o.get("stat") not in period_workload.FIELDS[sport]:
                continue
        elif o.get("stat") not in columns or o.get("scope") != "full_game" or set(o.get("sides") or {}) != {"over","under"}:
            continue
        try:
            proof.eligible(sport, row, doc["built_at"], now)
            key = _key(sport, row)
            if key in ready:
                ignored["duplicate_current_offer"] += 1
            groups[key] = group
            ready[key] = None if key in ready else row
        except proof.Skip as exc:
            ignored[str(exc)] += 1
        except (ValueError, TypeError, KeyError, IndexError):
            ignored["invalid_snapshot_row"] += 1
    proto = [dict(zip(op.IDENTITY[:-1], k), version=BASE,
                  candidate_version=(period_workload.VERSION + ":" + groups[k]) if supplemental else VERSION)
             for k in ready]
    seen = op.recorded(journal, proto)
    verify = proof.history_pair(directory, sport, doc, known=known) if len(ready) > len(seen) else None

    @lru_cache(maxsize=4)
    def load(player):
        return store.history(directory / "history.db", sport, player, 40, as_of=doc["built_at"])

    work = []
    for r, row, group in zip(proto, ready.values(), groups.values()):
        if row is None or op.identity(r) in seen:
            continue
        if time.monotonic() >= deadline or len(work) >= 128:
            break
        try:
            rec = verify(row)
            work.append(_seal(rec, row["research_log"]["games"], load(rec["players"][0]),
                              row["quote"]["expires_at"], group=group))
        except (proof.Skip, TypeError, KeyError, ValueError, IndexError) as exc:
            ignored[str(exc) if isinstance(exc, proof.Skip) else "cannot_verify"] += 1
    return {**report, **op.write(journal, work, clock=seconds), "excluded": dict(ignored),
            "eligible": len(ready), "seen": len(seen), "recorded_or_missing": len(work)}
