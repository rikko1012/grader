"""One bounded, private checkpoint of Dabble's polling hold.

Price retention is off unless the operator has explicit permission and enables
SCOUT_DABBLE_RESUME=1. Only the existing poller reads or replaces the file.
No response bodies, account data,
grades or derived prices. A restart cannot refresh an observation, extend the
normal freshness limit or remove a provider-imposed waiting period.
"""
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile


FORMAT = "dabble-public-dfs-main-v1"
MAX_BYTES = 6 * 1024 * 1024
MAX_GZIP = 2 * 1024 * 1024
# Last UTC second representable by HTTP-date. A genuine long Retry-After
# outlasts the default 6h hold; it is never a price freshness allowance.
MAX_UTC = 253402300799
FIELDS = ("sport", "raw_stat", "subject_id", "player", "team", "game_id", "line",
          "over", "under", "observed_at", "event_teams", "event_start")


def path(data_dir):
    # Never a .json.gz name: kvstore.migrate() moves every such file of this folder into its database at each start and deletes
    # it, so the hold was lost and every web release sent Dabble one more request (2026-12-23).
    return Path(data_dir) / ".cache" / "dabble-public-dfs-v1.hold"


def identity(p):
    f = p["feed"]
    source = [FORMAT, p["source"], p["sports"], p["stats"], f["base_url"], f["competitions"],
              f["competitions_path"], f["fixtures_path"], f["details_path"]]
    return hashlib.sha256(json.dumps(source, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _phase(value):
    # Diagnostic only. Never persist arbitrary provider text or fixture identifiers.
    if value == "competitions":
        return value
    for sport in ("cs2", "lol", "nba", "nfl"):
        if value in ("fixture list " + sport, "fixture details " + sport):
            return value
    return None


def expiry(row, age):
    """UTC-second precision, matching the board's seen_at. Never round up."""
    seen, start = row.get("observed_at"), row.get("event_start")
    if not number(seen) or not number(start) or seen <= 0 or start <= seen:
        return 0
    return int(min(start, seen + age))


def _price(side):
    return (isinstance(side, dict) and set(side) == {"offered", "price", "payout"} and side["payout"] is None
            and ((side["offered"] is False and side["price"] is None) or
                 (side["offered"] is True and number(side["price"]) and side["price"] > 1)))


def _valid(o, p, at):
    if not isinstance(o, dict) or set(o) != set(FIELDS):
        return False
    if not all(isinstance(o[k], str) and 0 < len(o[k]) <= 200 for k in
               ("sport", "raw_stat", "player", "subject_id", "team", "game_id")):
        return False
    return (o["raw_stat"] in p["stats"].get(o["sport"], {})
            and isinstance(o["event_teams"], list) and len(o["event_teams"]) <= 2
            and all(isinstance(t, str) and 0 < len(t) <= 200 for t in o["event_teams"])
            and number(o["line"]) and _price(o["over"]) and _price(o["under"])
            and (o["over"]["offered"] or o["under"]["offered"])
            and number(o["observed_at"]) and 0 < o["observed_at"] <= at
            and number(o["event_start"]) and o["observed_at"] < o["event_start"])


def save(data_dir, st, p):
    keep = os.environ.get("SCOUT_DABBLE_RESUME") == "1"
    if not keep and not st["failures"] and not path(data_dir).exists():
        return
    f, at, attempt = p["feed"], st["at"] if keep else None, st["attempt_at"]
    rows = []
    for row in (st["offers"][:f["max_offers"]] if keep else ()):
        if (not at or row.get("provider") != "dabble" or row.get("book") != "dabble" or
                row.get("source_at") is not None or expiry(row, f["stale_after_s"]) <= attempt):
            continue
        o = {k: row.get(k) for k in FIELDS}
        if _valid(o, p, at) and p["stats"][o["sport"]][o["raw_stat"]] == [row["stat"], row["period"]]:
            rows.append(o)
    doc = {k: st[k] for k in ("attempt_at", "next_at", "backoff_until", "failures", "last_status")}
    if doc["failures"] and (phase := _phase(st.get("read_phase"))):
        doc["read_phase"] = phase
    doc.update(at=at, format=FORMAT, source=identity(p), rows=rows)
    raw = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError("checkpoint too large")
    payload = gzip.compress(raw, compresslevel=1)
    if len(payload) > MAX_GZIP:
        raise ValueError("compressed checkpoint too large")
    dest = path(data_dir)
    dest.parent.mkdir(exist_ok=True)
    # Keep the previous generation intact until the replacement is complete.
    with tempfile.NamedTemporaryFile(dir=dest.parent, prefix="dabble-", delete=False) as tmp:
        try:
            tmp.write(payload)
            tmp.close()
            os.replace(tmp.name, dest)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)


def load(data_dir, p, now, norm):
    src = path(data_dir)
    if not src.is_file() or src.stat().st_size > MAX_GZIP:
        return None
    with gzip.open(src, "rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        return None
    d = json.loads(raw)
    if not isinstance(d, dict) or d.get("format") != FORMAT or d.get("source") != identity(p):
        return None
    f = p["feed"]
    attempt, at = d["attempt_at"], d["at"]
    status, failures = d["last_status"], d["failures"]
    if os.environ.get("SCOUT_DABBLE_RESUME") != "1":
        at = None
        if not failures:
            return None
    if not (number(attempt) and 0 < attempt <= now and (at is None or number(at) and 0 < at <= attempt)
            and type(failures) is int and 0 <= failures <= 1000000
            and (status is None or type(status) is int and 100 <= status <= 599)
            and number(d["next_at"]) and number(d["backoff_until"])
            and attempt <= d["next_at"] <= MAX_UTC
            and (d["next_at"] <= attempt + max(21600, f["refused_backoff_s"])
                 or (failures and d["backoff_until"] == d["next_at"]))
            and 0 <= d["backoff_until"] <= d["next_at"]
            and isinstance(d["rows"], list) and len(d["rows"]) <= f["max_offers"]):
        return None
    if now >= d["next_at"] and (not at or now >= int(at + f["stale_after_s"])):
        if not failures:
            return None
        # A process can boot just after the refusal window. Preserve its recovery
        # state for the one discovery request and gradual ramp, never stale rows.
        at = None
    rows = []
    if at:
        for o in d["rows"]:
            if not _valid(o, p, at) or expiry(o, f["stale_after_s"]) <= now:
                continue
            stat, period = p["stats"][o["sport"]][o["raw_stat"]]
            rows.append(dict(o, provider="dabble", book="dabble", stat=stat, period=period, source_at=None,
                             player_norm=norm(o["player"]), team_norm=norm(o["team"])))
    # Restore only the poller's own timing fields. Even a cache with no usable rows
    # can carry a refusal. Never restore routes, credentials, request headers or ETags.
    return dict(at=at, parsed_at=at, attempt_at=attempt, next_at=d["next_at"], backoff_until=d["backoff_until"],
                failures=failures, last_status=status, offers=rows,
                read_phase=_phase(d.get("read_phase")) if failures else None,
                last_error=(f"HTTP {status}" if status else "previous poll failed") if failures else None)
