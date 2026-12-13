"""Same-prematch-opponent trials for DLTV Maps 1-2. No extra provider reads."""

from collections import defaultdict
from datetime import datetime, timezone
import json
import time

from forecast_feedback import opponents as trial
import dota_history
from dota_projection_candidate import stat_key, observed_result


def _opponent(doc):
    lineup = doc["lineup"]
    d = doc["dltv"]
    pid, club = str(d["player_id"]), str(d["team_id"])
    two = {str(p[1]) for p in lineup}
    if (
        len(two) != 2
        or len(lineup) != 10
        or len({str(p[0]) for p in lineup}) != 10
        or not all(p[1] and p[0] for p in lineup)
        or sum(str(p[1]) == club for p in lineup) != 5
        or not any(str(p[0]) == pid and str(p[1]) == club for p in lineup)
    ):
        raise ValueError("roster")
    return (two - {club}).pop()


def _complete_map(g, teams):
    players = g["players"]
    return (
        g.get("map_id")
        and g.get("timing_verified") is True
        and len(players) == 10
        and all(p.get("team_id") and p.get("player_id") for p in players)
        and len({str(p["player_id"]) for p in players}) == 10
        and len(teams) == 2
        and all(sum(str(p["team_id"]) == t for p in players) == 5 for t in teams)
    )


def _sample(doc, by_player, market, last_hits):
    opp = _opponent(doc)
    meta = doc["dltv"]
    player = meta["player_id"]
    event = meta["series_id"]
    made = doc["made_at"]
    before = trial.ts(made)
    groups = defaultdict(list)
    for g, participant in by_player.get(player, ()):
        sid = g["series_id"]
        if sid == event or g["number"] not in (1, 2):
            continue
        groups[sid].append((g, participant))
    sample = []
    for sid, rows in groups.items():
        if (
            len(rows) != 2
            or {r[0]["number"] for r in rows} != {1, 2}
            or len({r[0]["map_id"] for r in rows}) != 2
            or len({r[1]["team_id"] for r in rows}) != 1
        ):
            continue
        own = rows[0][1]["team_id"]
        if not own or str(own) == opp:
            continue
        value = 0
        for g, p in rows:
            if (
                not _complete_map(g, {opp, str(own)})
                or p.get("player_id") != player
                or not trial.ts(g["started_at"])
                < trial.ts(g["ended_at"])
                <= trial.ts(g["observed_at"])
                <= before
            ):
                break
            if market == "ud_fantasy":
                val = dota_history.ud_fantasy_cents(
                    p.get("kills"), p.get("deaths"), p.get("assists"), last_hits.get((g["map_id"], player))
                )
            else:
                val = p.get(market)
                if not trial.number(val) or val < 0:
                    break
            if val is None:
                break
            value += val
        else:
            if market == "ud_fantasy":
                value = dota_history.fantasy_value(value)
            start = min((g["started_at"] for g, p in rows), key=trial.ts)
            latest = max((g["observed_at"] for g, p in rows), key=trial.ts)
            sample.append((sid, start, latest, value))
    return trial.sample(event, opp, sample, made)


def prediction(doc, by_player, last_hits=None):
    i, d = doc["identity"], doc["dltv"]
    if (
        set(doc["offered_sides"]) != {"over", "under"}
        or not doc["provenance"]["all_inputs_before_made_at"]
        or dota_history.scope_numbers(i["scope"]) != [1, 2]
    ):
        return None
    market = stat_key(i["stat"])
    if last_hits is not None:
        if "fantasy" not in i["stat"].casefold() or i["platform"] != "underdog" or not last_hits:
            return None
        market = "ud_fantasy"
    if (market, "maps1_2") not in trial.ELIGIBLE["dota"]:
        return None
    version = [i["model_version"], i["artifact_id"]]
    if last_hits is not None:
        version.append(i["fantasy_artifact_id"])
    if not all(version):
        return None
    start = min(
        (doc["start_utc"], d["series_start"], doc.get("verified_start") or doc["start_utc"]), key=trial.ts
    )
    return trial.forecast(
        sport="dota",
        platform=i["platform"],
        stat=market,
        period="maps1_2",
        event=d["series_id"],
        player=d["player_id"],
        version="@".join(map(str, version)),
        ref=doc["id"],
        line=i["line"],
        base=doc["projection"],
        made=doc["made_at"],
        start=start,
        meetings=_sample(doc, by_player, market, last_hits),
    )


def _result(doc, series, last_hits):
    sid = doc["dltv"]["series_id"]
    if not series:
        return None
    scoped = [g for g in series if g["number"] in (1, 2)]
    # Missing or unverified maps are missing evidence, not zero kills.
    # A later verified pass can supply them. Never pair an opponent trial
    # with a different match-up or silently accept a mid-series player swap.
    own = str(doc["dltv"]["team_id"])
    pid = str(doc["dltv"]["player_id"])
    if (
        len(scoped) != 2
        or {g["number"] for g in scoped} != {1, 2}
        or len({str(g["map_id"]) for g in scoped}) != 2
        or any(g["series_id"] != sid for g in series)
    ):
        return None
    teams = {str(p.get("team_id")) for p in scoped[0]["players"]}
    if doc.get("expected_opponent") and teams != {own, doc["expected_opponent"]}:
        return None
    if doc.get("lineup") and teams != {own, _opponent(doc)}:
        return None
    if any(
        not _complete_map(g, teams)
        or not any(str(p["player_id"]) == pid and str(p["team_id"]) == own for p in g["players"])
        for g in scoped
    ):
        return None
    first = min((g["started_at"] for g in series), key=trial.ts)
    if trial.ts(first) <= trial.ts(doc["made_at"]):
        return {"result": "void", "actual": None}
    if last_hits is None:
        return observed_result(
            dict(doc, source_series_id=sid, source_player_id=doc["dltv"]["player_id"]), series
        )
    import dota_fantasy

    # export_maps only returns DLTV finished series and uses their series
    # start in every row. No synthetic match score or forfeit attribution.
    return dota_fantasy.observed_result(doc, series, last_hits, {"started_at": first, "status": "finished"})


def observe(folder, con, maps, docs, last_hits=None, *, clock=time.time):
    if not trial.on():
        return {}
    kind = "dota" if last_hits is None else "dota-fantasy"
    at = clock()
    due = trial.due(folder, kind, at)
    if not docs and not due:
        return {}
    limit = time.monotonic() + 0.25
    by_player = defaultdict(list)
    by_series = defaultdict(list)
    players = {f["dltv"]["player_id"] for f in docs}
    for j, g in enumerate(maps):
        if j % 256 == 0 and time.monotonic() > limit:
            return {"partial": True}
        if not g.get("timing_verified"):
            continue
        if not trial.ts(g["started_at"]) < trial.ts(g["ended_at"]) <= trial.ts(g["observed_at"]) <= at:
            continue
        by_series[g["series_id"]].append(g)
        if players:
            for p in g["players"]:
                if p["player_id"] in players:
                    by_player[p["player_id"]].append((g, p))
    frozen, links, outcomes, checked = [], {}, [], []
    bad = 0
    for f in docs:
        if time.monotonic() > limit:
            break
        try:
            row = prediction(f, by_player, last_hits)
            if row is not None:
                frozen.append(row)
                links[row[1]] = (kind, json.dumps([f["id"], _opponent(f)]))
        except (ValueError, KeyError, OverflowError, TypeError):
            bad += 1
    for ref, locator in due:
        if time.monotonic() > limit:
            break
        try:
            rid, expected = json.loads(locator)
            if not expected or not rid:
                continue
        except (ValueError, TypeError):
            continue
        saved = con.execute("SELECT body FROM forecasts WHERE id=?", (rid,)).fetchone()
        checked.append(ref)
        if not saved:
            continue
        try:
            doc = json.loads(saved[0])
            if trial.key("dota", doc["id"]) != ref:
                continue
            doc["expected_opponent"] = str(expected)
            result = _result(doc, by_series[doc["dltv"]["series_id"]], last_hits)
            if result and result.get("result") in ("over", "under", "push", "void"):
                val = None if result["result"] == "void" else result["actual"]
                outcomes.append(
                    trial.resolved("dota", doc["id"], val, datetime.fromtimestamp(at, timezone.utc))
                )
        except (ValueError, KeyError, OverflowError, TypeError):
            bad += 1
    report = trial.write(folder, frozen, outcomes, links=links, checked=checked, clock=clock)
    if bad:
        report["skipped"] = bad
    report["examined"] = len(checked)
    return report
