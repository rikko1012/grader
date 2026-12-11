"""ns-shadow-1: bounded shadow capture + settlement runner for the seven hidden new sports. Never member-visible.

    python -m sports.new_sports.shadow [--root DIR] [--max-offers N] [--budget-s S] [--max-rss-mb MB]

Gated: unless SCOUT_NEW_SPORTS_SHADOW == '1' it prints {"status": "disabled"} and exits 0 having written NOTHING (no
directory, no database, no report). When on, one bounded invocation against <root> (default DATA_DIR/new_sports):

  1. capture  reads the stored offer snapshots exactly as preview.py does (<sport>/offers.json and
              <sport>/underdog-offers.json, refused when older than SNAPSHOT_FRESH_S); for each offer whose start is still in
              the future and whose identity resolves (identity.resolve over discover.load, as preview.py), writes an
              ns-base-1 receipt with forecast.capture. Idempotent: the receipt id binds the offer revision / quote, the
              forecast version + artifact and the inputs hash, so a rerun writes nothing new; a quote already captured
              within RECAPTURE_MIN_S is not re-forecast (bounds receipt growth when only the league prior moved).
  2. settle   for captured offers whose start is SETTLE_AFTER_S in the past (up to SETTLE_WINDOW_D days), settles every
              offered side with settle.settle_from_history and appends with settle.record (unchanged reads write
              nothing; a later pending never replaces a decided receipt).

Bounded: at most max_offers forecasts and max_settle settlements per run, a wall-time budget (capture may use
CAPTURE_SHARE of it), an RSS guard checked before every offer, and a receipt-store size guard. Fail closed per offer: an
exception is recorded in the report and the run moves on. Exit 0 with a JSON report line (stdout and <root>/shadow-runs.jsonl)
unless storage is corrupt (sqlite DatabaseError proper, not 'locked'), which stops the run with exit 2.

A supplied clock (--now) exists for rehearsals only: it is stamped into every receipt (shadow.clock 'supplied', never scored
by NS-REL-1) and refused on the default data directory.
"""
import argparse
import gc
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

ENV_FLAG = "SCOUT_NEW_SPORTS_SHADOW"
RUNNER = "ns-shadow-1"
MAX_OFFERS = 400
MAX_SETTLE = 300
BUDGET_S = 120.0
CAPTURE_SHARE = 0.7
MAX_RSS_MB = 280.0
MAX_STORE_MB = 512.0
SNAPSHOT_FRESH_S = 1800
RECAPTURE_MIN_S = 3600
SETTLE_AFTER_S = 3 * 3600
SETTLE_WINDOW_D = 14
RECHECK_DECIDED_S = 72 * 3600
RESETTLE_MIN_S = 1800
REPORT = "shadow-runs.jsonl"
REPORT_MAX_BYTES = 2 * 1024 * 1024
LEDGER = "shadow-ledger.db"
SNAPSHOTS = (("prizepicks", "offers.json"), ("underdog", "underdog-offers.json"))
OFFER_KEYS = ("sport", "platform", "offer_id", "event_id", "player_id", "player", "team", "opponent", "stat", "scope", "line",
              "variant", "start", "sides", "revision", "observed_at", "source_updated_at")


class StorageCorrupt(Exception):
    pass


def corrupt(exc):
    """Corruption ('file is not a database', 'malformed') is sqlite3.DatabaseError itself; locked / busy are subclasses."""
    return type(exc) is sqlite3.DatabaseError


def rss_mb():
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1e6
    except Exception:                                   # noqa: BLE001
        return None


def peak_rss_mb():
    """Process peak resident set (Linux VmHWM; Windows peak working set), None when unknown."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    try:
        import psutil
        info = psutil.Process().memory_info()
        return getattr(info, "peak_wset", None) and info.peak_wset / 1e6
    except Exception:                                   # noqa: BLE001
        return None


def _iso(d):
    return d.astimezone(timezone.utc).isoformat()


def _size_mb(path):
    return sum(p.stat().st_size for p in (Path(path), Path(str(path) + "-wal")) if p.exists()) / 1e6


# ---------------------------------------------------------------- inputs

def read_offers(root, sport, now, counts):
    """Fresh snapshot offers of one sport (preview.py's files and freshness rule); a bad snapshot is a counted reason."""
    from .identity import instant
    out = []
    for platform, name in SNAPSHOTS:
        path = Path(root) / sport / name
        if not path.exists():
            continue
        try:
            board = json.loads(path.read_text(encoding="utf-8"))
            if board.get("sport") != sport:
                raise ValueError("snapshot sport mismatch")
            age = (now - instant(board["built_at"])).total_seconds()
            offers = board.get("offers") or []
            if not isinstance(offers, list) or len(offers) > 10000:
                raise ValueError("snapshot row bound")
        except Exception:                               # noqa: BLE001 - rewritten every cycle by the collector
            counts[f"snapshot_unreadable:{platform}"] += 1
            continue
        if not 0 <= age <= SNAPSHOT_FRESH_S:
            counts[f"snapshot_stale:{platform}"] += len(offers)
            continue
        out.extend(o for o in offers if isinstance(o, dict))
    return out


def _latest_receipt(path, offer):
    if not Path(path).exists():
        return None
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
        row = con.execute("SELECT payload FROM forecasts WHERE sport=? AND platform=? AND offer_id=? AND line=?"
                          " ORDER BY forecast_at DESC, rowid DESC LIMIT 1",
                          (offer.get("sport"), offer.get("platform"), str(offer.get("offer_id")), offer.get("line"))).fetchone()
    return json.loads(row[0]) if row else None


# ---------------------------------------------------------------- the run

def run(root, *, now=None, env=None, max_offers=MAX_OFFERS, max_settle=MAX_SETTLE, budget_s=BUDGET_S,
        max_rss_mb=MAX_RSS_MB, max_store_mb=MAX_STORE_MB, rss=rss_mb, clock=time.monotonic, sports=None):
    """One bounded invocation. -> report dict (status 'disabled' writes nothing)."""
    env = os.environ if env is None else env
    if env.get(ENV_FLAG) != "1":
        return {"job": RUNNER, "status": "disabled"}
    from . import discover, forecast, identity, settle
    from .catalog import NEW_SPORTS
    root = Path(root)
    t0 = clock()
    supplied = now is not None
    at = identity.instant(now) if supplied else datetime.now(timezone.utc)
    at_iso = _iso(at)
    cap, stl, errors = Counter(), Counter(), []
    report = {"job": RUNNER, "status": "ok", "now": at_iso, "clock": "supplied" if supplied else "wall",
              "forecast_version": forecast.VERSION, "artifact_sha256": forecast.ARTIFACT_SHA256,
              "settle_version": settle.VERSION, "limits": {"max_offers": max_offers, "max_settle": max_settle,
                                                           "budget_s": budget_s, "max_rss_mb": max_rss_mb,
                                                           "max_store_mb": max_store_mb}}
    fpath, spath, lpath = root / forecast.DB_NAME, root / settle.DB_NAME, root / LEDGER
    stop = None

    def guard(share):
        nonlocal stop
        if clock() - t0 >= budget_s * share:
            return "budget"
        mb = rss()
        if mb is None:
            report["rss_unknown"] = True
            return None
        report["rss_mb_max"] = round(max(report.get("rss_mb_max") or 0.0, mb), 1)
        if mb > max_rss_mb:
            stop = "memory"
            return "memory"
        return None

    def fail(counter, where, exc, key):
        if corrupt(exc):
            raise StorageCorrupt(f"{where}: {exc}")
        counter[f"error:{type(exc).__name__}"] += 1
        if len(errors) < 20:
            errors.append({"phase": where, "key": key, "error": type(exc).__name__, "message": str(exc)[:200]})

    try:
        # ------------------------------------------------ 1. capture
        forecasts_done = 0
        for sport in (sports or NEW_SPORTS):
            if stop:
                break
            # One sport's population (up to forecast.POPULATION_LIMIT rows, ~200 MB measured at 55k NHL rows) at a time:
            # drop the previous sport's before loading the next, so the peak is one population, not two.
            forecast._POP_CACHE.clear()
            gc.collect()
            offers = read_offers(root, sport, at, cap)
            if not offers:
                continue
            try:
                events, players = discover.load(root / sport, at_iso)
            except Exception as exc:                    # noqa: BLE001
                fail(cap, "entities", exc, sport)
                continue
            by_event = {e.get("id"): e for e in events}
            for offer in sorted(offers, key=lambda o: str(o.get("start"))):
                key = f"{sport}|{offer.get('platform')}|{offer.get('offer_id')}|{offer.get('line')}"
                halt = guard(CAPTURE_SHARE)
                if halt or forecasts_done >= max_offers:
                    cap[f"not_attempted_{halt or 'max_offers'}"] += 1
                    continue
                try:
                    if offer.get("sport") != sport:
                        cap["cross_sport_offer"] += 1
                        continue
                    if identity.instant(offer["start"]) <= at:
                        cap["started"] += 1
                        continue
                    proof = identity.resolve(offer, events, players, now=at_iso)
                    if not proof.get("resolved"):
                        cap[f"identity:{proof.get('reason')}"] += 1
                        continue
                    if _size_mb(fpath) > max_store_mb:
                        cap["store_cap"] += 1
                        continue
                    _, qhash, _ = forecast.quote_of(offer, at)
                    last = _latest_receipt(fpath, offer)
                    if last and last.get("quote_hash") == qhash and last.get("artifact_sha256") == forecast.ARTIFACT_SHA256 \
                            and 0 <= (at - identity.instant(last["captured_at"])).total_seconds() < RECAPTURE_MIN_S:
                        cap["recent_capture"] += 1
                        continue
                    title = None
                    if sport == "cod":
                        title = ((by_event.get(proof["event_id"]) or {}).get("context") or {}).get("title_id")
                    forecasts_done += 1
                    result = forecast.forecast_from_history(root, offer, proof, forecast_at=at_iso, title_id=title)
                    result["shadow"] = {"runner": RUNNER, "clock": "supplied" if supplied else "wall",
                                        "offer": {k: offer.get(k) for k in OFFER_KEYS}}
                    written = at_iso if supplied else _iso(datetime.now(timezone.utc))
                    outcome = forecast.capture(fpath, result, captured_at=written)
                    cap[f"{outcome}:{result['status']}"] += 1
                except StorageCorrupt:
                    raise
                except Exception as exc:                # noqa: BLE001 - one bad offer never stops the batch
                    fail(cap, "capture", exc, key)
        report["forecasts_attempted"] = forecasts_done

        # ------------------------------------------------ 2. settle
        settled = 0
        if fpath.exists() and not stop:
            low, high = _iso(at - timedelta(days=SETTLE_WINDOW_D)), _iso(at - timedelta(seconds=SETTLE_AFTER_S))
            with closing(sqlite3.connect(fpath.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as con:
                rows = [json.loads(p) for (p,) in con.execute(
                    "SELECT payload FROM (SELECT payload, ROW_NUMBER() OVER (PARTITION BY sport,platform,offer_id,line"
                    " ORDER BY forecast_at DESC, rowid DESC) AS rn FROM forecasts WHERE start>=? AND start<=?)"
                    " WHERE rn=1 LIMIT 20000", (low, high))]
            with closing(sqlite3.connect(lpath, timeout=5)) as led:
                led.execute("CREATE TABLE IF NOT EXISTS settle_attempts(offer_key TEXT PRIMARY KEY, last_attempt TEXT,"
                            " decided INTEGER NOT NULL)")
                seen = {k: (t, d) for k, t, d in led.execute("SELECT offer_key,last_attempt,decided FROM settle_attempts")}
                # Fair rotation: never-attempted first, then the longest-waiting.
                rows.sort(key=lambda r: (seen.get(_okey(r), ("",))[0] or "", str(r.get("start_at"))))
                for r in rows:
                    k = _okey(r)
                    last_t, decided = seen.get(k, (None, 0))
                    try:
                        if last_t and (at - identity.instant(last_t)).total_seconds() < RESETTLE_MIN_S:
                            stl["recently_attempted"] += 1
                            continue
                        if decided and (at - identity.instant(r["start_at"])).total_seconds() > RECHECK_DECIDED_S:
                            stl["settled_final"] += 1
                            continue
                    except Exception as exc:            # noqa: BLE001
                        fail(stl, "settle", exc, k)
                        continue
                    halt = guard(1.0)
                    if halt or settled >= max_settle:
                        stl[f"not_attempted_{halt or 'max_settle'}"] += 1
                        continue
                    try:
                        offer = (r.get("shadow") or {}).get("offer")
                        if not isinstance(offer, dict) or not offer.get("sides"):
                            stl["no_offer_snapshot"] += 1
                            continue
                        settled += 1
                        all_decided = True
                        for side in sorted(offer["sides"]):
                            receipt = settle.settle_from_history(root, offer, r.get("identity"), side, settled_at=at_iso)
                            receipt["shadow"] = {"runner": RUNNER, "clock": "supplied" if supplied else "wall",
                                                 "forecast_id_inputs_hash": r.get("inputs_hash")}
                            res = settle.record(spath, receipt)
                            stl[f"{res}:{receipt['status']}" + (f":{receipt['reason']}" if receipt["status"] == "pending"
                                                                else "")] += 1
                            all_decided &= receipt["status"] in settle.DECIDED or res == "kept"
                        with led:
                            led.execute("INSERT OR REPLACE INTO settle_attempts VALUES(?,?,?)", (k, at_iso, int(all_decided)))
                    except StorageCorrupt:
                        raise
                    except Exception as exc:            # noqa: BLE001
                        fail(stl, "settle", exc, k)
        report["settlements_attempted"] = settled
        if stop:
            report["status"] = stop
        elif cap.get("not_attempted_budget") or stl.get("not_attempted_budget"):
            report["status"] = "budget"
    except StorageCorrupt as exc:
        report.update(status="storage_corrupt", detail=str(exc)[:300])
    except sqlite3.DatabaseError as exc:
        if not corrupt(exc):
            raise
        report.update(status="storage_corrupt", detail=str(exc)[:300])
    peak = peak_rss_mb()
    report.update(capture=dict(sorted(cap.items())), settle=dict(sorted(stl.items())), errors=errors,
                  elapsed_s=round(clock() - t0, 3), rss_peak_mb=round(peak, 1) if peak else None)
    try:
        report["store_mb"] = {"forecasts": round(_size_mb(fpath), 3), "settlements": round(_size_mb(spath), 3)}
    except OSError:
        pass
    _append_report(root, report)
    return report


def _okey(r):
    return "|".join(str(r.get(k)) for k in ("sport", "platform", "offer_id", "line"))


def _append_report(root, report):
    root.mkdir(parents=True, exist_ok=True)
    path = root / REPORT
    if path.exists() and path.stat().st_size > REPORT_MAX_BYTES:
        path.replace(path.with_suffix(".jsonl.1"))
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(report, sort_keys=True) + "\n")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m sports.new_sports.shadow")
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--max-offers", type=int, default=MAX_OFFERS)
    p.add_argument("--max-settle", type=int, default=MAX_SETTLE)
    p.add_argument("--budget-s", type=float, default=BUDGET_S)
    p.add_argument("--max-rss-mb", type=float, default=MAX_RSS_MB)
    p.add_argument("--now", default=None, help="rehearsal clock (stamped 'supplied'; refused on the default data dir)")
    a = p.parse_args(argv)
    if os.environ.get(ENV_FLAG) != "1":
        print(json.dumps({"job": RUNNER, "status": "disabled"}))
        return 0
    from ..config import DATA_DIR
    default = DATA_DIR / "new_sports"
    root = a.root or default
    if a.now is not None and root.resolve() == default.resolve():
        print(json.dumps({"job": RUNNER, "status": "refused", "reason": "a supplied clock is for rehearsal directories only"}))
        return 2
    report = run(root, now=a.now, max_offers=a.max_offers, max_settle=a.max_settle, budget_s=a.budget_s,
                 max_rss_mb=a.max_rss_mb)
    print(json.dumps(report, sort_keys=True))
    return 2 if report.get("status") == "storage_corrupt" else 0


if __name__ == "__main__":
    sys.exit(main())
