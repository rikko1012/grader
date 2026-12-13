"""Use the same player observations as the shadow forecast, without changing it."""

import time
from pathlib import Path
from forecast_feedback import opponents as trial
from . import research, settle, store


def reference(f):
    # The settlement sweep follows the latest receipt. Changes to the model
    # inputs or price alone must not lose the frozen first forecast. A different
    # participant, period, stat, book, start or side set cannot match.
    i, q = f["identity"], f["quote"]
    return (
        f["platform"],
        str(f["offer_id"]),
        f["event_id"],
        f["player_id"],
        str(i["team_id"]),
        str(i["opponent_id"]),
        f["market"],
        f["period"],
        float(f["line"]),
        f["start_at"],
        i["source_start"],
        sorted(q["sides"]),
        q.get("variant"),
        f["version"],
        f["artifact_sha256"],
    )


def prediction(f, rows):
    sport, market, period = f["sport"], f["market"], f["period"]
    if (
        not trial.on()
        or f["status"] != "ok"
        or f["availability_mode"] != "observed"
        or (market, period) not in trial.ELIGIBLE.get(sport, ())
        or set(f["quote"]["sides"]) != {"over", "under"}
        or f["quote"].get("variant") != "standard"
        or f["quote"].get("fresh") is not True
    ):
        return None
    i, cutoff = f["identity"], f["forecast_at"]
    opp = i["opponent_id"]
    if not i["resolved"] or not opp or str(opp) == str(i["team_id"]):
        return None
    start = min(f["start_at"], i["source_start"], key=trial.ts)
    card = research.card(
        rows,
        sport,
        i["player_id"],
        market,
        f["line"],
        period,
        positions=settle.positions(period),
        before=start,
        known_by=cutoff,
        game_limit=120,
    )
    games = []
    for g in card["games"]:
        context = g.get("context") or {}
        contexts = context.get("map_contexts") or [context]
        if sport == "valorant" or any(c.get("opponent_id") is not None for c in contexts):
            if not all(str(c.get("opponent_id")) == str(opp) for c in contexts):
                continue
        elif str(g["opponent"]) != str(opp):
            continue
        games.append((g["event_id"], g["start"], g["known_at"], g["value"]))
    return trial.forecast(
        sport=sport,
        platform=f["platform"],
        stat=market,
        period=period,
        event=i["event_id"],
        player=i["player_id"],
        version=f["version"] + "@" + f["artifact_sha256"],
        ref=reference(f),
        line=f["line"],
        base=f["projection"],
        made=cutoff,
        start=start,
        meetings=trial.sample(i["event_id"], opp, games, cutoff),
    )


def resolution(f, receipt):
    if (
        f.get("status") == "ok"
        and (f["market"], f["period"]) in trial.ELIGIBLE.get(f["sport"], ())
        and trial.on()
        and receipt["status"] in ("win", "loss", "push", "void")
    ):
        value = None if receipt["status"] == "void" else receipt["value"]
        return trial.resolved(f["sport"], reference(f), value, receipt["settled_at"])


def submit(root, feedback, outcomes, budget=0.2):
    """Post-publication only. Up to 32 relevant pregame reads. No extra feed calls."""
    if not trial.on():
        return {}
    valid, skipped, seen = [], 0, 0
    end = time.monotonic() + budget
    for f, result in feedback:
        if result is not None or (f["market"], f["period"]) not in trial.ELIGIBLE.get(f["sport"], ()):
            continue
        if time.monotonic() >= end or seen >= 32:
            skipped += 1
            continue
        try:
            seen += 1
            sport = f["sport"]
            rows = store.history(
                Path(root) / sport / "history.db",
                sport,
                f["identity"]["player_id"],
                500,
                as_of=f["forecast_at"],
            )
            p = prediction(f, rows)
            if p:
                valid.append(p)
        except (ValueError, KeyError, OverflowError, TypeError):
            skipped += 1
    status = trial.write(root, valid, outcomes)
    if skipped:
        status["skipped"] = skipped
    return status
