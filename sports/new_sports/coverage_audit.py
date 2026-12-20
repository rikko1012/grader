"""ns-estimates-1212: READ-ONLY reason table for every current new-sport offer without a model estimate.

    python -m sports.new_sports.coverage_audit [--root DIR] [--sport cbb] [--examples 3]

Run it in the sports service Shell (scout-sports-api). It opens every store read-only (sqlite mode=ro), reads the offer /
calendar / roster files, writes nothing and fetches nothing. One JSON object per sport on stdout.

Each CURRENT offer (member._offer_ok: this sport, member variant, known sides, offer id + revision, start in the future, quote
at most member.QUOTE_MAX_AGE_S old) lands in exactly one bucket, checked in this order:
  joined                          an ok receipt of the current model for this exact quote joins (member.join_problem None,
                                  forecast confirmation <= member.FORECAST_MAX_AGE_S, history source fresh)
  refused:stat_not_modelled       member.coverage -> stat_not_graded (the model has no exact stat, forecast.UNSUPPORTED /
                                  MISSING_EXPOSURE); refused:period_not_modelled -> line_not_graded
  refused:<status>                the newest current-model receipt for THIS quote is a refusal (insufficient_history,
                                  distribution_unsupported, missing_exposure, identity / quote refusals ...)
  join_failed:<problem>           an ok receipt for this quote exists but does not join (member.join_problem), or its last
                                  confirmation is too old (forecast_stale), or the sport's history source is stale / unknown
  join_failed:older_quote_only    receipts exist for this offer, but only for an older quote (line / revision / payout moved)
                                  and the current quote was not forecast yet
  join_failed:other_model         receipts exist only from another model version / artifact
  refused:identity:<reason>       no receipt and identity.resolve refuses (unverified_player_event_team: no fresh calendar /
                                  roster proof for this player, team and start; ambiguous_identity)
  never_attempted                 no receipt, identity resolves, and the shadow never attempted this quote (run cadence /
                                  per-run capacity / order)
  attempted_recently_no_receipt   identity resolves and the ledger has an attempt of this quote, but no receipt (a capture error)
Also reported: on_board (rows of the current member snapshot) and board_joined, so a row / byte cap shows as offers - on_board.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .catalog import NEW_SPORTS


def _ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def audit(root, sport, *, now=None, examples=3, deadline=None, clock=time.monotonic):
    """-> {offers, buckets, examples, on_board, board_joined, ...} for one sport. Pure read.
    deadline (a clock() value, ns-refusals-1212): offers left when it passes are counted under not_audited (partial: true)."""
    from . import discover, forecast, identity, member
    from .history import number
    root = Path(root)
    now = member._instant(now) if now is not None else datetime.now(timezone.utc)
    at_iso = now.isoformat()
    counts, feeds = {}, {}
    offers = [(p, o) for p, o in member.read_offers(root, sport, now, counts, feeds)
              if member._offer_ok(sport, p, o, now, counts)]
    out = {"sport": sport, "now": at_iso, "feeds": feeds, "dropped_before_board": counts, "offers": len(offers)}
    buckets, ex = Counter(), {}

    def put(bucket, o):
        buckets[bucket] += 1
        if len(ex.setdefault(bucket, [])) < examples:
            ex[bucket].append({"platform": o.get("platform"), "offer_id": o.get("offer_id"), "stat": o.get("stat"),
                               "scope": o.get("scope"), "start": o.get("start")})

    snap = None
    try:
        snap = json.loads((root / sport / member.SNAPSHOT_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    rows = (snap or {}).get("rows") or []
    out["on_board"] = len(rows)
    out["board_joined"] = sum(1 for r in rows if "forecast" in r)
    out["board_built_at"] = (snap or {}).get("built_at")
    out["board_counts"] = (snap or {}).get("counts")
    try:
        src = member.source_success(root, sport)
    except sqlite3.Error as exc:                        # ns-sweep-1212: member.source_success raises on a read error
        src = None
        out["source_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    src_ok = src is not None and 0 <= now.timestamp() - src <= member.SOURCE_MAX_AGE_S
    out["source_age_s"] = round(now.timestamp() - src, 1) if src is not None else None
    fpath, lpath = root / forecast.DB_NAME, root / member.LEDGER_DB
    con = _ro(fpath) if fpath.exists() else None
    led = _ro(lpath) if lpath.exists() else None
    try:
        events, players = discover.load(root / sport, at_iso)
    except Exception as exc:                            # noqa: BLE001 - reported, the audit goes on
        events, players = [], []
        out["entities_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    out["entities"] = {"events": len(events), "players": len(players)}
    # sweep-1220 NS-2 / NS-3: whole provider events that no offer could map, and identity
    # misses where the book name is a roster name without its Jr./Sr./II-V suffix.
    stems = _suffix_stems(sport, players)
    suffix_misses, mapped, unmapped = 0, set(), Counter()
    try:
        for i, (platform, o) in enumerate(offers):
            if deadline is not None and clock() >= deadline:
                out["partial"] = True
                out["not_audited"] = len(offers) - i
                break
            kind = member.coverage(sport, o.get("stat"), o.get("scope"))
            if kind == "stat_not_graded":
                put("refused:stat_not_modelled", o)
                continue
            if kind == "line_not_graded":
                put("refused:period_not_modelled", o)
                continue
            receipts = member._receipts_for(con, sport, platform, o["offer_id"]) if con is not None else []
            current_model, chosen = False, None
            for fid, payload in receipts:
                try:
                    r = json.loads(payload)
                except ValueError:
                    continue
                if r.get("version") != forecast.VERSION or r.get("artifact_sha256") != forecast.ARTIFACT_SHA256:
                    continue
                current_model = True
                if member.quote_matches(o, r):
                    chosen = r                              # the newest current-model receipt of this exact quote
                    break
            if chosen is not None:
                mapped.add((platform, o.get("event_id")))
                if chosen.get("status") != "ok":
                    put(f"refused:{chosen.get('status')}", o)
                    continue
                problem = member.join_problem(o, chosen, now)
                if problem is None and not src_ok:
                    problem = "source_unknown" if src is None else "source_stale"
                if problem is None:
                    age = (now - member.confirmed_at(led, o, chosen)).total_seconds()
                    if not 0 <= age <= member.FORECAST_MAX_AGE_S:
                        problem = "forecast_stale"
                put("joined" if problem is None else f"join_failed:{problem}", o)
                continue
            if receipts:
                mapped.add((platform, o.get("event_id")))
                put("join_failed:older_quote_only" if current_model else "join_failed:other_model", o)
                continue
            proof = identity.resolve(o, events, players, now=at_iso)
            if not proof.get("resolved"):
                put(f"refused:identity:{proof.get('reason')}", o)
                unmapped[(platform, o.get("event_id"))] += 1
                if stems and identity.key(o.get("player")) in stems:
                    suffix_misses += 1
                continue
            mapped.add((platform, o.get("event_id")))
            _, qhash, _ = forecast.quote_of(o, now)
            key = f"{sport}|{o.get('platform')}|{o.get('offer_id')}|{o.get('line')}"
            hit = None
            if led is not None:
                try:
                    hit = led.execute("SELECT last_attempt FROM capture_attempts WHERE offer_key=? AND quote_hash=?",
                                      (key, qhash)).fetchone()
                except sqlite3.Error:
                    hit = None
            put("attempted_recently_no_receipt" if hit else "never_attempted", o)
    finally:
        if con is not None:
            con.close()
        if led is not None:
            led.close()
    out["buckets"] = dict(buckets.most_common())
    out["examples"] = ex
    whole = sorted(((n, k) for k, n in unmapped.items() if k not in mapped), key=lambda x: (-x[0], str(x[1])))
    out["unmapped_events"] = {"events": len(whole), "offers": sum(n for n, _ in whole),
                              "examples": [{"platform": k[0], "event_id": k[1], "offers": n} for n, k in whole[:examples]]}
    if stems is not None:
        out["suffix_name_misses"] = suffix_misses
    return out


_SUFFIXES = (" jr.", " jr", " sr.", " sr", " ii", " iii", " iv", " v")


def _suffix_stems(sport, players):
    """Identity keys of roster names minus a generational suffix (CBB / CFB only; a count, never a join)."""
    if sport not in ("cbb", "cfb"):
        return None
    from .identity import key
    stems = set()
    for p in players:
        name = str(p.get("name") or "").strip()
        low = name.casefold()
        for s in _SUFFIXES:
            if low.endswith(s) and len(name) > len(s):
                stems.add(key(name[:-len(s)]))
                break
    stems.discard("")
    return stems


def last_shadow_report(root):
    """The newest shadow run report line (bounded tail read), or None."""
    path = Path(root) / "shadow-runs.jsonl"
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 262144))
            tail = f.read().splitlines()
        return json.loads(tail[-1]) if tail else None
    except (OSError, ValueError, IndexError):
        return None


# ns-refusals-1212: the same table, written by the shadow job at the end of each run (python -m sports.new_sports.shadow) and
# served read-only by /api/sports/admin/newsports/coverage (sports/api_ns_coverage.py). A request never computes it.
SUMMARY = "coverage-summary.json"
SUMMARY_SCHEMA = "ns-coverage-summary-1"
SUMMARY_BUDGET_S = 15.0               # the whole table, every sport; offers left at the deadline count as not_audited
SUMMARY_MAX_BYTES = 512 * 1024        # the route refuses a larger file; the writer trims examples first
MAX_BUCKETS = 40                      # per sport (bucket names come from fixed reason codes; the rest fold into "other")
MAX_EXAMPLES = 3
SHADOW_KEYS = ("now", "status", "forecasts_attempted", "capture", "capture_by_sport", "rss_mb_max", "rss_peak_mb",
               "elapsed_s", "capture_order")


def _bounded(doc, examples):
    """Fold buckets past MAX_BUCKETS into 'other' and keep at most `examples` example ids per bucket (ids only)."""
    b = doc.get("buckets") or {}
    if len(b) > MAX_BUCKETS:
        keep = dict(list(b.items())[:MAX_BUCKETS - 1])
        keep["other"] = sum(v for k, v in b.items() if k not in keep)
        doc["buckets"] = keep
    doc["examples"] = {k: list(v)[:examples] for k, v in (doc.get("examples") or {}).items() if k in doc["buckets"]}
    return doc


def summary(root, *, now=None, budget_s=SUMMARY_BUDGET_S, examples=MAX_EXAMPLES, clock=time.monotonic, sports=None,
            shadow_report=None):
    """-> the summary document for every sport with a data directory (read-only; the time budget bounds it).
    shadow_report: the calling shadow run's own report (else the newest line of shadow-runs.jsonl)."""
    root = Path(root)
    t0 = clock()
    deadline = t0 + budget_s
    out = {"schema": SUMMARY_SCHEMA, "built_at": datetime.now(timezone.utc).isoformat() if now is None else str(now),
           "budget_s": budget_s, "sports": {}}
    for sport in (sports or NEW_SPORTS):
        if not (root / sport).is_dir():
            out["sports"][sport] = {"sport": sport, "status": "no_data"}
            continue
        if clock() >= deadline:
            out["sports"][sport] = {"sport": sport, "status": "not_audited_budget"}
            continue
        try:
            doc = audit(root, sport, now=now, examples=examples, deadline=deadline, clock=clock)
            doc["status"] = "partial" if doc.get("partial") else "ok"
            out["sports"][sport] = _bounded(doc, examples)
        except Exception as exc:                        # noqa: BLE001 - one sport never stops the table
            out["sports"][sport] = {"sport": sport, "status": "error", "error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    rep = shadow_report if shadow_report is not None else last_shadow_report(root)
    if rep:
        out["last_shadow_run"] = {k: rep.get(k) for k in SHADOW_KEYS}
    out["elapsed_s"] = round(clock() - t0, 3)
    return out


def write_summary(root, doc):
    """Atomic write (temp file, fsync, os.replace) of the summary; examples are dropped if it would exceed the route's bound.
    -> bytes written."""
    root = Path(root)
    raw = json.dumps(doc, sort_keys=True, default=str).encode("utf-8")
    if len(raw) > SUMMARY_MAX_BYTES:
        for s in (doc.get("sports") or {}).values():
            s.pop("examples", None)
        doc["examples_dropped"] = "size"
        raw = json.dumps(doc, sort_keys=True, default=str).encode("utf-8")
    if len(raw) > SUMMARY_MAX_BYTES:
        raise ValueError("coverage summary over its byte bound")
    path = root / SUMMARY
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return len(raw)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.new_sports.coverage_audit")
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--sport", choices=NEW_SPORTS, default=None)
    p.add_argument("--examples", type=int, default=3)
    a = p.parse_args(argv)
    if a.root is None:
        from ..config import DATA_DIR
        a.root = DATA_DIR / "new_sports"
    for sport in [a.sport] if a.sport else NEW_SPORTS:
        if not (a.root / sport).is_dir():
            print(json.dumps({"sport": sport, "status": "no_data"}))
            continue
        print(json.dumps(audit(a.root, sport, examples=a.examples), sort_keys=True, default=str))
    rep = last_shadow_report(a.root)
    if rep:
        keep = ("now", "status", "forecasts_attempted", "capture", "capture_by_sport", "rss_mb_max", "rss_peak_mb",
                "elapsed_s", "capture_order", "errors")
        print(json.dumps({"last_shadow_run": {k: rep.get(k) for k in keep}}, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
