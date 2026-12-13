"""Strict adapters for PG-06. These read existing receipts, never rebuild today's prices."""

import sqlite3

from . import quality as q


def _result(side, actual, line):
    if actual == line:
        return "push"
    return "win" if (actual > line) == (side == "over") else "loss"


def _choose(value, side):
    if q.chance(value):
        return value if side == "over" else 1 - value


def cs2(con, doc, as_of):
    """One P1 board unit, including only frozen alternatives actually saved at this horizon."""
    frozen = {v["id"]: q.stamp(v["frozen_at"]) for v in doc.get("challengers") or () if v.get("frozen_at")}
    for f in doc.get("pushes") or ():
        yield dict(sport="cs2", result="push", at=f["start"])
    for r in doc["rows"]:
        try:
            at, made = q.stamp(r["start"]), q.stamp(r["logged"])
            if at <= as_of - 14 * q.DAY:
                continue
            if made > at - 1800 or at > as_of:
                raise ValueError()
            saved = con.execute(
                "SELECT side,grade,line_type,units FROM forecast_copy WHERE forecast_id=?",
                (r["forecast_id"],),
            ).fetchone()
            side = {"More": "over", "Less": "under", "over": "over", "under": "under"}.get(saved[0])
            if not side:
                raise ValueError()
            pairs = {}
            for label, x in (r.get("challengers") or {}).items():
                if made <= frozen.get(label, float("inf")):
                    continue
                if not q.chance(x.get("p_base")) or abs(x["p_base"] - r["p"]) > 1e-6:
                    continue
                pairs[label] = (_choose(x.get("p"), side), x.get("lam"))
            yield dict(
                sport="cs2",
                provider=r["book"],
                version=r["version"],
                market=r["prop"],
                scope=str(r["scope"]),
                variant=saved[2] or "type-unknown",
                record="P1-30m",
                event=r["match"],
                at=at,
                side=side,
                grade=saved[1] or "ungraded",
                gate="zero" if saved[3] == 0 else None,
                p=_choose(r["p"], side),
                line=r["line"],
                actual=r["actual"],
                base=r.get("lam"),
                result=_result(side, r["actual"], r["line"]),
                rivals=pairs,
            )
        except (TypeError, ValueError, KeyError, OverflowError, sqlite3.Error):
            yield None


def league(rows, shown):
    for r in rows:
        r = dict(r)
        try:
            at = q.stamp(r["series_start"])
            if q.stamp(r["forecast_at"]) >= at:
                raise ValueError()
            status = r["st"]
            if status != "graded":
                yield dict(sport="lol", at=at, result=status if status in ("push", "void") else "pending")
                continue
            sh = shown(r)
            side = sh["side"]
            if (
                side not in ("over", "under")
                or not q.number(r.get("actual"))
                or r["over_hit"] not in (0, 1)
                or bool(r["over_hit"]) != (r["actual"] > r["line"])
            ):
                raise ValueError()
            result = _result(side, r["actual"], r["line"])
            reason = (
                "one_side"
                if sh.get("one_sided")
                else "side_unverified"
                if sh.get("side_offered") != 1
                else None
            )
            po, pu = sh["p_over"], sh["p_under"]
            if not q.chance(po) or not q.chance(pu) or not 0 < po + pu <= 1.00001:
                raise ValueError()
            if not r.get("model_version"):
                raise ValueError()
            version = r["model_version"] + "@" + q.tag(r.get("fit_sha"), sh.get("cal"))
            yield dict(
                sport="lol",
                at=at,
                provider=r["platform"],
                version=version,
                market=r["stat"],
                scope=str(r["scope"]),
                event=r["sid"],
                variant=r.get("odds_type") or "type-unknown",
                record="last-pregame-by-line",
                side=side,
                grade=sh.get("grade_label") or "ungraded",
                gate="zero" if r.get("units") == 0 else None,
                p=_choose(po / (po + pu), side),
                result=result,
                line=r["line"],
                actual=r["actual"],
                base=r.get("lambda"),
                skip=reason,
            )
        except (TypeError, ValueError, KeyError, OverflowError):
            yield None


def _sm(r, snap):
    """Score saved display probability only on its original basis. No walk-forward substitution."""
    at = q.stamp(r["start_utc"])
    made = q.stamp(r["forecast_at"])
    if made >= at:
        raise ValueError()
    z = dict(
        at=at,
        sport=r["league"],
        event=r["event"],
        market=r["stat"],
        provider=r["platform"],
        line=r["line"],
        actual=r.get("value"),
        base=r.get("mean"),
    )
    if r.get("outcome") in ("push", "void", None):
        return dict(z, result=r.get("outcome") or "pending")
    if r.get("outcome") not in ("over", "under") or not q.number(r.get("value")) or not r.get("sha"):
        raise ValueError()
    if (
        not snap
        or any(snap.get(k) != r.get(k) for k in ("league", "platform", "stat", "line"))
        or snap.get("record_id") != r.get("rid")
        or not r.get("rid")
        or snap.get("forecast_id") != r["fid"]
        or not made <= q.stamp(snap["shown_at"]) < at
        or snap.get("source") != "board"
    ):
        raise ValueError("no verified receipt")
    if not r.get("offer_scope"):
        raise ValueError("cannot separate periods")
    z.update(
        scope=r["offer_scope"],
        variant=r.get("variant") or "type-unknown",
        version="sm-1@" + q.tag(r["sha"], snap.get("versions")),
    )
    offered = snap.get("offered")
    if not isinstance(offered, (list, tuple)) or len(offered) != 2:
        raise ValueError()
    side = snap.get("side")
    if side not in ("over", "under"):
        if not str(snap.get("reason")).startswith("hold:") or r.get("chosen") not in ("over", "under"):
            raise ValueError()
        side = r["chosen"]
        if not q.chance(r["po"]) or not q.chance(r["pu"]) or not 0 < r["po"] + r["pu"] <= 1.00001:
            raise ValueError()
        p = _choose(r["po"] / (r["po"] + r["pu"]), side)
        z.update(record="held-model-only", grade="ungraded", gate="hold")
    else:
        p = snap.get("chance")
        if not q.chance(p) or snap.get("basis") not in ("incl_push", "excl_push"):
            raise ValueError()
        if snap["basis"] == "incl_push":
            pp = snap.get("p_push")
            if not q.chance(pp) or pp >= 1 or p + pp > 1.00001:
                raise ValueError()
            p = min(1.0, p / (1 - pp))
        z.update(
            record="first-display/" + snap["basis"],
            grade=snap.get("grade") or "ungraded",
            gate="hold" if str(snap.get("reason")).startswith("hold:") else None,
        )
    if offered[0 if side == "over" else 1] is not True:
        raise ValueError()
    if r["outcome"] != ("over" if r["value"] > r["line"] else "under") or r["line"] == r["value"]:
        raise ValueError()
    return dict(
        z,
        p=p,
        side=side,
        restriction=snap.get("reason") or "none",
        result="win" if r["outcome"] == side else "loss",
    )


def football_basketball(rows, snaps, now):
    for r in rows:
        try:
            # No reads outside the in-memory daily check. The data already belongs to one version.
            if q.stamp(r["forecast_at"]) <= now - 30 * q.DAY and not r.get("start_utc"):
                continue
            if q.stamp(r["start_utc"]) <= now - 14 * q.DAY:
                continue
            yield _sm(r, snaps.get(r["fid"]))
        except (TypeError, KeyError, ValueError, IndexError, OverflowError):
            yield None
