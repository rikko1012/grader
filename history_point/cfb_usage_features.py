"""Locked CFB full-game usage form. Input contains only prior exact-stat ESPN boxes."""

from datetime import datetime
from math import fsum, isfinite, sqrt

PARTS = {
    "rec": ("rec",),
    "rec_yds": ("rec_yds",),
    "rush_yds": ("rush_yds",),
    "pass_yds": ("pass_yds",),
    "rush_rec_yds": ("rush_yds", "rec_yds"),
    "pass_rush_yds": ("pass_yds", "rush_yds"),
}
ROLE = {
    "rec": "rec",
    "rec_yds": "rec",
    "rush_yds": "rush_att",
    "pass_yds": "pass_att",
    "rush_rec_yds": "rush_att",
    "pass_rush_yds": "pass_att",
}
LIMIT = {"rec": 0.6, "rec_yds": 7, "rush_yds": 9, "pass_yds": 30, "rush_rec_yds": 12, "pass_rush_yds": 35}


def numeric(v):
    return type(v) in (int, float) and isfinite(v) and float(v).is_integer()


def total(stats, market):
    values = [stats.get(k) for k in PARTS[market]]
    return sum(values) if all(numeric(v) for v in values) else None


def _mean(xs):
    return fsum(xs) / len(xs)


def _sd(xs):
    m = _mean(xs)
    return sqrt(_mean([(x - m) ** 2 for x in xs]))


def _positive(s, k):
    # This is strictly a prior role indicator. An absent receiving, rushing
    # or passing line is never used as a zero outcome or zero exposure.
    v = s.get(k)
    return int(numeric(v) and v > 0)


def design(market, rows, p1):
    """Rows are newest first. No line, roster, opponent or target-game facts."""
    if market not in PARTS or not 3 <= len(rows) <= 20 or not isfinite(p1):
        return None
    ss = [r["stats"] for r in rows]
    actual = [total(s, market) for s in ss]
    if None in actual:
        return None
    main = ROLE[market]
    uses_rec = market in ("rec", "rec_yds", "rush_rec_yds")
    uses_rush = market in ("rush_yds", "rush_rec_yds", "pass_rush_yds")
    uses_pass = market in ("pass_yds", "pass_rush_yds")
    required = (
        (("rec", "rec_yds") if uses_rec else ())
        + (("rush_att", "rush_yds") if uses_rush else ())
        + (("pass_att", "pass_cmp", "pass_yds") if uses_pass else ())
    )
    for s in ss:
        if any(not numeric(s.get(k)) or (not k.endswith("_yds") and s[k] < 0) for k in required):
            return None
        if uses_pass and s["pass_cmp"] > s["pass_att"]:
            return None
        if any(
            k.endswith("_yds") and s[k] and not s[e]
            for k, e in (("rec_yds", "rec"), ("pass_yds", "pass_att"), ("rush_yds", "rush_att"))
            if k in required
        ):
            return None
    dates = [datetime.fromisoformat(r["start"].replace("Z", "+00:00")) for r in rows]
    gaps = [(a - b).total_seconds() / 86400 for a, b in zip(dates, dates[1:])]
    if min(gaps) < 1:
        return None
    team = rows[0]["team"]
    tenure = next((i for i, g in enumerate(rows) if g["team"] != team), len(rows))
    season = next((i + 1 for i, g in enumerate(gaps) if g > 75), len(rows))
    stable = min(tenure, season)
    vol = [s[main] for s in ss]
    x = [
        len(rows),
        tenure / len(rows),
        stable / len(rows),
        min(30, gaps[0]),
        min(35, _mean(gaps)),
        _mean(actual[:stable]) - p1,
        p1,
        _sd(actual),
        _sd(vol),
        min(vol),
        max(vol),
        _mean(vol[:3]) - _mean(vol[3:] or vol),
        _mean(actual[:3]) - _mean(actual[3:] or actual),
        _mean([int(t < 0) for t in actual]),
    ]
    for n in (1, 3, len(rows)):
        weights = [2 ** (-i / 4) for i in range(n)]
        norm = fsum(weights)

        def ave(fn):
            return fsum(w * fn(s) for w, s in zip(weights, ss)) / norm

        y = fsum(w * v for w, v in zip(weights, actual)) / norm
        exposure = ave(lambda s: s[main])
        x.extend(
            [
                y - p1,
                exposure,
                ave(lambda s: _positive(s, "pass_att")),
                ave(lambda s: _positive(s, "rush_att")),
                ave(lambda s: _positive(s, "rec")),
            ]
        )
        if uses_rec:
            catches = ave(lambda s: s["rec"])
            yards = ave(lambda s: s["rec_yds"])
            x.extend(
                [
                    catches,
                    yards / max(1, catches),
                    ave(lambda s: int(s["rec"] >= 3)),
                    ave(lambda s: int(s["rec_yds"] >= 40)),
                ]
            )
        if uses_rush:
            carries = ave(lambda s: s["rush_att"])
            yards = ave(lambda s: s["rush_yds"])
            x.extend(
                [
                    carries,
                    yards / max(1, carries),
                    ave(lambda s: int(s["rush_att"] >= 8)),
                    ave(lambda s: int(s["rush_yds"] < 0)),
                    ave(lambda s: s["rush_att"] * _positive(s, "pass_att")),
                ]
            )
        if uses_pass:
            attempts = ave(lambda s: s["pass_att"])
            yards = ave(lambda s: s["pass_yds"])
            x.extend(
                [
                    attempts,
                    ave(lambda s: s["pass_cmp"]) / max(1, attempts),
                    yards / max(1, attempts),
                    ave(lambda s: int(s["pass_att"] >= 20)),
                ]
            )
    return x if all(isfinite(v) for v in x) else None


def apply(market, p1, x, fit):
    """A bounded correction to form, never a side, grade or probability."""
    if not x or len(x) != len(fit["b"]):
        return None
    r = fit["bias"] + fsum(
        b * min(3, max(-3, (v - m) / d)) for v, b, m, d in zip(x, fit["b"], fit["m"], fit["d"], strict=True)
    )
    if not isfinite(r):
        return None
    cap = 0.25 * abs(p1) + LIMIT[market]
    total = p1 + min(cap, max(-cap, 0.85 * r))
    if market == "rec":
        total = max(0, total)
    return round(total, 2)
