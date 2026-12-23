"""CS2 BO3 Maps 1-2 opportunity challenger. Private board worker only.

The control already includes team Elo and historical round length. Replace only
the difference in implied duration between a timely market and that Elo prior.
A pick's own line is never an input. No changes to the published chance cap.
"""
import json
import math
import sqlite3
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path

import cs2_cm3

from . import opportunity as op
from . import tail_probability as tail

VERSION = op.version("cs2-mr12-veto-1", __file__, op.__file__, tail.__file__)


def _stage(p, n):
    """Win before deuce, deuce mass, expected rounds up to termination/deuce."""
    won = played = 0.
    for lost in range(n):
        coef = math.comb(n + lost, lost)
        w = coef * p**(n+1) * (1-p)**lost
        l = coef * (1-p)**(n+1) * p**lost
        won += w
        played += (w+l) * (n+1+lost)
    tie = math.comb(2*n, n) * (p*(1-p))**n
    return won, tie, played + 2*n*tie


def _map(p):
    # A tied MR12 goes to MR3. A tied overtime repeats the same block.
    w, ot, rounds = _stage(p, 12)
    ow, tie, extra = _stage(p, 3)
    return w + ot*ow/(1-tie), rounds + ot*extra/(1-tie), ot


def _invert(fn, target):
    lo, hi = 0., 1.
    for _ in range(25):
        mid = (lo+hi)/2
        if fn(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo+hi)/2


@lru_cache(maxsize=2048)
def round_expectation(map_win):
    if not 0 < map_win < 1:
        raise ValueError("map probability")
    return _map(_invert(lambda p: _map(p)[0], map_win))[1:]


def _fresh(pv, made):
    if pv.get("selected") not in ("polymarket", "thunderpick", "oddspapi"):
        return False
    try:
        fetched = op.ts(pv.get("retrieved_at") or pv.get("event_last_observed"))
        if not 0 <= made - fetched <= (300 if pv["selected"] == "polymarket" else 1800):
            return False
        if pv.get("quote_age_s") is not None:
            age = pv["quote_age_s"]
            if not op.number(age) or not 0 <= age + made - fetched <= 1800:
                return False
        return True
    except (ValueError, TypeError):
        return False


def _prob(p):
    return op.number(p) and 0 < p < 1


def _key(k):
    return str(k).strip().lower().removeprefix("de_")


def _maps(gi):
    seen = gi.get("per_map") or []
    if len(seen) >= 2 and all(r.get("map") for r in seen[:2]):
        return [(r, .5) for r in seen[:2]], "named"
    chances = gi.get("map_probs") or []
    table = {_key(k): v for k, v in (gi.get("map_stats") or {}).items()}
    if len(chances) != 2 or not table:
        return [], "unavailable"
    rows = []
    for position in chances:
        if not isinstance(position, dict) or not all(op.number(p) and 0 <= p <= 1 for p in position.values()):
            return [], "unavailable"
        mass = sum(position.values())
        if not .90 <= mass <= 1.05:
            return [], "unavailable"
        for m, p in position.items():
            # Missing maps retain neutral contribution. Never inflate well-logged maps.
            rows.append((table.get(_key(m)) or {}, .5*p/mass))
    return rows, "predicted"


def _map_effect(gi, stat, baseline, prior_maps=18):
    maps, basis = _maps(gi)
    shift, coverage = 0., 0.
    if op.number(baseline) and baseline > 0:
        for g, weight in maps:
            n, rate = g.get("maps_played"), g.get(stat)
            if not op.number(n) or n <= 0 or not op.number(rate) or rate < 0:
                continue
            delta = (rate-baseline) / baseline
            shift += weight * n / (n+prior_maps) * delta
            coverage += weight
    return shift, round(coverage, 4), basis


def candidate(gi, pv, made, baseline):
    pf = gi.get("perf") or {}
    cm = pf.get("cm2_live") or {}
    s = cm.get("inputs") or {}
    if pf.get("version") not in cs2_cm3.VERSIONS or not cm.get("artifact_sha") or not cm.get("tables_sha"):
        return op.skip("missing_cm2")
    if not all(op.number(s.get(k)) for k in ("elo_own", "elo_opp")):
        return op.skip("missing_elo")
    gap = (s["elo_own"]-s["elo_opp"])/400
    elo = 1/(1+10**(-gap))
    er, eot = round_expectation(elo)
    series = gi.get("p_team_market")
    prices = gi.get("map_win_probs") or []
    live = _fresh(pv, made)
    q = _invert(lambda p: p*p*(3-2*p), series) if live and _prob(series) else None
    market = [prices[j] if live and j < len(prices) and _prob(prices[j]) else q for j in range(2)]
    maps = [round_expectation(p) if p is not None else (er, eot) for p in market]
    rounds = sum(r for r, _ in maps)
    kpr, support, basis = _map_effect(gi, "kpr", gi.get("kpr"))
    hs_shift = 0.
    info = dict(elo_map=round(elo, 5), reference_rounds=round(2*er, 3),
                expected_rounds=round(rounds, 3), ot_per_map=[round(t, 5) for _, t in maps],
                market=pv["selected"] if any(market) else None, map_prices=market,
                map_basis=basis, map_support=support, kpr_effect=round(kpr, 5),
                inputs=op.digest([s, gi.get("per_map"), gi.get("map_probs"), gi.get("map_stats"),
                                  gi.get("sniping"), pv.get("sig")]))
    if gi["prop"] == "hs":
        hsr = pf.get("hs_per_kill")
        if not _prob(hsr):
            return op.skip("missing_headshot_rate", **info)
        # Preserve the control's own long-window player estimate. Re-estimate
        # headshots with a map-specific sample-size prior by observed role.
        # Explicit AWP role gets more shrinkage due to lower HS counts.
        role = "awp" if gi.get("sniping") == 100 else "rifle" if gi.get("sniping") == 0 else "unknown"
        hs_shift, hsup, _ = _map_effect(gi, "hs_pct", gi.get("hs_pct"),
                                       {"awp": 36, "rifle": 18, "unknown": 27}[role])
        hs_shift = min(hs_shift, 1 / hsr - 1)
        info.update(hs_role=role, hs_effect=round(hs_shift, 5), hs_support=hsup)
    if not (any(market) or support or info.get("hs_support")):
        return op.skip("no_matchup_inputs", **info)
    # Market effect is relative to reference duration because cm-2 already
    # includes both ratings and each team's past rounds per map.
    return op.estimate(baseline * (rounds/(2*er)) * (1+kpr) * (1+hs_shift), **info)


def _chance(g, row):
    dist, target = g["dist"], row["candidate"]
    if g["prop"] == "kills" and dist.get("kind") == "normal":
        scale = dist["sd"] * math.sqrt(max(1, target) / max(1, row["baseline"]))
        return tail.normal(target, scale, row["line"])
    if g["prop"] == "hs" and dist.get("kind") == "hs_bb" and str(dist["scope"]) == "12":
        import perf
        evidence = row["evidence"]
        kills = (dist["lam_kills"] * evidence["expected_rounds"] / evidence["reference_rounds"]
                 * (1 + evidence["kpr_effect"]))
        if 0 <= target <= kills and kills > 0:
            return perf.hs_probs(kills, "12", target / kills, row["line"], c=dist["c"])
    raise tail.Missing("unsupported_control_distribution")


def prediction(res, verdict, model, at, event):
    if not op.on("cs2") or verdict.get("state") != "GRADE" or not str(event).startswith("hltv:"):
        return None
    gi, g = res.get("grader_inputs") or {}, res.get("grade") or {}
    b, nm = res["book"], res["next_match"]
    q = b["quote"]
    if (str(nm.get("bo")).lower() not in ("3", "bo3") or g.get("prop") not in ("kills", "hs")
            or (g.get("scope") or "12") != "12" or gi.get("prop") != g["prop"]
            or (gi.get("scope") or "12") != "12" or gi.get("line") != g.get("line")
            or g.get("line_type") != "standard" or q.get("feed_odds_type") != "standard"
            or b["book"] not in ("prizepicks", "underdog") or not b.get("market_id")
            or q.get("over_available") is not True or q.get("under_available") is not True
            or not q.get("board_at") or not nm.get("start") or not b.get("start")):
        return None
    made, start, listed = map(op.ts, (at, nm["start"], b["start"]))
    if (abs(start-listed) > 1800 or not 0 <= made-op.ts(q["board_at"]) <= 1800
            or made + 2 >= min(start, listed)):
        return None
    pid = res["player_block"]["player"]["id"]
    slug = nm.get("slug") or "hltv-" + str(nm["hltv_match"])
    locator = [slug, b["book"], str(b["market_id"]), str(pid), g["prop"], g["line"], event, start]
    pv = (res.get("odds") or {}).get("provenance") or {}
    revision = op.digest([b["market_id"], g["line"], b["start"],
                          {k: v for k, v in q.items() if k != "anchors"}])
    row = op.prediction(sport="cs2", stat=g["prop"], platform=b["book"], event=event,
                         player=pid, period="maps12", line=g["line"], offer=b["market_id"],
                         revision=revision, base=g["lambda_final"], model=model, variant=VERSION,
                         start=op.iso(min(start, listed)), known=at, baseline_at=at,
                         ref=locator, locator=locator, result=candidate(gi, pv, made, g["lambda_final"]),
                         quote=(g["line_type"], ("over", "under"), q["board_at"]))
    method = "rounds_normal" if g["prop"] == "kills" else "role_beta_binomial"
    return tail.attach(row, tail.triple(g.get("probs_raw") or {}, ""), method, lambda: _chance(g, row))


def collect(queue, res, verdict, model):
    """Board worker only. Match lookup is in memory. Store no player blobs."""
    if not op.on("cs2") or len(queue) >= 2500:
        return
    import veto_serve
    event = veto_serve.match_id_of(res)
    if str((res.get("grade") or {}).get("scope")) == "1":
        from . import cs2_opening
        if len(queue) <= 2498:
            queue.extend(cs2_opening.predict(res, verdict, model, op.now(), event))
        return
    row = prediction(res, verdict, model, op.now(), event)
    if row:
        queue.append(row)


def _played_on_original_schedule(book, schedule, start, names):
    """Only for statistical errors in the private journal, never a payout decision.

    On a direct PrizePicks pick, picklog stores 'unchanged' because there is
    no verified rescheduling rule. An exact start with no later listing needs
    no reschedule inference to compare the played statistic. Missing timing,
    a changed start, an unresolved rule or placeholder maps stay out.
    """
    if (book != "prizepicks" or schedule.get("rule_verified") is not False
            or schedule.get("decision") != "unchanged"
            or schedule.get("original_from") != "prizepicks listing at the first forecast"
            or schedule.get("relisted") != [] or schedule.get("late_h") is not None
            or not schedule.get("original") or op.ts(schedule["original"]) != start):
        return False
    # Direct HLTV totals store the map codes, never map order placeholders.
    codes = [n.strip().casefold() for n in names]
    return len(set(codes)) == len(codes) and all(
        n.startswith("de_") and n[3:].isalnum()
        and n[3:] not in {"default", "tbd", "unknown", "forfeit"} for n in codes)


def _resolve(con, locator):
    if len(locator) == 8:
        scope, expected = "12", [1, 2]
    elif len(locator) == 9 and locator[-1] == "map1":
        scope, expected = "1", [1]
    else:
        return None
    slug, book, market, pid, stat, line, event, start = locator[:8]
    if stat not in ("kills", "hs"):
        return None
    matches = con.execute("""SELECT actual,result,status,settled_at,match_start,actual_maps
        FROM picks WHERE match_slug=? AND book=? AND market_id=? AND player_id=?
        AND prop=? AND line=? AND scope=? AND line_type='standard' AND test IN (0,2)
        AND status IN ('settled','push','void') LIMIT 2""", (slug, book, market, pid, stat, line, scope)).fetchall()
    if len(matches) != 1:
        return None
    actual, raw, status, available, match, map_names = matches[0]
    detail = json.loads(raw or "{}")
    if op.ts(match) != start or not isinstance(detail, dict) or detail.get("rule_pending"):
        return None
    if not detail.get("source"):
        # picklog._settle_hltv for an exact HLTV slug stores the verified
        # scheduled match plus actual_maps in a separate column. It does NOT
        # store the per-map split. Never infer this route from a name/date.
        mid = event.removeprefix("hltv:")
        schedule = detail.get("schedule") or {}
        names = json.loads(map_names or "[]")
        if (not mid.isdigit() or slug != "hltv-" + mid or status == "void"
                or set(detail) != {"schedule"} or not isinstance(schedule, dict)
                or op.ts(available) < start
                or schedule.get("source") != "HLTV schedule time of match " + mid
                or op.ts(schedule["start_lo"]) != start or op.ts(schedule["start_hi"]) != start
                or not isinstance(names, list) or len(names) != len(expected)
                or not all(isinstance(n, str) and n.strip() for n in names) or len(set(names)) != len(expected)
                or not op.number(actual) or actual < 0 or int(actual) != actual
                or (status == "push") != (actual == line)):
            return None
        verified = schedule.get("rule_verified") is True and schedule.get("decision") == "grade"
        if not verified and not _played_on_original_schedule(book, schedule, start, names):
            return None
        return op.resolution("cs2", locator, actual, available)
    if ("hltv:" + str(detail.get("hltv_match")) != event or detail["source"] != "hltv"
            or detail.get("identity") not in ("canonical match", "hltv id")):
        return None
    if status == "void":
        return op.resolution("cs2", locator, None, available, void=True)
    maps = detail.get("per_map") or []
    idx = 0 if stat == "kills" else 1
    count = len(expected)
    if (detail.get("maps_used") != expected or len(maps) < count
            or any(len(x) <= idx or type(x[idx]) is not int or x[idx] < 0 for x in maps[:count])
            or not op.number(actual) or sum(x[idx] for x in maps[:count]) != actual
            or (actual == line) != (status == "push")):
        return None
    return op.resolution("cs2", locator, actual, available)


def finish(queue, path):
    if not op.on("cs2"):
        return {}
    path = Path(path)
    root = path.parent
    checked, outcomes = [], []
    due = op.due(root, "cs2", limit=96)
    if due and path.is_file():
        end = time.monotonic() + .2
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.05)) as con:
            for ref, locator in due:
                if time.monotonic() >= end:
                    break
                try:
                    result = _resolve(con, locator)
                    if result and result[1] == ref:
                        outcomes.append(result)
                except (ValueError, TypeError, IndexError, KeyError, AttributeError):
                    pass
                checked.append(ref)
    return op.write(root, queue, outcomes, checked=checked, budget=.4)
