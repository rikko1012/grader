"""forecast_feedback/storage_runway.py - days left before a store stops recording (speed-storage-1217). Both services' ops paths use it.

Read-only for every store: it looks at sizes other code already reports (or one stat per file) and keeps its own small sample
file (at most one sample an hour, KEEP_DAYS days). Growth is the MEDIAN of the last daily changes (up to 7), so one cleanup, one
backup snapshot or one import day does not move it; under a day of samples there is no rate and only the share rule applies.

A limit is the point where recording really stops (a write stop, an ingestion pause, a floor), never the raw disk size:
  warn : under WARN_DAYS days left, or the store is past WARN_SHARE of its limit
  page : under PAGE_DAYS days left, or past PAGE_SHARE
SCOUT_STORAGE_RUNWAY=0 turns the checks, the alerts and the sample file off. No grade, price, forecast or settlement reads this."""
import json
import math
import os
import statistics
import threading
import time
from pathlib import Path

VERSION = "runway-1"
FILE = "storage_runway.json"
DAY = 86400.0
EVERY_S = 3600
KEEP_DAYS = 10
RATE_DAYS = 7
SLACK_S = 12 * 3600          # a "day ago" sample may be this much older (nobody read the page for a while)
WARN_DAYS, PAGE_DAYS = 21.0, 7.0
WARN_SHARE, PAGE_SHARE = 0.85, 0.95
MAX_BYTES = 4 * 1024 * 1024
RANK = {"ok": 0, "warn": 1, "page": 2}
_LOCK = threading.Lock()
_RECEIPT_STOPS = {
    "forecasts": "new sports forecast capture",
    "settlements": "new sports settlement writes",
    "ledger": "new sports forecast capture and settlement processing",
}
_RECEIPT_KEYS = frozenset("new_sports_" + name for name in _RECEIPT_STOPS)


def on():
    return os.environ.get("SCOUT_STORAGE_RUNWAY", "1").strip() != "0"


def load(path):
    """[[epoch, {name: mb}], ...] oldest first; a missing or damaged file is an empty history (it only delays the rate)."""
    try:
        p = Path(path)
        if p.stat().st_size > MAX_BYTES:
            return []
        rows = json.loads(p.read_text(encoding="utf-8"))["samples"]
        return sorted([float(t), v] for t, v in rows if isinstance(v, dict))
    except (OSError, ValueError, KeyError, TypeError):
        return []


def record(path, values, now=None):
    """Add one sample when the last is an hour old. Returns the history with the current sizes as its last entry."""
    now = time.time() if now is None else now
    # Keep the three decimals reported by the receipt writer, including near a write stop.
    values = {k: round(float(v), 3 if k in _RECEIPT_KEYS else 2) for k, v in values.items()
              if isinstance(v, (int, float)) and not isinstance(v, bool)}
    with _LOCK:
        rows = [r for r in load(path) if now - KEEP_DAYS * DAY <= r[0] <= now]
        if not rows or now - rows[-1][0] >= EVERY_S:
            kept = rows + [[round(now), values]]
            tmp = Path(str(path) + ".tmp")
            try:
                tmp.write_text(json.dumps({"version": VERSION, "samples": kept}, separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, path)
            except OSError:          # a full or read-only disk must not hide the warning itself
                pass
        return rows + [[now, values]]


def mb_per_day(samples, name):
    """Median daily change (MB) over the last RATE_DAYS days, or None with under a day of samples of this store."""
    pts = [(t, v[name]) for t, v in samples if isinstance(v.get(name), (int, float))]
    if len(pts) < 2:
        return None
    end, deltas = pts[-1], []
    for _ in range(RATE_DAYS):
        prior = [p for p in pts if end[0] - DAY - SLACK_S <= p[0] <= end[0] - DAY]
        if not prior:
            break
        start = prior[-1]
        deltas.append((end[1] - start[1]) / (end[0] - start[0]) * DAY)
        end = start
    return round(statistics.median(deltas), 2) if deltas else None


def check(samples, limits):
    """{name: {mb, limit_mb, share, mb_per_day, days_left, full_on, state, stops}} for limits {name: (limit_mb, what stops)}."""
    out = {}
    if not samples:
        return out
    now, cur = samples[-1]
    for name, (limit, stops) in limits.items():
        mb = cur.get(name)
        if not isinstance(mb, (int, float)) or not isinstance(limit, (int, float)) or limit <= 0:
            continue
        rate = mb_per_day(samples, name)
        days = round(max(0.0, limit - mb) / rate, 1) if rate and rate > 0 else None
        share = mb / limit
        state = ("page" if share >= PAGE_SHARE or (days is not None and days < PAGE_DAYS) else
                 "warn" if share >= WARN_SHARE or (days is not None and days < WARN_DAYS) else "ok")
        out[name] = {"mb": mb, "limit_mb": round(limit, 3 if name in _RECEIPT_KEYS else 1),
                     "share": round(share, 3), "mb_per_day": rate, "days_left": days,
                     "full_on": time.strftime("%Y-%m-%d", time.gmtime(now + days * DAY)) if days is not None and days < 3650 else None,
                     "state": state, "stops": stops}
    if "rewrite_reserve" in out and all(k in cur for k in (
            "largest_file", "rewrite_mb", "physical_headroom_mb", "worker_headroom_mb")):
        # The largest file can change identity. Growth is measured on the
        # actual per-snapshot maximum, never estimated from a whole directory.
        row = out["rewrite_reserve"]
        row.update(largest_file_mb=cur["largest_file"],
                   largest_file_mb_per_day=mb_per_day(samples, "largest_file"),
                   rewrite_mb=cur["rewrite_mb"], physical_headroom_mb=cur["physical_headroom_mb"],
                   worker_headroom_mb=cur["worker_headroom_mb"],
                   basis="measured_growth" if row["mb_per_day"] is not None else "current_size_only")
    return out


def worst(rows):
    return max((r["state"] for r in rows.values()), key=RANK.get, default="ok")


# ----------------------------------------------------------------------------------------------------- sports service

def sports_limits(o, trial_cap, pg04_cap, markets_cap):
    """(sizes, limits) from one ops() snapshot: no file is opened. Disk figures are MB (1e6), the capped stores MiB, as ops has them."""
    sizes, limits = {}, {}

    def put(name, mb, limit, stops):
        if isinstance(mb, (int, float)) and isinstance(limit, (int, float)) and limit > 0:
            sizes[name], limits[name] = mb, (limit, stops)
    feeds = o.get("feeds") or {}
    cap, disk, areas = feeds.get("store_cap") or {}, feeds.get("disk") or {}, feeds.get("data_mb") or {}
    put("data_dir", sum(v for v in areas.values() if isinstance(v, (int, float))) or None, cap.get("cap_mb"), "every sports feed (ingestion pause)")
    put("disk", disk.get("used_mb"), (disk.get("total_mb") or 0) - (cap.get("free_floor_mb") or 0), "every sports feed (free-space floor)")
    # Track how fast the rewrite margin itself is disappearing. The ordinary
    # data_dir estimate holds today's worker cap fixed. That cap falls as the
    # largest file grows. Use the stricter of the logical and physical room,
    # so reserved filesystem blocks and unrelated files cannot inflate it.
    # An explicit cap is a different policy and never implies this margin.
    if cap.get("rule") == "disk_minus_rewrite_room" and "data_dir" in sizes:
        fields = [cap.get(k) for k in ("disk_total_mb", "free_mb", "free_floor_mb",
                                        "largest_file_mb", "rewrite_factor")]
        if all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in fields):
            total, free, floor, largest, factor = fields
            if floor < total and free <= total and factor > 0 and 0 < largest <= total:
                reserve = largest * factor
                logical = cap["cap_mb"] - sizes["data_dir"]
                physical = free - floor - reserve
                sizes.update(largest_file=largest, rewrite_mb=reserve,
                             worker_headroom_mb=logical, physical_headroom_mb=physical)
                put("rewrite_reserve", total - floor - min(physical, logical), total - floor,
                    "rewrite room exhausted or sports ingestion paused, whichever comes first")
    for sport, st in (o.get("expansion_storage") or {}).items():
        if not isinstance(st, dict) or not st.get("enabled"):
            continue
        side, other = st.get("side_stores") or {}, st.get("other_mb") or {}
        for name, stops in (("forecasts", "new grades: an unsaved forecast is not published"), ("learning", "new learning predictions")):
            s = side.get(name) or {}
            put(f"{sport}_{name}", s.get("live_mb"), s.get("hard_mb"), stops)
        put(f"{sport}_trials", other.get("opportunity-1214.db"), trial_cap * 0.8 / 1048576, "new forecast trial records")
        put(f"{sport}_calibration", other.get("pg04-forward-1213.db"), pg04_cap / 1048576 - 2, "forward calibration records")
        put(f"{sport}_markets", other.get("markets.db"), markets_cap / 1048576, "exchange price log")
    shadow = o.get("new_sports_shadow")
    if not isinstance(shadow, dict):
        shadow = {}
    # Both values come from one runner summary, already in decimal MB. The
    # writer accounts for reusable pages and applies its 90% write stop.
    # Neither file sizes nor configured caps can stand in for a missing pair.
    live, stops = shadow.get("store_live_mb"), shadow.get("store_write_stop_mb")
    if isinstance(live, dict) and isinstance(stops, dict):
        for name, reason in _RECEIPT_STOPS.items():
            used, stop = live.get(name), stops.get(name)
            # Same numeric bounds as capture_health.shadow_status.
            if (type(used) in (int, float) and 0 <= used <= 1e10
                    and type(stop) in (int, float) and 0.001 <= stop <= 1e10):
                put("new_sports_" + name, used, stop, reason)
    for key, name in (("workload", "new_sports_trials"), ("one_side", "new_sports_one_side")):
        report = shadow.get(key)
        b = report.get("bytes") if isinstance(report, dict) else None
        if type(b) in (int, float) and 0 <= b <= 1e10:
            put(name, b / 1048576, trial_cap * 0.8 / 1048576, "new forecast trial records")
    files = (o.get("new_sports_import") or {}).get("storage")
    for name, f in (files if isinstance(files, dict) else {}).items():
        if isinstance(f, dict):
            put(f"history_{name}", f.get("file_mib"), f.get("limit_mib"), "new history rows (the originals stay queued)")
    for name, mb in areas.items():       # each area's growth, to explain the total (no limit of its own)
        if isinstance(mb, (int, float)) and mb >= 50:
            sizes["area_" + name] = mb
    # Decimal MB, fixed aliases from the metadata pass. These are already
    # counted in data_dir. They must never add a second limit or alert.
    for name, mb in (feeds.get("writer_mb") or {}).items():
        if type(mb) in (int, float) and 0 <= mb <= 1e10:
            sizes["writer_" + name] = mb
    return sizes, limits


def alerts(rows):
    return [{"level": r["state"], "code": "storage_rewrite_reserve" if name == "rewrite_reserve" else "storage_runway",
             "detail": dict(r, store=name)}
            for name, r in sorted(rows.items()) if r["state"] != "ok"]
