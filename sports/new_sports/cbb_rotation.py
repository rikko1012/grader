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
COLD_MAX_SECONDS = 12.0  # only from unused CBB time, after all offers have a place


def prepare(pending, row, receipt, now):
    """Only called *after* an exact, fresh, prospective receipt/offer join."""
    from .member import _instant
    from history_point.rate_projection import descriptive_letter
    try:
        o, f, i = row["offer"], row["forecast"], row["identity"]
        if (o["sport"] != "cbb" or o["stat"] not in STATS or o["scope"] != "full_game"
                or o["variant"] != "standard" or f["version"] != "ns-base-3"
                or f["artifact_sha256"] != CONTROL or not receipt.get("inputs_hash")
                or not receipt["quote"]["fresh"] or row.get("inferred_roster")
                or not _instant(receipt["inputs_known_through"]) <= _instant(f["forecast_at"])
                <= _instant(f["captured_at"]) <= now < _instant(receipt["identity"]["source_start"])
                or (row["policy"].get("letters") and not descriptive_letter(row["policy"]))):
            return
        prior = receipt["prior"][0]["shrunk_rate"]
        inputs = [g for g in receipt["inputs"] if "rate" in g["used_for"]]
        keys = tuple(g["revision"] for g in inputs)
        if (type(prior) not in (int, float) or not math.isfinite(prior) or prior < 0
                or not 3 <= len(keys) == len(set(keys)) <= 20 or not all(keys)):
            return
        events = tuple(g.get("event_id") if isinstance(g.get("event_id"), str) else None for g in inputs)
        pending[f["id"]] = (i["event_id"], i["player_id"], o["stat"], f["forecast_at"], prior, keys, events)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError, OverflowError):
        return


def _predict(data, read, worker, *, retain=None):
    event, player, stat, at, prior, keys = data[:6]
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
    if retain is not None and proof["appearances"] == len(rows):
        try:
            retain(rows)
        except Exception:
            pass  # Fantasy capture may never suppress a rotation estimate.
    return {"model": worker.VERSION, "mean": value, "minutes": proof["minutes"],
            "games": proof["appearances"], "starts": proof["recent_start_share"],
            "five_fouls": proof["five_foul_games"]}


def attach(path, doc, pending, room, seconds, *, dfs=None):
    """Optional enrichment may use spare bytes only, never displace a line."""
    from . import workload
    if (not pending or room < 256 or seconds <= 0 or not path.is_file()
            or doc.get("sport") != "cbb" or workload.VERSION != MODEL):
        return
    start = time.monotonic()
    counts = doc["counts"]
    added = failed = 0
    # Group work, never the board. A player often has two books and four
    # markets interleaved with hundreds of other quotes. Reuse a single
    # snapshot only for the same player and exact original forecast clock.
    by_clock = {}
    for row in doc["rows"]:
        data = pending.get((row.get("forecast") or {}).get("id"))
        if data:
            by_clock.setdefault((data[1], data[3]), []).append((row, data))
    # No extra time for small slates. Preserve at least seven seconds for
    # CBB matchup history whenever using the larger cold-read allowance.
    allowance = MAX_SECONDS
    if len(by_clock) >= 24:
        allowance = max(allowance, min(COLD_MAX_SECONDS, seconds - 7.0))
    end = start + min(seconds, allowance)
    games = {}
    for key, group in by_clock.items():
        ids = {eid for _, data in group for eid in (data[6] if len(data) > 6 else (None,))}
        if 0 < len(ids) <= 40 and all(isinstance(e, str) and e for e in ids):
            games[key] = tuple(sorted(ids))
    with store.history_batch() as lookup:
        @lru_cache(maxsize=2)
        def window(player, at, limit):
            opts = {}
            if limit == 40 and (player, at) in games:
                opts["_cbb_events"] = games[player, at]
            rows = lookup(path, "cbb", player, limit, as_of=at, **opts)
            counts["rotation_history_reads"] = counts.get("rotation_history_reads", 0) + 1
            counts["rotation_games_read"] = counts.get("rotation_games_read", 0) + len(rows)
            return {g["_revision"]: g for g in rows}

        @lru_cache(maxsize=16)
        def predict(data):
            def read(player, at):
                # Up to 20 games are inputs. DNPs or missing stats can put a
                # required revision deeper in history. Preserve the full read
                # in that case, with the original cutoff on both queries.
                recent = window(player, at, 40)
                if all(k in recent for k in data[5]):
                    return recent
                return window(player, at, 500)
            # Called synchronously on the first exact cache miss. Never load a
            # history page for this optional detail or transplant a cache hit
            # to another offer. The final pass rejects duplicate anchors.
            retain = None
            if dfs is not None and data[2] == "points":
                retain = lambda games: dfs.observe(row, data, games)
            return _predict(data, read, workload, retain=retain)

        try:
            for row, data in (pair for group in by_clock.values() for pair in group):
                if room < 256 or time.monotonic() >= end:
                    counts["rotation_limited"] = 1
                    break
                try:
                    point = predict(data)
                    if not point:
                        continue
                    cost = len(json.dumps({"rotation": point}, allow_nan=False).encode())
                    if cost <= room:
                        row["rotation"] = point.copy()
                        added += 1
                        room -= cost
                except Exception:  # malformed/missing history never erases a joined estimate
                    failed += 1
        finally:
            window.cache_clear()
            predict.cache_clear()
    counts["rotation"] = added
    counts["rotation_eligible"] = len(pending)
    counts["rotation_ms"] = round(1000 * (time.monotonic() - start))
    if failed:
        counts["rotation_errors"] = failed
