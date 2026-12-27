"""Small, optional last step of the sports snapshot. No request-time fitting."""

import hashlib
import json
import os
import time
from collections import defaultdict

from history_point import rate_projection as contract

from . import forecast, history_fit_1217 as fitted, store, workload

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


def _prior(receipt):
    try:
        value = receipt["prior"][0]["shrunk_rate"]
        if type(value) in (float, int) and 0 <= value < float("inf"):
            return value
    except contract.ERRORS:
        pass


def _total(f, rows, prior):
    # Same pregame observations, quote and shrinkage prior as the issued
    # workload trial. A missing role, short sample or version drift falls
    # back to the existing rate model using the same frozen history.
    if prior is not None and workload.VERSION == contract.ROTATION:
        try:
            fc = dict(f, prior=[{"shrunk_rate": prior}])
            point = workload.candidate(fc, rows)
            proof = point["evidence"]
            if (
                5 <= proof["appearances"] <= 20
                and 0 < proof["minutes"] <= 70
                and 0 <= proof["recent_start_share"] <= 1
                and 0 < point["candidate"] <= contract.LIMITS["cbb"][f["market"]]
            ):
                return workload.VERSION, point, proof["appearances"]
        except contract.ERRORS:
            pass
    item = fitted.candidate(f, rows)
    return fitted.VERSION, item, item.get("evidence", {}).get("games")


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
            or q["sides"] != o["sides"]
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
            _prior(receipt) if contract.use_rotation(o["sport"], o["stat"], env) else None,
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
    # Keep two-way groups first under the existing time/byte budgets. A
    # one-sided quote on the same player and clock reuses that exact read.
    for single in (False, True):
        for row in doc["rows"]:
            data = pending.get((row.get("forecast") or {}).get("id"))
            if data and (len(row["offer"].get("sides") or {}) == 1) == single:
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
    history_seconds = 0.0
    with store.history_batch() as read:
        items = groups.items()
        if sport == "nhl":
            from . import nhl_rate_batch
            items, read = nhl_rate_batch.prepare(read, path, groups, end, stats, time.monotonic)
        for (player, at), group in items:
            if time.monotonic() >= end or room < 512:
                stats["limited"] = 1
                break
            if sport == "nhl":
                started = time.monotonic()
            try:
                rows = read(path, sport, player, 500, as_of=at)
                stats["reads"] += 1
            except Exception:
                stats["errors"] += 1
                continue
            finally:
                if sport == "nhl":
                    history_seconds += time.monotonic() - started
            # Decode only this player's observations at the exact forecast time.
            cache = {}
            for row, data in group:
                if time.monotonic() >= end or room < 512:
                    stats["limited"] = 1
                    break
                try:
                    _, _, event, team, stat, original, *extra = data
                    prior = extra[0] if extra else None
                    key = (event, team, stat, prior)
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
                        cache[key] = _total(f, rows, prior)
                    version, item, games = cache[key]
                    value = item.get("candidate")
                    if not value or not 0 < value <= contract.LIMITS[sport][stat]:
                        stats["unavailable"] = stats.get("unavailable", 0) + 1
                        continue
                    proof = item["evidence"]
                    data_hash = hashlib.sha256(
                        (original + "|" + proof["history"]).encode()
                    ).hexdigest()
                    point = dict(
                        version=version,
                        games=games,
                        mean=value,
                        evidence=data_hash,
                    )
                    payload = [point, contract.seal(row, point)]
                    size = len(
                        json.dumps({"workload": payload}, allow_nan=False).encode()
                    )
                    if sport == "nhl" and time.monotonic() >= end:
                        stats["limited"] = 1
                        break
                    if size <= room:
                        row["workload"] = payload
                        stats["display"] += 1
                        room -= size
                except Exception:
                    stats["errors"] += 1
    stats["ms"] = round(1000 * (time.monotonic() - start))
    if sport == "nhl":
        stats["history_ms"] = round(1000 * history_seconds)
    counts["workload"] = stats
