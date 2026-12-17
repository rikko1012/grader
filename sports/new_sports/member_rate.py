"""Small, optional last step of the sports snapshot. No request-time fitting."""

import hashlib
import json
import os
import time
from collections import defaultdict

from history_point import rate_projection as contract

from . import forecast, history_fit_1217 as fitted, store

BUDGET = 2.0
NHL_MAX_SECONDS = 8.0
NHL_SECONDS_PER_READ = 0.030


def _window(sport, reads, seconds):
    # The cold 247-read slate took 17 ms per player/timestamp. Repriced offers
    # sharing that group cost one history read, regardless of quote count.
    # Stop as soon as the work is done. The remaining board time always wins.
    cap = BUDGET
    if sport == "nhl" and os.environ.get("SPORTS_NHL_WORKLOAD_WINDOW_1217", "1") == "1":
        cap = min(NHL_MAX_SECONDS, max(cap, reads * NHL_SECONDS_PER_READ))
    return min(cap, seconds - 0.15)


def prepare(pending, row, receipt, now, env):
    from .member import _instant

    try:
        if not contract.supported(row, env):
            return
        o, f = row["offer"], row["forecast"]
        i, q, at = receipt["identity"], receipt["quote"], receipt["forecast_at"]
        if (
            fitted.VERSION != contract.VERSION
            or receipt["sport"] != o["sport"]
            or receipt["status"] != "ok"
            or receipt["availability_mode"] != "observed"
            or receipt["evidence"] != "prospective"
            or receipt["shadow"]["clock"] != "wall"
            or not receipt["inputs_hash"]
            or not i["resolved"]
            or not i["team_id"]
            or not i["opponent_id"]
            or str(i["team_id"]) == str(i["opponent_id"])
            or receipt["event_id"] != i["event_id"]
            or receipt["player_id"] != i["player_id"]
            or i["event_id"] != row["identity"]["event_id"]
            or i["player_id"] != row["identity"]["player_id"]
            or receipt["market"] != o["stat"]
            or receipt["period"] != o["scope"]
            or q["variant"] != "standard"
            or sorted(q["sides"]) != ["over", "under"]
            or q["fresh"] is not True
            or q["platform"] != receipt["platform"]
            or q["platform"] != o["platform"]
            or str(q["offer_id"]) != str(o["offer_id"])
            or q["stat"] != o["stat"]
            or q["scope"] != o["scope"]
            or q["line"] != o["line"]
            or forecast._digest(q) != f["quote_hash"]
            or at != f["forecast_at"]
            or not 0
            <= (_instant(at) - _instant(receipt["quote_known_at"])).total_seconds()
            < forecast.QUOTE_FRESH_S
            or not _instant(receipt["inputs_known_through"])
            <= _instant(at)
            <= _instant(f["captured_at"])
            <= now
            < _instant(i["source_start"])
        ):
            return
        pending[f["id"]] = (
            i["player_id"],
            at,
            i["event_id"],
            i["team_id"],
            o["stat"],
            receipt["inputs_hash"],
        )
    except contract.ERRORS:
        return


def attach(path, doc, pending, room, seconds):
    if (
        not pending
        or seconds < 0.25
        or room < 512
        or fitted.VERSION != contract.VERSION
    ):
        return
    start = time.monotonic()
    sport, counts = doc["sport"], doc["counts"]
    groups = defaultdict(list)
    for row in doc["rows"]:
        data = pending.get((row.get("forecast") or {}).get("id"))
        if data:
            groups[data[:2]].append((row, data))
    allowance = _window(sport, len(groups), seconds)
    end = start + allowance
    stats = {
        "window_ms": round(1000 * allowance),
        "eligible": sum(map(len, groups.values())),
        "display": 0,
        "errors": 0,
        "reads": 0,
    }
    with store.history_batch() as read:
        for (player, at), group in groups.items():
            if time.monotonic() >= end or room < 512:
                stats["limited"] = 1
                break
            try:
                rows = read(path, sport, player, 500, as_of=at)
                stats["reads"] += 1
            except Exception:
                stats["errors"] += 1
                continue
            # Only this player's rows at a single forecast time are in memory.
            cache = {}
            for row, data in group:
                if time.monotonic() >= end or room < 512:
                    stats["limited"] = 1
                    break
                try:
                    _, _, event, team, stat, original = data
                    key = (event, team, stat)
                    if key not in cache:
                        f = dict(
                            sport=sport,
                            market=stat,
                            player_id=player,
                            event_id=event,
                            forecast_at=at,
                            period="full_game",
                            identity={"team_id": team},
                        )
                        cache[key] = fitted.candidate(f, rows)
                    item = cache[key]
                    value = item.get("candidate")
                    if not value or not 0 < value <= contract.LIMITS[sport][stat]:
                        stats["unavailable"] = stats.get("unavailable", 0) + 1
                        continue
                    proof = item["evidence"]
                    data_hash = hashlib.sha256(
                        (original + "|" + proof["history"]).encode()
                    ).hexdigest()
                    point = dict(
                        version=fitted.VERSION,
                        games=proof["games"],
                        mean=value,
                        evidence=data_hash,
                    )
                    payload = [point, contract.seal(row, point)]
                    size = len(
                        json.dumps({"workload": payload}, allow_nan=False).encode()
                    )
                    if size <= room:
                        row["workload"] = payload
                        stats["display"] += 1
                        room -= size
                except Exception:
                    stats["errors"] += 1
    stats["ms"] = round(1000 * (time.monotonic() - start))
    counts["workload"] = stats
