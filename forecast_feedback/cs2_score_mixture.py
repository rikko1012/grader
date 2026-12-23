"""Private registered BO3 Maps 1–2 trial. No member, network, fit or live map reads."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path

import numpy as np

import cs2_cm3

from . import opportunity as op
from . import tail_probability as tail

REGISTERED = "2026-12-15T05:54:12Z"
PROTOCOL = "9c4e2f7c2d2e380a336c03d4d3f71aa84da1b83a6ac11e24cf6392a13b427482"


@lru_cache(maxsize=1)
def version():
    import cm1
    import cm2
    import perf
    import perf_market

    return op.version(
        "cs2-score-mixture-1",
        __file__,
        op.__file__,
        tail.__file__,
        cm1.__file__,
        cm2.__file__,
        cm2.ARTIFACT_PATH,
        perf.__file__,
        perf_market.__file__,
        Path(perf_market.__file__).with_name("perf_market_tables.json"),
    )


class Gap(ValueError):
    pass


def _require(value, reason):
    if not value:
        raise Gap(reason)


def _prob(p):
    return op.number(p) and 0 < p < 1


def _close(x, y, tolerance=1e-9):
    return op.number(x) and op.number(y) and abs(x - y) <= tolerance


def _weights():
    import perf_market

    return perf_market.TABLES["a_won_round"], perf_market.TABLES["b_lost_round"]


def _terminals(p, n):
    """First to n+1 before n-n, count all paths that end with the winning round."""
    for k in range(n):
        ways = math.comb(n + k, k)
        yield n + 1, k, ways * p ** (n + 1) * (1 - p) ** k
        yield k, n + 1, ways * (1 - p) ** (n + 1) * p**k


def _tie(p, n):
    return math.comb(2 * n, n) * (p * (1 - p)) ** n


def _map_win(p):
    wins = lambda n: math.fsum(v for a, b, v in _terminals(p, n) if a > b)
    return wins(12) + _tie(p, 12) * wins(3) / (1 - _tie(p, 3))


def _inverse(function, target):
    _require(_prob(target), "invalid_probability")
    lo, hi = 0.0, 1.0
    for _ in range(54):
        mid = (lo + hi) / 2
        if function(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


@lru_cache(maxsize=192)
def _race(q):
    """One exact regulation and repeating-OT distribution for this team's map chance."""
    p = _inverse(_map_win, q)
    outcomes = list(_terminals(p, 12))
    ot = remaining = _tie(p, 12)
    extra = _tie(p, 3)
    tied = 12
    while remaining >= 1e-12:
        outcomes.extend((a + tied, b + tied, remaining * v) for a, b, v in _terminals(p, 3))
        remaining *= extra
        tied += 3
    mass = math.fsum(v for _, _, v in outcomes)
    _require(abs(1 - mass) <= 1.1e-12, "map_mass")
    outcomes = tuple((a, b, v / mass) for a, b, v in outcomes)
    win, loss = _weights()
    mean = math.fsum(v * (a * win + b * loss) for a, b, v in outcomes)
    var = math.fsum(v * (a * win + b * loss - mean) ** 2 for a, b, v in outcomes)
    rounds = math.fsum(v * (a + b) for a, b, v in outcomes)
    return outcomes, mean, var, rounds, ot, p


@lru_cache(maxsize=32)
def _two_maps(q):
    """Both opening maps are played in a standard BO3, independent under this arm."""
    outcomes = _race(q)[0]
    scores = defaultdict(float)
    for i, (w, l, p) in enumerate(outcomes):
        scores[2 * w, 2 * l] += p * p
        for a, b, v in outcomes[:i]:
            scores[a + w, b + l] += 2 * p * v
    _require(abs(math.fsum(scores.values()) - 1) < 1e-10, "series_mass")
    win, loss = _weights()
    ordered = sorted(scores, key=lambda pair: win * pair[0] + loss * pair[1])
    return tuple((w, l, scores[w, l]) for w, l in ordered)


def _checked_pmf(pmf):
    mass = math.fsum(pmf)
    _require(0.99999999 <= mass <= 1.00000001 and min(pmf) >= 0, "invalid_mass")
    while len(pmf) > 1 and pmf[-1] == 0:
        pmf.pop()
    return tuple(v / mass for v in pmf)


_GRID = 4096


@lru_cache(maxsize=1)
def _table():
    x = np.arange(-9 * _GRID, 9 * _GRID + 1, dtype=np.float64) / _GRID
    cdf = np.asarray([0.5 + 0.5 * math.erf(z / math.sqrt(2)) for z in x])
    density = np.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)
    return x, cdf, density


def _normal(z):
    """Quadratic expansion at the nearest CDF grid point, max remainder 1.3e-13.

    The absolute third derivative of Phi is bounded by 1/sqrt(2 pi).
    With |delta| <= 1/8192 the error is below the trial's OT residual.
    Beyond nine standard deviations double-precision erf is already saturated.
    """
    x, cdf, density = _table()
    np.clip(z, -9, 9, out=z)
    idx = np.rint(z * _GRID).astype(int) + 9 * _GRID
    center = x[idx]
    delta = z - center
    value = cdf[idx] + density[idx] * delta * (1 - 0.5 * center * delta)
    return np.clip(value, 0, 1)


@lru_cache(maxsize=256)
def _kills(k, variance, ref, q):
    """Return integer kills, with the CM-2 reference exposure variance removed once."""
    _, mean, var, _, _, _ = _race(ref)
    rate = k / (2 * mean)
    residual = variance - rate * rate * 2 * var
    _require(0 < residual <= variance and 0 < rate <= 5, "unavailable_residual_variance")
    win, loss = _weights()
    scores = _two_maps(q)
    w, l, weight = np.asarray(scores, dtype=np.float64).T
    cap = (5 * (w + l)).astype(int)
    mu = (win * w + loss * l) * rate
    sd = np.sqrt(mu * residual / k)
    pmf = np.zeros(int(max(cap)) + 1)
    # Score-ordered blocks keep the CDF grids local. All terminal states participate.
    for lo in range(0, len(scores), 96):
        sl = slice(lo, lo + 96)
        lower = max(0, min(int(np.min(mu[sl] - 9 * sd[sl])) - 1, int(min(cap[sl]))))
        upper = min(int(max(cap[sl])), math.ceil(float(np.max(mu[sl] + 9 * sd[sl]))))
        values = np.arange(lower, upper + 1)
        cdf = _normal((values[None, :] + 0.5 - mu[sl, None]) / sd[sl, None])
        cdf[values[None, :] >= cap[sl, None]] = 1.0
        cdf[:, -1] = 1.0
        pmf[lower] += np.sum(cdf[:, 0] * weight[sl])
        pmf[lower + 1 : upper + 1] += np.sum((cdf[:, 1:] - cdf[:, :-1]) * weight[sl, None], axis=0)
    mixed = pmf.tolist()
    return _checked_pmf(mixed), residual, rate


@lru_cache(maxsize=128)
def _heads(k, variance, ref, q, share):
    """HS | kills is the same beta-binomial as the control, summed once per integer kill total."""
    return _conditional_hs(_kills(k, variance, ref, q)[0], share)


def _conditional_hs(kills, share):
    import perf

    _require(_prob(share), "invalid_individual_share")

    # For fixed k the factors depending on H are Gamma(H+a)/H!
    # and Gamma(k-H+b)/(k-H)!. Compute each once, then normalize each row.
    def factor(alpha):
        return np.asarray([math.lgamma(j + alpha) - math.lgamma(j + 1) for j in range(len(kills))])

    head = factor(perf.HS_KAPPA * share)
    other = factor(perf.HS_KAPPA * (1 - share))
    n = np.arange(len(kills))
    diff = n[:, None] - n[None, :]
    logp = head[None, :] + other[diff]
    logp[diff < 0] = -np.inf
    weights = np.exp(logp - np.max(logp, axis=1)[:, None])
    weights /= np.sum(weights, axis=1)[:, None]
    h = np.sum(weights * np.asarray(kills)[:, None], axis=0).tolist()
    return _checked_pmf(h)


def _mean(pmf):
    return math.fsum(k * p for k, p in enumerate(pmf))


def _tails(pmf, line):
    over = math.fsum(pmf[math.floor(line) + 1 :])
    under = math.fsum(pmf[: math.ceil(line)])
    push = pmf[int(line)] if int(line) == line and line < len(pmf) else 0.0
    return over, under, push


def _same(x, y):
    return (
        isinstance(x, str)
        and isinstance(y, str)
        and bool(x.strip())
        and x.strip().casefold() == y.strip().casefold()
    )


def _identifier(x):
    return type(x) in (int, str) and str(x).isascii() and str(x).isdigit() and int(x) > 0


def _thunder(pv, p, team, opp, event, start):
    _require(
        pv.get("scope") == "series winner"
        and pv.get("market") == "Match Winner"
        and pv.get("series_format") == "bo3"
        and pv.get("draws_possible") is False
        and pv.get("availability") == "current"
        and pv.get("match_id") == event
        and pv.get("market_id") == "event-level main market"
        and op.ts(pv["canonical_start"]) == op.ts(pv["start_utc_from_source"]) == start,
        "winner_scope_or_event",
    )
    fixture = pv.get("fixture_id")
    url = pv.get("url_id")
    source = pv.get("source_event_id")
    if fixture is not None:
        _require(_identifier(fixture) and source == f"thunderpick:fx:{fixture}", "fixture_identity")
    else:
        _require(_identifier(url) and source == f"thunderpick:url:{url}", "fixture_identity")
    _require(type(pv.get("team_is_a")) is bool and type(pv.get("flipped")) is bool, "unknown_orientation")
    own, other = pv["source_team1"], pv["source_team2"]
    if pv["team_is_a"] == pv["flipped"]:
        own, other = other, own
    _require(_same(team, own) and _same(opp, other), "unverified_source_names")
    a, b = pv["odds_team"], pv["odds_opp"]
    _require(
        op.number(a)
        and op.number(b)
        and min(a, b) > 1
        and _close(p, b / (a + b), 1e-6)
        and _close(pv["p_opp"], 1 - p, 1e-6),
        "price_direction",
    )
    return source


def _poly(pv, p, team, opp, start):
    _require(
        pv.get("market") == "series winner (moneyline)"
        and "(bo3)" in pv["title"].casefold()
        and op.ts(pv["start"]) == start
        and pv.get("event_slug")
        and _identifier(pv.get("market_id"))
        and pv.get("condition_id")
        and pv.get("price_source") == "midpoint",
        "winner_scope_or_event",
    )
    _require(
        _same(pv["team_outcome"], team)
        and _same(pv["opp_outcome"], opp)
        and len(pv["outcomes"]) == len(pv["outcome_prices"]) == 2,
        "unverified_source_names",
    )
    own, other = pv["outcomes"]
    flipped = _same(own, opp) and _same(other, team)
    _require(flipped or (_same(own, team) and _same(other, opp)), "price_direction")
    a, b = map(float, pv["outcome_prices"])
    bid, ask = pv["best_bid"], pv["best_ask"]
    _require(
        _prob(a) and _prob(b) and _close(a + b, 1.0, 1e-6) and _prob(bid) and _prob(ask) and bid <= ask,
        "invalid_market_book",
    )
    quote = (bid + ask) / 2
    _require(_close(p, 1 - quote if flipped else quote, 1e-6), "price_direction")
    return [pv["event_slug"], pv["market_id"], pv["condition_id"]]


def _price(gi, event, team, opp, start, made):
    pv = gi.get("odds_provenance") or {}
    feed = pv.get("selected")
    p = gi.get("p_team_market")
    _require(
        feed in ("thunderpick", "polymarket")
        and pv.get("source") == feed
        and pv.get("sig")
        and pv.get("blip") is False
        and _prob(p)
        and _close(pv.get("p_team"), p, 1e-6),
        "missing_winner_price",
    )
    req = pv.get("query") or {}
    _require(
        _same(team, req.get("team"))
        and _same(opp, req.get("opponent"))
        and not _same(team, opp)
        and req.get("bo") == 3
        and op.ts(req["start"]) == start
        and pv.get("mapping_rev")
        and gi.get("mapping_rev") == pv.get("mapping_rev"),
        "query_mismatch",
    )
    checked = gi.get("odds_check") or {}
    _require(
        checked.get("result") in ("confirmed", "changed")
        and checked.get("transient") is False
        and checked.get("blip") is False
        and checked.get("used_sig") == pv["sig"] == checked.get("found_sig")
        and checked.get("used_selected") == feed == checked.get("found_selected"),
        "quote_check",
    )
    fetched = op.ts(pv["retrieved_at"])
    selected = op.ts(pv["selected_at"])
    check = op.ts(checked["checked_at"])
    age = pv.get("quote_age_s")
    _require(fetched <= selected <= check <= made < start and op.number(age) and age >= 0, "quote_clock")
    clocks = [fetched, selected - age]
    if checked.get("retrieved_at"):
        checked_seen = op.ts(checked["retrieved_at"])
        _require(checked_seen <= check, "quote_clock")
        clocks.append(checked_seen)
    for stamp in ("source_updated_at", "event_last_observed"):
        if pv.get(stamp):
            source_at = op.ts(pv[stamp])
            _require(source_at <= selected, "quote_clock")
            clocks.append(source_at)
    expiry = min(clocks) + (1800 if feed == "thunderpick" else 300)
    _require(made < expiry, "stale_price")
    key = _thunder(pv, p, team, opp, event, start) if feed == "thunderpick" else _poly(pv, p, team, opp, start)
    return (
        p,
        expiry,
        {
            "source": feed,
            "selection": pv["selected_at"],
            "retrieved": pv["retrieved_at"],
            "checked": checked["checked_at"],
            "price_key": op.digest([key, pv["sig"], event, req]),
            "price_updated": pv.get("source_updated_at"),
        },
    )


def _control(gi, g, player, start):
    import cm1
    import cm2
    import perf

    pf = gi.get("perf") or {}
    cm = pf.get("cm2_live") or {}
    inputs = cm.get("inputs") or {}
    _require(
        pf.get("version") == g.get("projection_source")
        and pf.get("version") in cs2_cm3.VERSIONS
        and pf.get("maps") == 2
        and cm.get("model") == cm2.VERSION
        and cm.get("artifact_sha") == cm2.ARTIFACT_SHA
        and cm.get("tables_sha")
        and pf.get("hltv_player_ids") == [player],
        "unverified_cm2",
    )
    day = datetime.fromtimestamp(start, UTC).date()
    _require(
        inputs.get("day") == day.toordinal()
        and date.fromisoformat(inputs["refit"]) <= day
        and inputs.get("maps", 0) > 0
        and inputs.get("r", 0) > 0
        and type(inputs.get("lan")) is bool
        and (gi.get("environment") or {}).get("tonight") == ("lan" if inputs["lan"] else "online"),
        "history_day",
    )
    exact = cm1.features(inputs)
    _require(
        len(cm["features"]) == len(exact) == 14 and all(_close(x, y) for x, y in zip(cm["features"], exact)),
        "feature_mismatch",
    )
    forecast = cm2.forecast(exact, g["line"])
    k, sd = forecast["lambda"], forecast["sd"]
    _require(
        0 < k
        and 0 < sd
        and _close(cm["lambda"], k)
        and _close(cm["sd"], sd)
        and _close(pf.get("lambda_kills"), k),
        "cm2_replay",
    )
    dist = g.get("dist") or {}
    share = None
    if g["prop"] == "kills":
        _require(
            dist.get("kind") == "normal"
            and _close(dist.get("lam"), round(k, 4))
            and _close(dist.get("sd"), round(sd, 4))
            and _close(pf["lambda"], k)
            and _close(pf["sd"], sd),
            "kill_control",
        )
        control = k
        native = tuple(forecast[key] for key in ("p_over_raw", "p_under_raw", "p_push_raw"))
    else:
        share = pf.get("hs_per_kill")
        _require(
            _prob(share)
            and _close(share, cm1.hs_ratio(inputs))
            and _close(pf["lambda"], k * share)
            and dist.get("kind") == "hs_bb"
            and dist.get("scope") == "12"
            and _close(dist["lam_kills"], k)
            and _close(dist["hs_per_kill"], share)
            and _close(dist["c"], cm2.FIT["spread_c"]),
            "individual_share",
        )
        control_kills = perf.kills_pmf(k, "12", cm2.FIT["spread_c"])
        control_hs = _conditional_hs(
            tuple(control_kills.get(i, 0.0) for i in range(max(control_kills) + 1)), share
        )
        control = _mean(control_hs)
        native = _tails(control_hs, g["line"])
    _require(_close(g["lambda_final"], round(control, 2)), "mean_mismatch")
    gap = (inputs["elo_own"] - inputs["elo_opp"]) / 400
    ref = 1 / (1 + 10 ** (-gap))
    _require(_prob(ref), "elo_reference")
    raw = tail.triple(g.get("probs_raw") or {}, "")
    _require(
        all(op.number(v) and 0 <= v <= 1 for v in raw)
        and abs(math.fsum(raw) - 1) <= 0.000151
        and raw[-1] < 1
        and (int(g["line"]) == g["line"] or raw[-1] == 0)
        and all(_close(a, round(b, 4)) for a, b in zip(raw, native)),
        "unverified_baseline_tails",
    )
    return (
        k,
        sd * sd,
        ref,
        share,
        {
            "cm2": cm2.ARTIFACT_SHA,
            "tables": cm["tables_sha"],
            "features": op.digest(inputs),
            "control_kills": k,
            "control_variance": sd * sd,
            "elo_map": ref,
            "hs_share": share,
        },
    )


def _forecast(config, line):
    k, v, ref, share, series = config
    q = _inverse(lambda w: w * w * (3 - 2 * w), series)
    kills, residual, rate = _kills(k, v, ref, q)
    pmf = kills if share is None else _heads(k, v, ref, q, share)
    _, mean, var, rounds, ot, round_win = _race(q)
    point = _mean(pmf)
    triple = _tails(pmf, line)
    _require(abs(math.fsum(triple) - 1) < 1e-8 and triple[-1] < 1, "tail_mass")
    return (
        point,
        triple,
        {
            "series_win": series,
            "map_win": q,
            "round_win": round_win,
            "overtime_per_map": ot,
            "rounds": 2 * rounds,
            "exposure": 2 * mean,
            "exposure_variance": 2 * var,
            "residual_variance": residual,
            "kills_per_weighted_round": rate,
            "expected_kills": _mean(kills),
            "raw_triple": triple,
        },
    )


def _native_offer(book, g, made):
    q = book["quote"]
    native = (q.get("anchors") or {}).get("target") or {}
    if (
        q.get("feed_odds_type") != "standard"
        or book.get("odds_type") != "standard"
        or q.get("over_available") is not True
        or q.get("under_available") is not True
        or native.get("market_type") != "standard"
        or native.get("over_offered") is not True
        or native.get("under_offered") is not True
        or native.get("book") != book["book"]
        or native.get("line") != g["line"]
        or not native.get("source_id")
        or str(native.get("market_id") or native.get("source_id")) != str(book["market_id"])
        or native.get("feed_state") != "ok"
        or not 0 <= made - op.ts(q["board_at"]) <= 1800
    ):
        return None
    for field in ("source_updated_at", "source_seen_at", "observed_at", "provider_read_at"):
        if native.get(field) and op.ts(native[field]) > made:
            return None
    keys = ("price_over", "price_under", "payout_over", "payout_under")
    if any(native.get(k) != q.get(k) for k in keys):
        return None
    return [native["source_id"], *[native.get(k) for k in keys]]


def prepare(res, verdict, model, at, event):
    """Capture the exact compact control now. No simulation, IO or mutation of a board result."""
    if not op.on("cs2") or verdict.get("state") != "GRADE":
        return None
    gi, g = res.get("grader_inputs") or {}, res.get("grade") or {}
    nm, b, pb = res.get("next_match") or {}, res.get("book") or {}, res.get("player_block") or {}
    pid = (pb.get("player") or {}).get("id")
    team = pb.get("playing_for") or pb.get("current_team")
    opp = nm.get("opponent")
    if (
        not isinstance(event, str)
        or not event.startswith("hltv:")
        or not _identifier(event[5:])
        or (nm.get("hltv_match") and str(nm["hltv_match"]) != event[5:])
        or not _identifier(pid)
        or not team
        or not opp
        or _same(team, opp)
        or str(nm.get("bo")).lower() not in ("3", "bo3")
        or gi.get("bo") != 3
        or gi.get("scope") != "12"
        or g.get("scope") != "12"
        or g.get("prop") not in ("kills", "hs")
        or gi.get("prop") != g["prop"]
        or not op.number(g.get("line"))
        or g["line"] <= 0
        or (2 * g["line"]) % 1
        or gi.get("line") != g["line"]
        or not op.number(g.get("lambda_final"))
        or g["lambda_final"] <= 0
        or not model
        or str(model).startswith("research:")
        or g.get("line_type") != "standard"
        or gi.get("line_type") != "standard"
        or b.get("book") not in ("prizepicks", "underdog")
        or not b.get("market_id")
        or not b.get("start")
        or not nm.get("start")
    ):
        return None
    made, start, listed = map(op.ts, (at, nm["start"], b["start"]))
    if made < op.ts(REGISTERED) or made + 2 >= min(start, listed) or abs(listed - start) > 1800:
        return None
    quote = _native_offer(b, g, made)
    if not quote:
        return None
    slug = nm.get("slug") or "hltv-" + event[5:]
    if str(slug).startswith("hltv-") and str(slug) != "hltv-" + event[5:]:
        return None
    q = b["quote"]
    locator = [slug, b["book"], str(b["market_id"]), str(pid), g["prop"], g["line"], event, start]
    revision = op.digest(
        [b["market_id"], g["line"], b["start"], {k: v for k, v in q.items() if k != "anchors"}]
    )
    raw = tail.triple(g.get("probs_raw") or {}, "")
    role = gi.get("sniping")
    info = {
        "protocol": PROTOCOL,
        "team": team,
        "opponent": opp,
        "canonical_start": nm["start"],
        "book_start": b["start"],
        "quote": quote,
        "role": ("awp" if role == 100 else "rifle" if role == 0 else "unknown")
        if op.number(role)
        else "unknown",
    }
    config = None
    expiry = None
    try:
        k, v, ref, share, cm = _control(gi, g, int(pid), start)
        info.update(cm)
        _require(
            gi.get("odds_provenance") == ((res.get("odds") or {}).get("provenance")), "different_live_quote"
        )
        p, expiry, evidence = _price(gi, event, team, opp, start, made)
        info.update(evidence)
        config = (k, v, ref, share, p)
        result = op.skip("pending_calculation", **info)
    except Gap as gap:
        result = op.skip(str(gap), **info)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError):
        result = op.skip("incomplete_inputs", **info)
    row = op.prediction(
        sport="cs2",
        event=event,
        player=pid,
        stat=g["prop"],
        period="maps12",
        platform=b["book"],
        offer=b["market_id"],
        line=g["line"],
        base=g["lambda_final"],
        model=model,
        variant=version(),
        baseline_at=at,
        known=at,
        start=op.iso(min(listed, start)),
        revision=revision,
        ref=locator,
        locator=locator,
        quote=("standard", ("over", "under"), q["board_at"]),
        result=result,
    )
    if expiry:
        row["quote_until"] = op.iso(expiry)
    return row, config, raw


def complete(item):
    """The caller must use opportunity.write, which rejects clocks past quote expiry and match start."""
    template, config, native = item
    row = dict(template)
    triple = None
    if config is not None:
        try:
            point, triple, facts = _forecast(config, row["line"])
            estimate = op.estimate(point, **row["evidence"], **facts)
            _require(len(op.encode(estimate)) <= 2048, "oversized_evidence")
            row.pop("missing")
            row.update(estimate)
        except Gap as gap:
            row["missing"] = str(gap)
        except (ArithmeticError, TypeError, ValueError, IndexError, KeyError):
            row["missing"] = "unavailable_distribution"
    _require(row.get("missing") != "pending_calculation", "unfinished_distribution")
    return tail.attach(row, native, "score_mixture_mr12", lambda: triple)


def collect(queue, res, verdict, model):
    if not op.on("cs2") or len(queue) >= 2500 or (res.get("grade") or {}).get("scope") != "12":
        return
    import veto_serve

    try:
        packet = prepare(res, verdict, model, op.now(), veto_serve.match_id_of(res))
    except (KeyError, TypeError, ValueError, IndexError, ArithmeticError, AttributeError):
        return
    if packet:
        queue.append(packet)


def finish(queue, path, *, clock=None, budget=0.8):
    """Independent post-board work. The existing journal settles the identical statistical locator."""
    import time

    if not op.on("cs2") or not queue:
        return {}
    clock = clock or time.time
    root = Path(path).parent
    already = op.recorded(root, [item[0] for item in queue])
    end = time.monotonic() + budget
    rows = []
    deferred = 0
    for item in queue:
        row = item[0]
        key = op.identity(row)
        if key in already:
            continue
        already.add(key)
        if time.monotonic() >= end:
            deferred += 1
            continue
        if op._deadline(row) <= clock() + 2:
            continue
        rows.append(complete(item))
    counts = op.write(root, rows, budget=0.2, clock=clock)
    if deferred:
        counts["simulation_deferred"] = deferred
    return counts
