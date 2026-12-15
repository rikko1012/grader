"""Background-only CBB point model for full-game scoring markets.

Read exactly the dated box scores that produced a joined forecast. The
current offer proof and price, probabilities, grades and eligibility stay
attached to the immutable ns-base-3 receipt. No new source requests.
"""
import json
import math
import time
from functools import lru_cache

from . import store

STATS = ("points", "pr", "pa", "pra")
MODEL = "workload-1@ef187d29fe1a87f618c0"
CONTROL = "e0ca1d26d4b51d2a3457fb06603e9016087d891eb5fe7c13cd9520e856c7de63"
MAX_SECONDS = 4.0


def prepare(pending, row, receipt, now):
    """Only called *after* an exact, fresh, prospective receipt/offer join."""
    from .member import _instant
    try:
        o, f, i = row["offer"], row["forecast"], row["identity"]
        if (o["sport"] != "cbb" or o["stat"] not in STATS or o["scope"] != "full_game"
                or o["variant"] != "standard" or f["version"] != "ns-base-3"
                or f["artifact_sha256"] != CONTROL or not receipt.get("inputs_hash")
                or not receipt["quote"]["fresh"] or row.get("inferred_roster")
                or not _instant(receipt["inputs_known_through"]) <= _instant(f["forecast_at"])
                <= _instant(f["captured_at"]) <= now < _instant(receipt["identity"]["source_start"])
                or row["policy"].get("letters")):
            return
        prior = receipt["prior"][0]["shrunk_rate"]
        keys = tuple(g["revision"] for g in receipt["inputs"] if "rate" in g["used_for"])
        if (type(prior) not in (int, float) or not math.isfinite(prior) or prior < 0
                or not 3 <= len(keys) == len(set(keys)) <= 20 or not all(keys)):
            return
        pending[f["id"]] = (i["event_id"], i["player_id"], o["stat"], f["forecast_at"], prior, keys)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError, OverflowError):
        return


def _predict(data, read, worker):
    event, player, stat, at, prior, keys = data
    history = read(player, at)
    if not all(key in history for key in keys):
        return
    rows = [history[key] for key in keys]
    fc = dict(sport="cbb", player_id=player, event_id=event, market=stat, forecast_at=at,
              period="full_game", prior=[{"shrunk_rate": prior}])
    result = worker.candidate(fc, rows)
    value = result.get("candidate")
    if type(value) not in (float, int) or not math.isfinite(value) or not 0 < value <= 200:
        return
    proof = result["evidence"]
    if not (0 < proof["minutes"] <= 70 and 3 <= proof["appearances"] <= len(rows)
            and 0 <= proof["recent_start_share"] <= 1):
        return
    return {"model": worker.VERSION, "mean": value, "minutes": proof["minutes"],
            "games": proof["appearances"], "starts": proof["recent_start_share"],
            "five_fouls": proof["five_foul_games"]}


def attach(path, doc, pending, room, seconds):
    """Optional enrichment may use spare bytes only, never displace a line."""
    from . import workload
    if (not pending or room < 256 or seconds <= 0 or not path.is_file()
            or doc.get("sport") != "cbb" or workload.VERSION != MODEL):
        return
    end = time.monotonic() + min(seconds, MAX_SECONDS)
    counts = doc["counts"]
    added = failed = 0
    with store.history_batch() as lookup:
        @lru_cache(maxsize=8)
        def read(player, at):
            return {g["_revision"]: g for g in lookup(path, "cbb", player, 500, as_of=at)}

        try:
            for row in doc["rows"]:
                f = row.get("forecast") or {}
                data = pending.get(f.get("id"))
                if not data:
                    continue
                if room < 256 or time.monotonic() >= end:
                    counts["rotation_limited"] = 1
                    break
                try:
                    point = _predict(data, read, workload)
                    if not point:
                        continue
                    cost = len(json.dumps({"rotation": point}, allow_nan=False).encode())
                    if cost <= room:
                        row["rotation"] = point
                        added += 1
                        room -= cost
                except Exception:  # malformed/missing history never erases a joined estimate
                    failed += 1
        finally:
            read.cache_clear()
    counts["rotation"] = added
    counts["rotation_eligible"] = len(pending)
    if failed:
        counts["rotation_errors"] = failed
