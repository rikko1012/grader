"""Price-independent singles form where only the athlete has been linked.

Inputs are the verified log admitted by tennis_player_log or tennis_score_log.
No fixture is invented. These response-only estimates cannot enter settlement,
book matching, the actionable index or the automatic entry builder.
"""
from datetime import datetime
import math
import time

import history_point
from offer_contracts import tennis_player_log as singles

VERSION = "tennis-form-1"
_BAD = (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, OSError)


def _t(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError
    return t.timestamp()


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _quote(r, now):
    e, p, m, o, sc = (r[k] for k in ("event", "player", "market", "offer", "scout"))
    app, line = o["platform"], o["line"]
    seen = _t(o["seen_at"])
    expires = min(_t(e["start_utc"]), _t(e["lock_utc"]), seen + 300)
    for v in (r.get("inventory_until"), r.get("expires_at"), o.get("expires_at")):
        if v is not None:
            expires = min(expires, v if _number(v) else _t(v))
    if (r["sport"] != "tennis" or r.get("research_only") is not True
            or r.get("view_only") is not True or r.get("slip_ok") is not False
            or r.get("stale") or r.get("inventory_only") or r.get("price_pending")
            or r.get("forecast_pending") or e["status"] != "scheduled" or e["id_kind"] != app
            or not singles.provider_id(e["id"], app) or not singles.provider_id(p["id"], app, player=True)
            or p["id"] != p["key"] or p["team"] != p["name"] or p["opponent"] == p["name"]
            or not all(singles.full_name(x) for x in (p["name"], p["opponent"]))
            or len(e["teams"]) != 2 or {p["name"], p["opponent"]} != set(e["teams"])
            or sc.get("read_rev") != "history-only" or sc.get("chance_withheld") or sc.get("no_stake")
            or sc.get("uncalibrated") or sc.get("forecast_at") or sc.get("offer_fact")
            or (sc.get("hold") or {}).get("code") or r["state"]["kind"] != "ok"
            or m["period"] != "full_game" or m["stat_label"] not in singles._LABELS[m["stat"]]
            or o["revision_kind"] != "exact" or not o["revision"] or not o["offer_id"]
            or not _number(line) or not seen <= now < expires
            # workspace_expansion serializes str(o["line"]), including the
            # decimal of a whole-number float. Keep the exact receipt spelling.
            or r["key"] != f'{e["id"]}|{p["id"]}|{m["stat"]}|full_game|{line}'):
        return
    sides = [s for s in ("over", "under") if o[s]["offered"] is True]
    if r.get("price_ladder_only"):
        if (app != "prizepicks" or m["line_type"] not in ("demon", "goblin")
                or sides != ["over"] or not _number(r.get("inventory_until"))):
            return
    elif m["line_type"] != "standard" or len(sides) != 2:
        return
    return [r["key"], p["name"], p["opponent"], app, o["offer_id"], o["revision"],
            m["line_type"], sides, seen, e["start_utc"], e["lock_utc"]], expires


def attach(r, games, until, now):
    """Only after the provider and tour checks and the common log cutoffs."""
    try:
        key, end = _quote(r, now)
        if (not _number(until) or not 5 <= len(games) <= 20 or not now < until
                or any(r["scout"].get(k) is not None for k in ("side", "projection", "grade", "p_side"))
                or r.get("history", {}).get("l10")):
            return r
        m, o = r["market"], r["offer"]
        points, last = [], now
        for row in games:
            x, dt = row["value"], _t(row["date"])
            if (not _number(x) or (m["stat"] != "fantasy_tennis" and (x < 0 or int(x) != x))
                    or not dt < _t(row["known_at"]) <= now or not dt < last
                    or row["source"] not in ("espn", "thescore") or row["opponent"] == r["player"]["name"]):
                return r
            last = dt
            points.append((row["event_id"], row["date"], x))
        point = history_point.estimate(points, r["event"]["id"], before=r["event"]["start_utc"])
        if not point:
            return r
        over = sum(x > o["line"] for _, _, x in points)
        under = sum(x < o["line"] for _, _, x in points)
        receipt = dict(version=VERSION, key=key, until=min(until, end), at=now, point=point,
                       over=over, under=under, push=len(points) - over - under)
        return dict(r, form_projection=receipt)
    except _BAD:
        return r


def _reset(r):
    out = dict(r)
    out.pop("form_projection", None)
    out.pop("point_estimate", None)
    out.pop("research_sample", None)
    reason = "Check the latest player log for this line."
    out.update(view_only=True, research_only=True, slip_ok=False,
               scout=dict(grade=None, side=None, p_side=None, projection=None, p_over=None, p_under=None,
                          p_push=None, units=0., units_model=0., read_rev="history-only",
                          hold=dict(short="Player log", reason=reason), stake_reason=reason,
                          validation=dict(kind="history", label="Player log", detail=reason)))
    return out


def display(r, now=None):
    """No payout inference. Only a form band, even if the board has a shared grade."""
    from grade_every import letter
    now = time.time() if now is None else now
    try:
        key, end = _quote(r, now)
        proof = r["form_projection"]
        pt = proof["point"]
        n, over, under, push = pt["n"], proof["over"], proof["under"], proof["push"]
        if (key != proof["key"] or proof["version"] != VERSION or not _number(proof["until"])
                or not _number(proof["at"]) or not key[8] <= proof["at"] <= now < proof["until"] <= end
                or pt["model"] != history_point.VERSION or not _number(pt["projection"])
                or not all(type(i) is int and i >= 0 for i in (n, over, under, push))
                or not 5 <= n == over + under + push <= 20):
            return _reset(r)
        sides = key[7]
        detail = (f"Recent form across {n} completed singles matches. Newer results count more in the projection. "
                  "The chance uses decided results at this line, adjusted toward even. "
                  "The matchup and format are unverified.")
        reason = "Form estimate only. No slip allocation."
        s = dict(side=None, p_side=None, grade=None, p_over=None, p_under=None,
                 p_push=round(push/n, 6), units=0., units_model=0., read_rev="history-only",
                 ap="history", chance_basis="excl_push", projection=pt["projection"],
                 model_version=VERSION, alternate_until=proof["until"], stake_reason=reason,
                 validation=dict(kind="player_form", label="Recent form", detail=detail),
                 hold=dict(short="Recent form", reason=reason))
        # Beta(4,4) regularization of P(over | no push) matches other form bands.
        # At a tie both directions have identical support. Never default to Under.
        if over + under >= 5 and over != under and pt["projection"] != r["offer"]["line"]:
            side = sides[0] if len(sides) == 1 else ("over" if over > under else "under")
            po = (over + 4) / (over + under + 8)
            p = round(po if side == "over" else 1-po, 6)
            s.update(side=side, p_side=p, model_grade=letter("tennis", p, 1.),
                     p_over=round(po, 6) if "over" in sides else None,
                     p_under=round(1-po, 6) if "under" in sides else None)
        return dict(r, scout=s, point_estimate=pt, slip_ok=False, view_only=True, research_only=True)
    except _BAD:
        return _reset(r)
