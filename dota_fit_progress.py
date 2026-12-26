"""Bounded, best-effort owner diagnostics for one admitted fit per pass child.

Stage values are measured on entry. Peak means process high-water where
supported, not memory allocated by that stage. No maps, error text or IDs.
The fit marker, never this journal, controls admission, recovery and retries.
"""
import json
import time


_STAGES = ("load_maps", "examples", "evaluate", "assemble", "save_bundle")
_RESULTS = ("running", "ok", "error", "memory_error", "watchdog", "interrupted", "timeout", "exit", "pressure")
_HISTORY = 6
_active = None


def _number(value):
    if type(value) in (int, float) and 0 <= value < 10**12:
        return value


def _point(stage, rss, peak, rows=None, elapsed=None):
    if stage in _STAGES:
        point = {"stage": stage, "rss_mb": _number(rss), "peak_rss_mb": _number(peak)}
        if type(rows) is int and _number(rows) is not None:
            point["rows"] = rows
        if _number(elapsed) is not None:
            point["elapsed_s"] = elapsed
        return point


def _read(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(16385)
        if len(data) <= 16384:
            return json.loads(data)
    except Exception:
        return None


def _clean(point):
    if isinstance(point, dict):
        return _point(point.get("stage"), point.get("rss_mb"), point.get("peak_rss_mb"),
                      point.get("rows"), point.get("elapsed_s"))


def history(folder):
    """Whitelist fields on read, including after a restart or a corrupt journal."""
    try:
        records = []
        for row in (_read(folder / "cache" / "fit_progress.json") or [])[-_HISTORY:]:
            start = _number(row.get("started_at"))
            if not start or row.get("result") not in _RESULTS:
                continue
            stages = [p for item in row["stages"][:len(_STAGES)] if (p := _clean(item))]
            if not stages:
                continue
            record = {"started_at": start, "result": row["result"], "stages": stages}
            last = _clean(row.get("last_sample"))
            if row["result"] == "running":
                # The watcher owns its own file. A killed child can leave just
                # this sample or the over-limit receipt. Never mix attempts.
                for name in ("cache/fit_sample.json", "pass_watch.json"):
                    doc = _read(folder / name)
                    if isinstance(doc, dict) and doc.get("fit_started_at") == start:
                        last = _point(doc.get("fit_stage"), doc.get("rss_mb"), doc.get("peak_rss_mb"),
                                      elapsed=doc.get("fit_elapsed_s")) or last
            if last:
                record["last_sample"] = last
            records.append(record)
        return records
    except Exception:
        return []


def begin(folder, started_at, write, measure):
    global _active
    try:
        record = {"started_at": started_at, "result": "running", "stages": []}
        _active = {"records": history(folder)[1 - _HISTORY:] + [record], "folder": folder,
                   "write": write, "measure": measure, "band": 0, "clock": time.monotonic()}
        stage("load_maps")
    except Exception:
        _active = None


def stage(name=None, rows=None, *, result=None):
    try:
        live = _active
        if not live:
            return
        record = live["records"][-1]
        rss, peak = live["measure"]()
        elapsed = round(time.monotonic() - live["clock"], 1)
        if result:
            record["result"] = result
            record["last_sample"] = _point(record["stages"][-1]["stage"], rss, peak, elapsed=elapsed)
        else:
            record["stages"].append(_point(name, rss, peak, rows, elapsed))
        live["write"](live["folder"] / "cache" / "fit_progress.json", live["records"])
    except Exception:
        pass


def detach():
    global _active
    _active = None


def observe(rss, peak, stopping):
    """Use the existing one-second watcher. No extra poll or write per tick.
    At most one small write per new 64 MB band below the limit. On exit use
    the worker's existing emergency write instead.
    """
    try:
        live = _active
        if live and rss is not None:
            record = live["records"][-1]
            if record["result"] == "running" and record["stages"]:
                sample = {"fit_started_at": record["started_at"], "fit_stage": record["stages"][-1]["stage"],
                          "fit_elapsed_s": round(time.monotonic() - live["clock"], 1),
                          "peak_rss_mb": _number(peak)}
                if stopping:
                    return sample
                if rss // 64 > live["band"]:
                    live["band"] = rss // 64
                    live["write"](live["folder"] / "cache" / "fit_sample.json", {**sample, "rss_mb": _number(rss)})
    except Exception:
        pass
    return {}


def interrupted(folder, started_at, reason, write, watch_exit):
    try:
        records = history(folder)
        if records and records[-1]["started_at"] == started_at and records[-1]["result"] == "running":
            result = {f"pass_exit_{watch_exit}": "watchdog", "pass_timeout_kill": "timeout",
                      "interrupted": "interrupted", "memory_admission": "pressure"}.get(reason, "exit")
            records[-1]["result"] = result
            write(folder / "cache" / "fit_progress.json", records)
    except Exception:
        pass
