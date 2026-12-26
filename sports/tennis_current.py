"""Use an already collected tennis partition between normal quote builds.

A tennis job may be 180s apart and use a combined read already 120s old.
On the next read, prefer the newer complete publication on disk. Never send a
network request, republish old lines as new, or extend the main board clock.
Only the sports snapshot lock calls apply(). The one saved partition lets a
legitimate withdrawal survive a damaged archive until the worker catches up.
"""
import json
import os

from . import pp_slate, expansion_offers, expansion_ladder
from .contracts import parse_utc

MAX_BYTES = 3_000_000
MAX_ROWS = 3200
_LATEST = {}


def partition(sport):
    if (sport != "tennis" or os.getenv("SCOUT_TENNIS_CURRENT_PP", "1") == "0"
            or not pp_slate.enabled()):
        return None
    try:
        path = pp_slate.location()
        stat = path.stat()
        return path, stat.st_mtime_ns, stat.st_size, expansion_ladder.enabled()
    except OSError:
        return (pp_slate.location(), 0, 0, expansion_ladder.enabled())


def _read(sig, now, after, reduce):
    path, _, size, ladder = sig
    if not size:
        return None
    with pp_slate.Current(path, now) as snap:
        if snap.at <= after:
            return None
        header = snap.header
        listed = header.get("listed")
        n = header["counts"]["5"]
        if (not isinstance(listed, dict) or not header.get("received")
                or type(n) is not int or not 0 <= n <= MAX_ROWS
                or listed.get("5", ["TENNIS", 0]) != ["TENNIS", n]
                or any(val[0] == "TENNIS" and val[1] and k != "5" for k,val in listed.items())):
            raise ValueError("unconfirmed tennis partition")
        if snap.z.getinfo("5").file_size > MAX_BYTES:
            raise ValueError("oversize tennis partition")
        doc = snap.league(5, max_bytes=MAX_BYTES)
        at = snap.observed
        names = [v["attributes"]["name"] for v in doc["included"]
                 if v["type"] == "league" and str(v["id"]) == "5"]
        if n and names != ["TENNIS"]:
            raise ValueError("wrong tennis league")
        ids = {str(r["id"]) for r in doc["data"]
               if str(r["relationships"]["league"]["data"]["id"]) == "5"}
        if len(ids) != n:
            raise ValueError("ambiguous tennis partition")
        extra = None
        if ladder:
            try:
                capture = expansion_ladder.Capture("tennis", at)
                capture.add(doc, 5)
                extra = capture.document()
            except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError):
                pass
        picked = reduce(doc, 10**9, at)
        rows = expansion_offers.prizepicks(doc, "tennis", at)
        if any(str(row["offer_id"]) not in ids or row["platform"] != "prizepicks"
               or row["sport"] != "tennis" for row in rows):
            raise ValueError("wrong tennis binding")
        if picked["seen"] != n or (n and not rows):
            raise ValueError("unreadable tennis partition")
        return snap.at, rows, dict(ok=True, checked_at=at, offers=len(rows),
                                   received=n, combined=True, partition=True), extra


def apply(data, sig, now, reduce, limit, ttl):
    """Replace this one source atomically. All other books keep their clocks."""
    if sig is None:
        return data, None
    sources = data.get("sources")
    src = sources.get("prizepicks") if isinstance(sources, dict) else None
    if (not isinstance(src, dict) or src.get("combined") is not True or src.get("ok") is not True
            or src.get("carried") or data.get("omitted_offers")):
        return data, None
    try:
        old = parse_utc(src["checked_at"]).timestamp()
        if (not 0 <= now - old or not isinstance(data.get("offers"), list)
                or any(not isinstance(r, dict) or "platform" not in r or
                       r["platform"] == "prizepicks" and parse_utc(r["observed_at"]).timestamp() > old + .000001
                       for r in data["offers"])):
            return data, None
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError):
        return data, None
    path = sig[0]
    last = _LATEST.get(path)
    if last and (last[0] <= old or not 0 <= now - last[0] < ttl):
        _LATEST.pop(path, None)
        last = None
    try:
        part = _read(sig, now, last[0] if last else old, reduce)
    except Exception as exc:
        # A damaged optional file cannot hide or refresh a valid independent feed.
        # Expose the failure as one bounded owner diagnostic, never an exception string.
        part = None
        data = dict(data, sources={**data["sources"], "prizepicks":dict(src, partition_error=type(exc).__name__)})
    chosen = part or last
    if not chosen:
        return data, None
    _, rows, status, extra = chosen
    if part is None and data["sources"]["prizepicks"].get("partition_error"):
        status = dict(status, partition_error=data["sources"]["prizepicks"]["partition_error"])
    merged = rows + [r for r in data["offers"] if r["platform"] != "prizepicks"]
    updated = dict(data, offers=merged, sources={**data["sources"], "prizepicks":status})
    if len(json.dumps(updated, separators=(",", ":"))) > limit:
        return dict(data, sources={**data["sources"], "prizepicks":dict(src, partition_error="Capacity")}), None
    if part:
        _LATEST.clear()
        _LATEST[path] = part
    return updated, extra if sig[3] else None
