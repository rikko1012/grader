"""Private, read-only provenance of the maps already inspected for settlement.

A backup can be suitable for an outcome while the HLTV score is still missing.
No extra database or upstream reads. No player identifiers leave this summary.
"""
from collections import Counter
from datetime import datetime, timezone
import json

# Scheduled watch scans are 2h apart. Leave an extra hour for scheduling
# and processing after both the first result and the last permitted retry.
WAIT_S = 3 * 3600


def _parse(v):
    return json.loads(v) if isinstance(v, str) else v


def _confirmed(r):
    """Replay the collector's verified-hs receipt against the current ten players."""
    try:
        mid, mapid, number, roster, packed, signature = _parse(r["receipt"])
        players = sorted(_parse(r["receipt_rows"]))
        if (len(players) != 10 or len({p[0] for p in players}) != 10
                or [mid, mapid, number] != [r["matchid"], r["mapid"], r["number"]]
                or [p[:3] for p in players] != roster or not any(p[3] for p in players)
                or type(signature) is not int or not isinstance(packed,str) or len(packed) != 40):
            return False
        checksum = 0
        for i, (pid, team, kills, hs) in enumerate(players):
            if (any(type(v) is not int for v in (pid, team, kills, hs)) or min(pid,team)<=0
                    or not 0 <= hs <= kills <= 99 or packed[i*4:i*4+4] != f"{kills:02}{hs:02}"):
                return False
            for value in (pid,kills,hs):
                checksum = (checksum*31 + value) % 1000000007
        return signature == checksum
    except (ValueError,TypeError,IndexError,KeyError):
        return False


def _time(value):
    if isinstance(value,str):
        value = datetime.fromisoformat(value.replace("Z","+00:00"))
    if not isinstance(value,datetime) or value.tzinfo is None:
        raise ValueError("Missing timestamp")
    return value.astimezone(timezone.utc)


def _period(r, now, kind):
    """Respect the collector's shared overview gate and each page's not-before."""
    try:
        dates = []
        for gate in ("overview",) if kind=="overview" else ("overview","economy"):
            raw = r.get(gate+"_gate")
            if raw is not None:
                state = _parse(raw)
                if not isinstance(state,dict) or "until" not in state:
                    return "unknown", None
                if state["until"]:
                    dates.append(_time(state["until"]))
        if r.get(kind+"_after") is not None:
            dates.append(_time(r[kind+"_after"]))
        if dates and max(dates)>now:
            return "paused", max(dates)
        first = _time(r["seen"])
        if (first-now).total_seconds()>60:
            return "unknown", None
        elapsed = (now-max([first, *dates])).total_seconds()
        return ("late" if elapsed>=WAIT_S else "waiting"), None
    except (ValueError, TypeError, KeyError, OverflowError):
        return "unknown", None


def report(maps, now, truncated=False):
    n = Counter({k:0 for k in ("overview","receipt","api_only","partner_only","unverified",
                               "receipt_conflicts","overview_missing","economy_missing",
                               "official_missing","official_paused","official_waiting","official_late")})
    resumes = []
    for r in maps:
        complete = (r["final"] and r["players"]==r["ids"]==r["kd"]==r["recorded"]==r["hits"]==10
                    and r["team_a"]==r["team_b"]==5 and r["scores"]==r["teams"]==2
                    and r["rounds"] in (0, r["high"]+r["low"]))
        page = bool(complete and (r.get("overview_version") or 0)>0 and r.get("details")==10)
        receipt = r.get("receipt") is not None and _confirmed(r)
        if r.get("receipt") is not None and not receipt:
            n["receipt_conflicts"] += 1
        verified = page or (complete and receipt)
        if page:
            n["overview"] += 1
        elif verified:
            n["receipt"] += 1
        else:
            n["official_missing"] += 1
            category = ("api_only" if complete and r["api_marker"] else
                        "partner_only" if r.get("backup") else "unverified")
            n[category] += 1
        for kind, present in (("overview", page), ("economy", (r.get("economy_version") or 0)>0)):
            if present:
                continue
            n[kind+"_missing"] += 1
            stage, at = _period(r,now,kind)
            n[kind+"_"+stage] += 1
            if kind=="overview" and not verified:
                n["official_"+stage] += 1
            if at:
                resumes.append(at)

    unknown = truncated or n["overview_unknown"] or n["economy_unknown"]
    level = ("wrong" if n["official_late"] or n["receipt_conflicts"] else
             "unknown" if unknown else "look" if n["overview_missing"] or n["economy_missing"] else "good")
    note = (f"{n['overview']} full HLTV scoreboards, {n['receipt']} confirmed by receipt, "
            f"{n['api_only']} API only, {n['partner_only']} backup only, {n['unverified']} unverified. "
            f"Missing pages {n['overview_missing']} overview and {n['economy_missing']} economy, "
            f"{n['overview_paused']+n['economy_paused']} paused, {n['overview_late']+n['economy_late']} overdue")
    if n["receipt_conflicts"]:
        note += f", {n['receipt_conflicts']} receipt conflicts"
    if resumes:
        note += f", first permitted retry {min(resumes):%Y-%m-%d %H:%M UTC}"
    return dict(level=level, note=note, counts=dict(n),
                earliest_retry=min(resumes).isoformat() if resumes else None)
