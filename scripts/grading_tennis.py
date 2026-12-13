"""PG-05C offline join, training adapter and shadow prediction. No publication path.

Only use a stopped, fully verified artifact. A court obtained now may describe a
training match but must never travel back to a forecast before collection.
"""

from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import math
import re
import numpy as np
import unicodedata

from sports.projection_candidates import tennis as game, tennis_fit as model
from sports.projection_candidates.soccer import time

TOURS = {"atp_challenger": "atp", "wta125": "wta"}
SOURCE = "365scores"
FIELDS = "service_points service_points_won return_points return_points_won points_won aces double_faults sets_won sets_played games_played games_won".split()
MARKETS = {
    "aces": "aces",
    "double_faults": "double_faults",
    "games_won": "games_won",
    "games_played": "games_played",
    "sets_played": "sets_played",
    "sets_won": "sets_won",
    "tie_breakers_played": "tiebreaks_played",
    "breakpoints_won": "breakpoints_won",
}
RULES = "tennis-singles-three-2026-1"
PREDICTOR = "pg05c-tn-points-v1"


def city(value):
    if not isinstance(value, str):
        raise ValueError("venue missing")
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower()
    return re.sub("[^a-z0-9]", "", text.removesuffix(" challenger"))


def identity(match):
    tour = TOURS.get(match["competition"])
    fields = match["event_id"].split(":")
    if (
        not tour
        or len(fields) != 5
        or fields[:3] != [tour, SOURCE, match["competition"]]
        or not fields[3].isdigit()
        or not fields[4].isdigit()
        or str(match["source_event_id"]) != fields[4]
    ):
        raise ValueError("event identity")
    ids = tuple(sorted(p["id"] for p in match["participants"]))
    if (
        len(set(ids)) != 2
        or len(ids) != 2
        or any(not re.fullmatch(rf"{tour}:player:365scores:[0-9]+", p) for p in ids)
    ):
        raise ValueError("player identity")
    return ids


def court(match, calendar, *, as_of):
    # Exact venue and week only. Include qualifying Sunday when unique.
    at = time(as_of)
    name = city(match["name"])
    day = time(match["start"]).date()
    possible = []
    if not name or not TOURS.get(match["competition"]):
        raise ValueError("competition")
    for e in calendar:
        if e["competition"] != match["competition"] or city(e["venue"]) != name:
            continue
        if e.get("source_competition_id") and e["source_competition_id"] != match["event_id"].split(":")[3]:
            continue
        a, b = date.fromisoformat(e["start"]), date.fromisoformat(e["end"])
        if (day - a).days < -1 or day > b or time(e["surface_known_at"]) > at:
            continue
        if not 0 <= (b - a).days <= 8 or e.get("surface") not in ("Hard", "Clay", "Grass", "Carpet"):
            raise ValueError("court metadata")
        if not str(e.get("url") or "").startswith("https://") or not re.fullmatch(
            "[a-f0-9]{64}", e.get("sha256") or ""
        ):
            raise ValueError("surface provenance")
        possible.append(e)
    if len(possible) != 1:
        raise ValueError("unknown or ambiguous court")
    return possible[0]


def complete(match):
    a, b = identity(match)
    scores = match.get("set_scores") or {}
    if (
        match.get("status") != "final"
        or set(scores) != {a, b}
        or len(scores[a]) != len(scores[b])
        or len(scores[a]) not in (2, 3)
    ):
        raise ValueError("absent or incomplete sets")
    wins = Counter()
    for va, vb in zip(scores[a], scores[b]):
        if any(type(v) not in (float, int) or not 0 <= v <= 7 or int(v) != v for v in (va, vb)):
            raise ValueError("nonstandard sets")
        x, y = sorted((va, vb))
        if max(wins.values(), default=0) >= 2 or not ((y == 6 and x <= 4) or (y == 7 and x in (5, 6))):
            raise ValueError("nonstandard sets")
        wins[a if va > vb else b] += 1
    if max(wins.values()) != 2:
        raise ValueError("no match winner")
    return {
        p: dict(
            games_played=sum(scores[a]) + sum(scores[b]),
            games_won=sum(scores[p]),
            sets_played=len(scores[p]),
            sets_won=wins[p],
        )
        for p in (a, b)
    }


def _pair(match, facts, metadata, *, manifest_at):
    eid = match["event_id"]
    score = complete(match)
    if set(facts) != set(score):
        raise ValueError("player coverage")
    known = max(time(manifest_at), time(metadata["surface_known_at"]))
    stats = {}
    for p, rows in facts.items():
        rec = {}
        for stat in FIELDS:
            if stat not in rows:
                raise ValueError("missing " + stat)
            _, _, d = rows[stat]
            v = d["value"]
            if (
                d.get("participation") != "played"
                or d.get("final") is not True
                or d.get("includes_overtime") != "no"
                or d.get("unit") != "count"
                or d.get("participant_type") != "player"
                or time(d["known_at"]) <= time(match["start"])
                or type(v) not in (int, float)
                or not math.isfinite(v)
                or not 0 <= v <= 4000
                or int(v) != v
            ):
                raise ValueError("unusable count")
            rec[stat] = int(v)
            known = max(known, time(d["known_at"]), time(d["observed_at"]))
        if any(rec[k] != v for k, v in score[p].items()):
            raise ValueError("set mismatch")
        stats[p] = rec
    pair = []
    for p, q in (tuple(score), tuple(reversed(score))):
        s, t = stats[p], stats[q]
        if not (
            0 < s["service_points"]
            and s["aces"] <= s["service_points_won"] <= s["service_points"] - s["double_faults"]
            and s["return_points"] == t["service_points"]
            and s["return_points_won"] == t["service_points"] - t["service_points_won"]
            and s["points_won"] == s["service_points_won"] + s["return_points_won"]
        ):
            raise ValueError("inconsistent serve/return")
        pair.append(
            dict(
                s,
                competition=match["competition"],
                surface=metadata["surface"],
                surface_sha256=metadata["sha256"],
                surface_known_at=metadata["surface_known_at"],
                start_at=match["start"],
                known_at=known.isoformat(),
                event_id=eid,
                player_id=p,
                opponent_id=q,
            )
        )
    return pair


def training(data, matches, calendar, *, manifest_at, fitted_at):
    """Latest version before day start. Match roster and surface are timed too."""
    at = time(fitted_at)
    if not time(manifest_at) < at or at != at.replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError("fit clock or manifest availability")
    slate = {}
    latest = defaultdict(lambda: defaultdict(dict))
    event = {}
    for m in matches:
        if m.get("competition") not in TOURS:
            continue
        if m["event_id"] in slate:
            raise ValueError("duplicate schedule")
        slate[m["event_id"]] = m
    for comp, rev, rid, d in data:
        eid = d["event_id"]
        known = time(d["known_at"])
        if eid not in slate or known >= at or time(d["observed_at"]) >= at:
            continue
        if comp != slate[eid]["competition"] or d["league"] != TOURS[comp]:
            raise ValueError("inconsistent origin")
        if d["kind"] == "event" and d.get("start_source") == SOURCE:
            prior = event.get(eid)
            if not prior or (known, rev) > prior[:2]:
                event[eid] = known, rev, d
            elif (known, rev) == prior[:2] and prior[2] != d:
                raise ValueError("ambiguous event")
        if (
            d["kind"] != "stat"
            or d.get("scope") != "full_game"
            or d.get("source") != SOURCE
            or d["stat"] not in FIELDS
        ):
            continue
        dst = latest[eid][d["participant_id"]]
        k = d["stat"]
        if k not in dst or (known, rev) > dst[k][:2]:
            dst[k] = known, rev, d
        elif dst[k][:2] == (known, rev) and dst[k][2] != d:
            raise ValueError("ambiguous point fact")
    by = defaultdict(list)
    coverage = Counter()
    for eid, m in sorted(slate.items()):
        comp = m["competition"]
        if not at - timedelta(days=180) <= time(m["start"]) < at or m["status"] != "final":
            coverage[comp, "not completed in window"] += 1
            continue
        try:
            if (
                eid not in event
                or event[eid][2].get("status") != "final"
                or time(event[eid][2]["start_utc"]) != time(m["start"])
            ):
                raise ValueError("missing final event or mismatched time")
            meta = court(m, calendar, as_of=(at - timedelta(microseconds=1)).isoformat())
            pair = _pair(m, latest[eid], meta, manifest_at=max(time(manifest_at), event[eid][0]).isoformat())
        except ValueError as err:
            coverage[comp, str(err)] += 1
            continue
        by[comp, meta["surface"]].extend(pair)
        coverage[comp, "paired " + meta["surface"]] += 1
    return by, coverage


def fit(by, *, fitted_at):
    artifacts = {}
    ids = set()
    day = time(fitted_at)
    if day != day.replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError("prior day only")
    for (comp, surface), data in by.items():
        group_ids = {r["event_id"] for r in data}
        if ids & group_ids or any(
            not day - timedelta(days=180) <= time(r["start_at"]) < day
            or max(time(r["known_at"]), time(r["surface_known_at"])) >= day
            for r in data
        ):
            raise ValueError("overlap or late cohort")
        ids.update(group_ids)
        train = model.fit if len(set(d["player_id"] for d in data)) <= 128 else model.fit_large
        artifacts[comp, surface] = train(
            sorted(data, key=lambda r: (r["event_id"], r["player_id"])),
            competition=comp,
            surface=surface,
            fitted_at=fitted_at,
        )
    artifacts["training_ids"] = frozenset(ids)
    return artifacts


def paths(match, model_by, calendar, *, scheduled_at, forecast_at, rules_known_at, rule_version):
    """Only a future scheduled event. Never pass realized players from a final."""
    if (
        match["event_id"] in model_by["training_ids"]
        or rule_version != RULES
        or match.get("status") != "scheduled"
        or match.get("set_scores")
        or not max(time(rules_known_at), time(scheduled_at)) <= time(forecast_at) < time(match["start"])
        or time(match["start"]).year != 2026
    ):
        raise ValueError("missing rules or schedule or already started")
    players = identity(match)
    meta = court(match, calendar, as_of=forecast_at)
    art = model_by.get((match["competition"], meta["surface"]))
    if (
        not art
        or art["version"] not in {"tennis-point-matchup-1", "tennis-point-matchup-1-cg1"}
        or art["ridge"] != 10
        or art.get("release_allowed") is not False
    ):
        raise ValueError("no dated fit")
    t = time(art["fitted_at"])
    if t != time(forecast_at).replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError("wrong forecast day")
    rates = [
        model.matchup(
            art,
            p,
            players[1 - i],
            competition=match["competition"],
            surface=meta["surface"],
            context_known_at=meta["surface_known_at"],
            forecast_at=forecast_at,
            start_at=match["start"],
        )
        for i, p in enumerate(players)
    ]
    seed = int(hashlib.sha256(match["event_id"].encode()).hexdigest()[:8], 16)
    samples = game.simulate(*rates, game.Rules(3, 6, 7, 6, 7), draws=4096, seed=seed, capture_sets=True)
    return dict(
        sample_sha256=_sample_digest(samples),
        version=PREDICTOR,
        model_sha256=art["sha256"],
        court_sha256=meta["sha256"],
        surface=meta["surface"],
        rules=RULES,
        event_id=match["event_id"],
        players=players,
        forecast_at=forecast_at,
        start=match["start"],
        seed=seed,
        rules_known_at=rules_known_at,
        scheduled_at=scheduled_at,
        surface_known_at=meta["surface_known_at"],
    ), samples


def _sample_digest(samples):
    raw_hash = hashlib.sha256()
    for key in sorted(samples):
        raw_hash.update(key.encode())
        raw_hash.update(np.asarray(samples[key], dtype="<i8").tobytes())
    return raw_hash.hexdigest()


def forecast(meta, samples, offer):
    if (
        offer["event_id"] != meta["event_id"]
        or time(offer["start"]) != time(meta["start"])
        or offer["player_id"] not in meta["players"]
        or not time(offer["made_at"]) <= time(meta["forecast_at"]) < time(meta["start"])
        or not offer.get("offer_key")
        or offer["sport"] != "tennis"
        or offer.get("identity_ok") is not True
    ):
        raise ValueError("offer mismatch")
    scope, stat = offer["scope"], offer["stat"]
    if scope == "full_game" and stat in MARKETS:
        k = MARKETS[stat]
    elif scope in ("set1", "set2") and stat in ("games_played", "games_won"):
        k = scope + ":" + stat
    else:
        raise ValueError("unsupported scope or market")
    if (
        type(offer["line"]) not in (int, float)
        or not 0 <= offer["line"] <= 4000
        or offer.get("platform") not in ("prizepicks", "underdog")
        or not offer.get("offer_revision")
    ):
        raise ValueError("invalid count or provider")
    if time(meta["forecast_at"]) > time(meta["start"]) - timedelta(minutes=30):
        raise ValueError("late forecast")
    if meta["sample_sha256"] != _sample_digest(samples):
        raise ValueError("mixed sample paths")
    ix = meta["players"].index(offer["player_id"])
    values = game.summarize(samples, k, offer["line"], player=ix)
    # Joint completion-conditional outcomes. Push probability is retained.
    active = 1 - values["p_push"]
    return dict(
        meta,
        **values,
        offer_key=offer["offer_key"],
        scope=scope,
        stat=stat,
        player_id=offer["player_id"],
        line=offer["line"],
        platform=offer["platform"],
        offer_revision=offer["offer_revision"],
        source_at=offer["made_at"],
        p_over_if_decided=values["p_over"] / active if active else None,
    )
