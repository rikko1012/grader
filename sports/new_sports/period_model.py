"""PG-09 paired estimates for period and distribution gaps. Analyst output only."""
import hashlib
import json
import math

import history_point
from . import research, splits
from .identity import instant

VERSION = "period-shadow-1"
PROTOCOL = "2b921d1ba68e9efcfa919de8ff16d9269fa003da8fe3de07f39db80881c9abf3"
SOURCES = {"cfb": "espn", "nhl": "nhl", "cod": "breakingpoint"}


def canonical(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(canonical(data).encode()).hexdigest()


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def supported(sport, stat, scope):
    if sport == "cod":
        return (stat, scope) in {("combo_kills", "maps1_2"), ("kd_ratio", "map3"), ("kd_ratio", "series")}
    return sport in SOURCES and (
        (scope, stat) in splits.KEYS.get(sport, ()) or
        (scope == "full_game" and (stat in research.MARKETS[sport] or stat in research.LOG_ONLY.get(sport, {}))))


def target(stat, x):
    if not number(x):
        return False
    if stat.endswith("_scorer"):
        return x in (0, 1)
    if stat in ("minutes", "kd_ratio", "sacks"):
        return x >= 0
    return int(x) == x and (x >= 0 or stat.endswith("_yds") or stat in ("plus_minus", "longest_reception",
                                                                          "longest_rush", "longest_completion"))


def distribution(values, line, half):
    """No interpolation across signed values, period boundaries or a mass at the line."""
    weights = [2 ** (-n / half) for n in range(len(values))]
    total = sum(weights)
    eff = total * total / sum(x*x for x in weights)
    plus = sum(w for v, w in zip(values, weights) if v > line)
    minus = sum(w for v, w in zip(values, weights) if v < line)
    tied = sum(w for v, w in zip(values, weights) if v == line)
    p = ((eff * plus / total + .5) / (eff * (plus + minus) / total + 1)
         if plus + minus else None)
    return {"mean": round(sum(v*w for v, w in zip(values, weights))/total, 2),
            "over_given_decision": p, "tie_rate": tied/total, "effective": eff}


class Skip(ValueError):
    """An explicit trial exclusion. No automatic fallback to the current game."""


def require(ok, reason):
    if not ok:
        raise Skip(reason)


def eligible(sport, row, start, now):
    from . import member

    o = row["offer"]
    require("forecast" not in row, "already_modelled")
    require(o.get("variant") == "standard", "variant")
    b, market, scope = o["platform"], o["stat"], o["scope"]
    require(b in ("underdog", "prizepicks") and o["sport"] == sport and
            row["row_id"] == member.row_id(sport, b, o["offer_id"]) and
            all(str(o[k]).startswith(f"{sport}:{b}:") for k in ("player_id", "event_id")),
            "offer_identity")
    reason = member.coverage(sport, market, scope)
    require(reason in ("stat_not_graded", "line_not_graded") and row.get("no_forecast") == reason,
            "outside_scope")
    require(supported(sport, market, scope), "unsupported")
    require(number(o["line"]) and abs(o["line"]) < 10000, "non_numeric")
    require(member._offer_ok(sport, b, o, now, {}) and
            all(isinstance(x, dict) for x in o["sides"].values()), "unavailable")
    require(instant(o["start"]) > now and (instant(o["start"])-now).total_seconds() <= 7*86400, "outside_window")
    quote = row["quote"]
    require(quote.get("missing_reason") in (None, "forecast_not_ok", "quote_differs") and quote.get("fresh") is True
            and instant(o["observed_at"]) == instant(quote["observed_at"]) <= instant(quote["evaluated_at"])
            == instant(start) <= now < instant(quote["expires_at"]), "invalid_time")
    log = row.get("research_log")
    require(log and log["stat"] == market and log["scope"] == scope, "no_period_log")
    require(not log.get("pregame_at") and not log.get("late_roster_at"), "series_underway")
    require(not log.get("schedule_difference") and not row.get("source_lock"), "schedule_change")
    require(3 <= len(log["games"]) <= 20 and log.get("point"), "short_history")
    return o


def measures(games, meetings, event_id, offer, at):
    """Require exact order and agreement with the displayed P1 first."""
    require(3 <= len(games) <= 20 and all(target(offer["stat"], g[3]) for g in games), "invalid_history")
    dates = [instant(g[1]) for g in games]
    require(dates == sorted(dates,reverse=True) and len(set(dates)) == len(dates), "overlapping_games")
    p1 = history_point.estimate(((g[0], g[1], g[3]) for g in games), event_id, before=at)
    require(p1 and p1["model"] == "history-p1", "invalid_period")
    xs = [g[3] for g in games]
    base = distribution(xs, offer["line"], 8)
    require(p1["projection"] == base["mean"], "baseline")
    recent = distribution(xs, offer["line"], 4)
    require(len(meetings) <= 10 and len({g[0] for g in meetings}) == len(meetings)
            and all(g in games for g in meetings), "invalid_meetings")
    opponent = history_point.opponent_mean(history_point.weighted(xs), sum(g[3] for g in meetings), len(meetings))
    return {"p1": p1, "reference": base, "fast": recent, "h2h_n": len(meetings),
            "h2h_mean": round(opponent,2) if opponent is not None else None}


def same_game_result(row, person, sport, source, cutoff):
    return (row["sport"] == sport and row["source"] == source and row["player_id"] == person
            and row["context"].get("completed") is True
            and not row["context"].get("did_not_play")
            and row.get("team") and row.get("opponent") and str(row["team"]) != str(row["opponent"])
            and str(row["event_id"]).startswith(f"{sport}:{source}:")
            and instant(row["start"]) < instant(row["observed_at"]) <= cutoff
            and instant(row["start"]) < instant(row["known_at"]) <= cutoff
            and (not row.get("imported_at") or instant(row["imported_at"]) <= cutoff)
            and row.get("_revision"))


def history_pair(directory, sport, doc, *, known=None):
    """Read only the same completed and available box scores that built this member snapshot."""
    from functools import lru_cache
    from . import store, member_research, cod_extra, cod_maps, discover, identity, settle

    at = doc["built_at"]
    cutoff = instant(at)
    events, people = known if known is not None else discover.load(directory, at)
    tags = member_research._history_tags(events)
    titles = {e["id"]: (e.get("context") or {}).get("title_id") for e in events}
    offers = [r["offer"] for r in doc["rows"]]
    scores = {}
    if sport == "cod":
        people = cod_maps.supplement(directory, events, people, offers, at)
        scores = cod_extra.read_scores(directory)
    resolver = {}

    @lru_cache(maxsize=10)
    def prior(pid, detail=False):
        path = directory / "splits" if detail else directory
        rows = store.history(path / "history.db", sport, pid, 120 if sport == "cod" else 40, as_of=at)
        return [r for r in rows if same_game_result(r, pid, sport, SOURCES[sport], cutoff)]

    def who(o):
        match = identity.resolve(o, events, people, now=at, memo=resolver)
        require(not settle.identity_problem(o, match, at=at, max_age_s=21600), "identity")
        require(match["source"] == SOURCES[sport] and instant(match["source_start"]) == instant(o["start"])
                and match.get("team_id") is not None and match.get("opponent_id") is not None
                and str(match["team_id"]) != str(match["opponent_id"]), "fixture")
        return match

    def verify(row):
        o, log = row["offer"], row["research_log"]
        combo = o["stat"] == "combo_kills"
        if combo:
            group = cod_extra.partners(o, offers, {}, events, people, at, resolver)
            require(group and log.get("participants") == [group["player_id"], group["partner"]]
                    and log["player_id"] == o["player_id"], "combo")
            named = {identity.key(v) for v in o["player"].split(" + ")}
            require(len(named) == 2 and "" not in named, "combo")
            siblings = [a for a in offers if a["stat"] == "kills" and a["variant"] == "standard"
                        and identity.key(a["player"]) in named
                        and all(a[k] == o[k] for k in ("start","team","platform","event_id","scope","opponent"))]
            require(len(siblings)==2, "combo")
            proofs = [who(a) for a in siblings]
            require({p["player_id"] for p in proofs} == set(log["participants"])
                    and all(p["event_id"] == log["event_id"] for p in proofs), "combo")
            proof = group
        else:
            proof = who(o)
            require(proof["player_id"] == log["player_id"], "player")
            proofs = [proof]
        eid, pid = proof["event_id"], proof["player_id"]
        require(eid == log["event_id"] and all(proof.get(k) == v for k, v in (row.get("link") or {}).items()),
                "event")
        detail = splits.supported(sport, o)
        title = None
        if sport == "cod":
            title = titles[eid]
            require(title, "game_version")
            raw = cod_extra.card(o, proof, prior, title, at, scores)
        elif detail:
            require(log.get("verified_splits") is True, "split")
            raw = splits.games(sport, o, proof, prior(pid), prior(pid,True), at)
        else:
            raw = research.card(prior(pid), sport, pid, o["stat"], o["line"], o["scope"],
                                before=o["start"], known_by=at, game_limit=40)["games"]

        raw = raw[:20]
        series = [[v["event_id"], v["start"], v["opponent"], v["value"]] for v in raw]
        require(series == log["games"] and eid not in {g[0] for g in series}, "log_revision")
        against = [g for g, v in zip(series, raw) if member_research._against(v, proof, tags)][:10]
        require([g for g in row.get("meetings", []) if g in series] == against, "h2h_mismatch")
        metrics = measures(series, against, eid, o, at)
        require(metrics["p1"] == log["point"], "p1_revision")
        ids = sorted(p["player_id"] for p in proofs)
        # Persist the revision set digest as well as final-game input and identity fingerprints.
        selected = {g[0] for g in series}
        revisions = [(r["player_id"], r["event_id"], r["scope"], r["_revision"], r["known_at"])
                     for player in ids for split in ([False,True] if detail else [False])
                     for r in prior(player,split) if r["event_id"] in selected]
        tag = (sport, eid, ids, o["stat"], o["scope"], o["platform"])
        key = digest([VERSION, tag, float(o["line"]) or 0., sorted(o["sides"])])
        return {"key": key, "group": digest(tag), "event": eid, "players": ids, "title": title,
                "team": str(proof["team_id"]), "opponent": str(proof["opponent_id"]),
                "team_tag": tags.get((eid,str(proof["team_id"]))),
                "opponent_tag": tags.get((eid,str(proof["opponent_id"]))),
                "identity_digest": digest(proofs), "revisions_digest": digest(sorted(revisions)),
                "input_digest": digest([series, against]), "predictions": metrics, "as_of": at,
                "line": o["line"], "stat": o["stat"], "scope": o["scope"], "sport": sport,
                "platform": o["platform"], "start": instant(o["start"]).isoformat(),
                "observed_at": o["observed_at"], "offer": o["offer_id"], "revision": o["revision"],
                "provider_event": o["event_id"], "provider_player": o["player_id"],
                "sides": o["sides"], "protocol": PROTOCOL, "version": VERSION}
    return verify
