"""Flag-gated private player projection and exact-line diagnostics.

Use native snapshots or dated, verified full-game player results. Never
substitute an offer line for player evidence or change a native decision.
"""
from __future__ import annotations

from datetime import datetime, timezone
import os

import history_point
from gradecore import book_rules
from . import correlation, dispersion, edge_signals as edge, prop_unlock

PROJECTOR_VERSION = "uproj-3"
_ON = ("1", "true", "yes", "on")
_BAD = (TypeError, KeyError, ValueError, ArithmeticError, OSError, AttributeError, IndexError)


def enabled():
    return os.getenv("SPORTS_UNIVERSAL_PROJECTOR", "").strip().lower() in _ON


def _result(sport, stat, line, reason, **kwargs):
    cap = prop_unlock.classify_prop(sport, stat)
    out = dict(edge._empty(reason), sport=cap["league"], stat=cap["stat"],
               line=line if edge._number(line) else None, capability_status=cap["status"],
               projector_version=PROJECTOR_VERSION, projected=False, point=None, projection_mean=None,
               distribution=None, calibration_version=None, p_over=None, p_under=None, p_push=None,
               best_side=None, best_chance=None)
    out.update(kwargs)
    return out


def _instant(v):
    return v.isoformat() if isinstance(v, datetime) else v


def _snapshot_target(league, row, q, now, start, status):
    at = edge._clock(now)
    edge._require(status == "scheduled" and edge._clock(start) > at and league in ("nba","nfl")
                  and row["scope"] == q["scope"] == "full_game"
                  and prop_unlock.classify_prop(league, row["stat"])["status"] != "unsupported"
                  and all(edge._id(row[k]) for k in ("event_id","player_id"))
                  and any(v is q for v in row["quotes"]), "invalid_snapshot_target")
    edge._require(q["availability"] == "open" and q["promotional"] is False
                  and (q["platform"],q["variant"]) in (("prizepicks","standard"),("underdog","balanced"))
                  and edge._id(q["record_id"]) and edge._id(q["offer_id"]) and edge._number(q["line"])
                  and all(q[k] == row[k] for k in ("event_id","player_id","stat") if k in q)
                  and len(q["sides"]) == 2 and {s["side"] for s in q["sides"] if s["offered"] is True}
                  == {"over","under"}, "ineligible_offer")
    x = q.get("x") or {}
    edge._require(not (x.get("wh") or x.get("b") or q.get("hold") or row.get("hold")), "held_offer")
    live = edge._clock(q["last_seen_at"])
    edge._require(edge._clock(q["observed_at"]) <= live <= at
                  and at-live < edge.DEFAULT_FRESHNESS_SLO_SEC[q["platform"]], "stale_offer")
    for name in ("lock_utc","expires_at","listed_start_utc"):
        if q.get(name) is not None:
            edge._require(at < edge._clock(q[name]), "closed_offer")
    return dict(sport=league, player_id=row["player_id"], event_id=row["event_id"], team_id=row.get("team_id"),
                stat=row["stat"], period="full_game", line=q["line"], start_utc=start)


def _book_pair(target, row, quote, now):
    """Use only current prices of this exact board market, with the native exclusions."""
    from .. import board_view
    at = edge._clock(now)
    candidates = []
    for r in row["quotes"]:
        try:
            platform = r["platform"]
            rule = book_rules.rule(platform, target["sport"]) or {}
            if (r["variant"] != "main" or r["scope"] != "full_game" or r["availability"] != "open"
                    or r["promotional"] is not False or r["line"] != target["line"]
                    or platform != book_rules.base_book(platform)
                    or book_rules.family_of(platform) == book_rules.UNLISTED
                    or rule.get("dnp") != "void" or rule.get("overtime") != "included"
                    or not edge._clock(r["observed_at"]) <= edge._clock(r["last_seen_at"]) <= at
                    or at - edge._clock(r["last_seen_at"]) >= 600
                    or any(r.get(k) is not None and edge._clock(r[k]) <= at
                           for k in ("lock_utc","expires_at","listed_start_utc"))):
                continue
            sides = r["sides"]
            if (len(sides) != 2 or {s["side"] for s in sides if s["offered"] is True} != {"over","under"}
                    or any(s["price_format"] != "decimal" or not edge._number(s["price"]) or s["price"] <= 1
                           for s in sides) or not 1-1e-12 <= sum(1/s["price"] for s in sides) <= 1.18):
                continue
            candidates.append(r)
        except _BAD:
            continue
    if len(candidates) < 2:
        return
    seen = [edge._clock(r["last_seen_at"]) for r in candidates]
    if max(seen) - min(seen) > 120:
        return
    pair = board_view.exact_line_books(quote, candidates, now, target["sport"])
    if pair.get("n",0) >= 2:
        return dict(target=target, record_id=quote["record_id"], as_of=now, first=min(seen),
                    last=max(seen), family_over=pair["families"])


def snapshot_signals(league, row, quote, as_of, *, start_utc, status="scheduled", context=None):
    """After guard_row only. No database reads, stored changes or eligibility decisions."""
    if not edge.enabled():
        return edge._empty("disabled")
    try:
        now = _instant(as_of)
        target = _snapshot_target(league,row,quote,now,_instant(start_utc),status)
        ctx = dict(context) if context is not None else {}
        edge._check_pregame(ctx)
        prior = ctx.pop("prior_pair", None)
        result = edge.contextual(target, now, ctx)
        pair = _book_pair(target,row,quote,now)
        if pair:
            why = [result["why"]] if result["available"] else []
            why.append(f"{len(pair['family_over'])} independent book families at this line.")
            result.update(available=True, reason="snapshot_context", current_pair=pair)
            if prior is not None:
                at = edge._clock(now)
                edge._require(prior["target"] == target and prior["record_id"] == quote["record_id"]
                              and edge._clock(quote["observed_at"]) <= prior["first"] <= prior["last"]
                              <= edge._clock(prior["as_of"]) < pair["first"]
                              and at-prior["first"] < 600 and prior["last"]-prior["first"] <= 120,
                              "unverified_pair_history")
                side, move = edge._movement(prior["family_over"], pair["family_over"], .04)
                result["steam"] = dict(side=side, min_change=round(move,6))
                if side:
                    why.append(f"Both prices moved toward {side.title()} by at least {move:.1%}.")
                    if result["coin_flip"] is False and ctx["p_"+side] > ctx["p_"+("under" if side=="over" else "over")]:
                        result["edge_tags"].append("stale_steam")
            result["why"] = " ".join(why)
        return result
    except _BAD as exc:
        return edge._empty(str(exc) if isinstance(exc,ValueError) else "invalid_snapshot")


def verified_point(league, row, quote, summary, as_of, start_utc, status):
    """Shared evidence guard for independent snapshot and compact-view switches."""
    now = _instant(as_of)
    _snapshot_target(league,row,quote,now,_instant(start_utc),status)
    edge._require(not any(quote.get(k) for k in ("forecast_id","line_read","x")), "incumbent_present")
    point = summary["point"]
    n = point["n"]
    edge._require(point["model"] == history_point.VERSION and type(n) is int and 3 <= n <= 20
                  and edge._number(point["projection"]) and n == min(summary["played"],20)
                  and edge._clock(summary["to10"]) < edge._clock(now)
                  and point["through"] == datetime.fromtimestamp(edge._clock(summary["to10"]),timezone.utc).date().isoformat(),
                  "invalid_player_history")
    return {k: point[k] for k in ("model", "projection", "n", "through")}


def for_snapshot(league, row, quote, summary, as_of, *, start_utc, status="scheduled", context=None):
    """Reuse only board_view.player_rows output for this precise row and snapshot."""
    stat = row.get("stat") if isinstance(row,dict) else None
    line = quote.get("line") if isinstance(quote,dict) else None
    if not enabled():
        return _result(league,stat,line,"projector_disabled")
    try:
        point = verified_point(league, row, quote, summary, as_of, start_utc, status)
        n = point["n"]
        result = _result(league,stat,line,"history_point", available=True, projected=True,
                         point=point,
                         projection_mean=point["projection"],
                         why=f"Weighted {stat} projection from {n} completed player games through {point['through']}.")
        if context is not None and edge.enabled():
            extra = snapshot_signals(league,row,quote,_instant(as_of),start_utc=start_utc,status=status,context=context)
            if extra["available"]:
                result.update(edge_tags=extra["edge_tags"], why=result["why"]+" "+extra["why"])
            elif extra["reason"] != "missing_context":
                return _result(league,stat,line,extra["reason"])
        return result
    except _BAD as exc:
        return _result(league,stat,line,str(exc) if isinstance(exc,ValueError) else "missing_player_history")


_FRACTIONAL = {"minutes", "sacks", "passer_rating", "completion_pct", "yards_per_carry"}
_SIGNED = {"plus_minus", "yards_per_carry", "longest_reception", "longest_rush",
           "first_5_rush", "longest_completion"}
# First N attempts, qualifying regulation quarters and qualifying halves are bounded.
_NFL_MAX = {"first_10_cmp": 10, "q25_pass": 4, "q5_rush": 4, "q1_reception": 4,
            "h25_rush": 2, "h25_rec": 2, "h100_pass": 2}


def _role(row):
    ctx = row.get("context", {})
    labels = [str(r).casefold() for r in (row.get("role"), row.get("position"), ctx.get("role"), ctx.get("position")) if r]
    if labels and all(r in ("g","goalie","goalkeeper","gk") for r in labels):
        return "goalie"
    if labels and all(r in ("skater","f","c","d","lw","rw","l","r") for r in labels):
        return "skater"


def _belongs(sp, key):
    """Opaque source IDs are allowed. An explicit foreign-sport prefix is not."""
    return edge._id(key) and correlation._belongs(sp, key)


def _whole(v):
    return edge._number(v) and abs(v) < 1000000 and v == int(v)


def _stat(sp, stat, values):
    """Validate native units before pooling. Never treat an omitted stat as zero."""
    v = values.get(stat)
    if sp == "soccer" and stat == "goals_assists" and "goals" in values and "assists" in values:
        total = sum(_stat(sp,k,values) for k in ("goals","assists"))
        edge._require(stat not in values or _whole(v) and v == total, "component_conflict")
        return total
    edge._require(edge._number(v) and abs(v) < 1000000, "missing_stat")
    if sp == "nfl" and stat in _NFL_MAX:
        edge._require(_whole(v) and 0 <= v <= _NFL_MAX[stat], "out_of_range_count")
    if sp == "nhl" and stat == "minutes":
        edge._require(v > 0, "no_ice_time")
    elif sp == "nfl" and stat == "sacks":
        edge._require(v >= 0 and _whole(2*v), "invalid_sack_count")
    elif sp == "nfl" and stat in ("completion_pct","yards_per_carry","passer_rating"):
        att = values.get("rush_att" if stat == "yards_per_carry" else "pass_att")
        edge._require(_whole(att) and att > 0, "missing_attempts")
        if stat == "passer_rating":
            edge._require(0 <= v <= 158.4, "invalid_rating")
        elif stat == "completion_pct":
            cmp = values.get("pass_cmp")
            edge._require(_whole(cmp) and 0 <= cmp <= att and v == round(100*cmp/att,2), "invalid_percentage")
        else:
            yards = values.get("rush_yds")
            edge._require(_whole(yards) and v == round(yards/att,2), "invalid_rate")
    else:
        edge._require(_whole(v) and (v >= 0 or stat in _SIGNED or stat.endswith("_yds")), "invalid_count")
        return int(v)
    return v


def _history_projection(sp, st, line, base_mean, component_means, context):
    """One complete row per finished game, with the same player and exact stat scope."""
    fields = {"target", "observations", "as_of"}
    if "pregame" in context:
        fields.add("pregame")
    edge._fields(context, fields, "missing_player_history")
    target, games, cutoff = (context[k] for k in ("target","observations","as_of"))
    at = edge._clock(cutoff)
    edge._require(type(target) is dict and target["sport"] == sp and target["stat"] == st
                  and target["period"] == "full_game" and edge._number(target["line"]) and target["line"] == line
                  and target.get("status","scheduled") == "scheduled" and at < edge._clock(target["start_utc"])
                  and all(_belongs(sp,target[k]) for k in ("event_id","player_id"))
                  and (sp == "tennis" or _belongs(sp,target["team_id"])), "invalid_history_target")
    goalie = sp == "nhl" and st in ("saves","goals_allowed")
    if goalie:
        edge._require(all(t.get(k) is None or t.get(k) is True for t in (target, target.get("context") or {})
                          for k in ("goalie_started","starter","is_starter")), "nonstarter")
    for k in ("lock_utc","expires_at","listed_start_utc"):
        if k in target:
            edge._require(at < edge._clock(target[k]), "closed_offer")
    if "known_at" in target or "observed_at" in target:
        seen = edge._clock(target["observed_at"])
        edge._require(seen <= edge._clock(target.get("known_at",target["observed_at"])) <= at,
                      "late_target_evidence")
    edge._require(target.get("availability","open") == "open" and target.get("promotional", False) is False
                  and not any(target.get(k) for k in ("hold","withheld","chance_withheld","started","closed"))
                  and not any((target.get("x") or {}).get(k) for k in ("b","wh"))
                  and target.get("scope","full_game") == target["period"], "ineligible_target")
    parts = correlation.COMBO_COMPONENTS.get((sp,st), (st,))
    edge._require(isinstance(games, (tuple,list)) and 3 <= len(games) <= 100, "invalid_history_size")
    ids, starts, ordered = {target["event_id"]}, set(), []
    for g in games:
        start = edge._clock(g["start_utc"])
        edge._require(g["sport"] == sp and g["period"] == target["period"] and g["status"] == "final"
                      and g.get("scope",g["period"]) == target["period"]
                      and _belongs(sp,g["event_id"]) and g["event_id"] not in ids and start not in starts
                      and edge._id(g["source"]) and start < edge._clock(g["final_at"]) <= edge._clock(g["observed_at"]) < at
                      and ("known_at" not in g or edge._clock(g["observed_at"]) <= edge._clock(g["known_at"]) < at)
                      and type(g["players"]) is list, "invalid_historical_event")
        ids.add(g["event_id"])
        starts.add(start)
        matches = [p for p in g["players"] if p["player_id"] == target["player_id"]]
        edge._require(len(matches) == 1 and matches[0]["played"] is True
                      and matches[0].get("sport", sp) == sp
                      and matches[0].get("event_id", g["event_id"]) == g["event_id"]
                      and matches[0].get("scope",g["period"]) == target["period"]
                      and matches[0].get("period",g["period"]) == target["period"]
                      and (sp == "tennis" or matches[0]["team_id"] == target["team_id"]), "player_mismatch")
        if sp == "nhl" or sp == "soccer" and st == "saves":
            role = _role(target)
            wanted = "goalie" if st in ("saves","goals_allowed") else "skater"
            edge._require(role and _role(matches[0]) == role and (st == "minutes" or role == wanted),
                          "missing_or_conflicting_role")
        raw = matches[0]["stats"]
        if goalie:
            proof = matches[0].get("context") or {}
            edge._require(proof.get("goalie_started") is True
                          and proof.get("goalie_started_source") in ("NHL boxscore.starter",
                              "NHL goalie/summary.gamesStarted") and all(t[k] is True for t in (matches[0], proof)
                              for k in ("goalie_started","starter","is_starter") if k in t),
                          "goalie_start_unconfirmed")
        if sp == "nhl" and ("minutes" in raw or goalie):
            _stat(sp,"minutes",raw)
        values = {k:_stat(sp,k,raw) for k in parts}
        if len(parts) > 1 and st in raw:
            edge._require(_whole(raw[st]) and raw[st] == sum(values.values()), "component_conflict")
        ordered.append((start,g,values))
    ordered.sort(key=lambda t:t[0],reverse=True)
    ordered = ordered[:20]
    rows = [(g["event_id"],g["start_utc"],sum(values[p] for p in parts)) for _,g,values in ordered]
    point = history_point.estimate(rows,target["event_id"],before=cutoff)
    edge._require(point and (base_mean is None or edge._number(base_mean) and base_mean == point["projection"]),
                  "unverified_base_mean")
    mu = point["projection"]
    result = _result(sp,st,line,"history_point",available=True,projected=True,point=point,projection_mean=mu,
                     why=f"Weighted {st} projection from {len(rows)} completed player games through {point['through']}.")
    if goalie:
        result.update(conditional_on_start=True)
        result["why"] += " Applies only if the goalie starts."
    if edge.enabled() and "pregame" in context:
        from . import situations
        situation = situations.compare(target, context["pregame"], cutoff,
            [(g, sum(v[p] for p in parts)) for _, g, v in ordered], mu)
        if situation:
            result["situation"] = situation
            result["why"] += " " + situation["why"]
    scenario = None
    if len(parts) > 1:
        means = {p:history_point.weighted([v[p] for _,_,v in ordered]) for p in parts}
        edge._require(component_means is None or type(component_means) is dict and component_means.keys() == means.keys()
                      and all(edge._number(component_means[k]) and abs(component_means[k]-means[k]) < 1e-6
                              for k in parts), "unverified_component_mean")
        if correlation.enabled():
            joint = correlation.combo_joint_projection(sp,st,means,line,target=target,
                          observations=[g for _,g,_ in ordered],as_of=cutoff)
            if joint.get("model_available") and joint["n_games"] == len(rows):
                scenario = joint
                result["distribution"] = "historical_covariance"
    elif component_means is not None:
        raise ValueError("unexpected_components")
    elif dispersion.enabled() and len(rows) >= 10 and mu > 0 and st not in _FRACTIONAL | _SIGNED:
        scenario = dispersion.prob_over_under(mu,line,sp,st)
        result["distribution"] = scenario["distribution"]
    if scenario:
        # These are explicitly uncalibrated research hypotheses. Keep them
        # separate from the member point and from native probability fields.
        result["scenario"] = {k:scenario[k] for k in ("p_over","p_under","p_push")}
        result["why"] += " Distribution is experimental and uncalibrated."
    return result


def project_prop(sport, stat, line, base_mean=None, component_means=None, context=None, validated_keys=None):
    """Preserve the call signature. Inputs alone grant no grade or funding authority."""
    cap = prop_unlock.classify_prop(sport, stat)
    sp, st = cap["league"], cap["stat"]
    if not enabled():
        return _result(sp,st,line,"projector_disabled")
    try:
        edge._require(cap["status"] != "unsupported", cap["reason"])
        edge._require(st == cap.get("canonical_stat",st), "canonical_stat_required")
        edge._require(st not in ("double_double","triple_double") and "fantasy" not in st
                      and "scorer" not in st, "unsupported_market_type")
        edge._require(edge._number(line) and abs(line) <= 10000
                      and (line >= 0 or st in _SIGNED or st.endswith("_yds")),
                      "invalid_line")
        if isinstance(context,dict) and "observations" in context:
            edge._check_pregame(context)
            return _history_projection(sp,st,line,base_mean,component_means,context)
        edge._require(component_means is None, "unverified_component_mean")
        diagnostic = edge.evaluate_edge(sp,st,line,base_mean=base_mean,context=context)
        out = _result(sp,st,line,diagnostic["reason"])
        out.update(diagnostic)
        return out
    except _BAD as exc:
        return _result(sp,st,line,str(exc) if isinstance(exc,ValueError) else "invalid_player_history")
