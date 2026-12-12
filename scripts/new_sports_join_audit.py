"""Read-only join audit for the esports new sports (VAL, CoD): captured offer -> scheduled event -> team -> roster player.

Walks every captured offer through the same steps as sports.new_sports.identity.resolve and records the FIRST step that
fails, so a lost line is split into a mapping miss (event exists at that start, a team / player string does not match) vs
no scheduled event (nothing captured at that start). Reads files only; opens nothing for writing; never fetches a source.

python -m scripts.new_sports_join_audit [--root DATA_DIR/new_sports] [--now ISO] [--vlr-eastern]

--vlr-eastern re-reads each captured VLR event start as America/New_York wall time (vlr.gg's data-utc-ts attribute is
Eastern time: its own server-rendered text shows data-utc-ts 06:35 as "5:35 AM CST"). In-memory what-if only.
"""
import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sports.new_sports.identity import instant, key  # noqa: E402

SNAPSHOTS = (("prizepicks", "offers.json"), ("underdog", "underdog-offers.json"))
MAX_AGE_S, TOL_S = 21600, 900


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def eastern(start_iso):
    from zoneinfo import ZoneInfo
    naive = instant(start_iso).replace(tzinfo=None)
    return naive.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc).isoformat()


def inventory(sport_dir, at, vlr_eastern=False):
    """Every upcoming detail file, with its state. -> (fresh scheduled events, players, all events any state, counts)."""
    up = Path(sport_dir) / "upcoming"
    idx = _read(up / "index.json") or {}
    ids = [str(i) for i in idx.get("ids") or []]
    pending = {str(i) for i in idx.get("pending_teams") or []}
    inv = Counter(index_ids=len(ids), index_pending=len(pending))
    idx_age = (at - instant(idx["observed_at"])).total_seconds() if idx.get("observed_at") else None
    inv["index_fresh"] = int(idx_age is not None and 0 <= idx_age <= MAX_AGE_S)
    fresh, players, every = [], [], []
    for mid in ids:
        d = _read(up / f"{mid}.json")
        if d is None:
            inv["detail_not_fetched"] += 1
            continue
        if d.get("error"):
            inv["detail_error"] += 1
            continue
        if d.get("pending_teams"):
            inv["detail_pending_teams"] += 1
            continue
        e = dict(d["event"])
        if vlr_eastern and e.get("source") == "vlr":
            e["start"] = eastern(e["start"])
        every.append(e)
        age = (at - instant(e["observed_at"])).total_seconds()
        if not 0 <= age <= MAX_AGE_S:
            inv["detail_stale"] += 1
            continue
        if e.get("status") != "scheduled":
            inv["detail_not_scheduled"] += 1
            continue
        if instant(e["start"]) <= at:
            inv["detail_started"] += 1
            continue
        inv["detail_fresh_scheduled"] += 1
        ps = d.get("players") or []
        inv["events_with_players"] += bool(ps)
        inv["players"] += len(ps)
        fresh.append(e)
        players.extend(ps)
    for p in up.glob("*.json"):
        if p.stem.isdigit() and p.stem not in ids and p.stem not in pending:
            inv["detail_file_not_in_index"] += 1
    return fresh, players, every, inv


def aliases(team):
    return {key(v) for v in team.get("aliases", []) if key(v)}


def stage(offer, events, players, every, at):
    """-> (bucket, evidence). Same order and rules as identity.resolve."""
    start = instant(offer["start"])
    if start <= at:
        return "started", None
    own = {key(offer.get("team")), key(offer.get("team_name"))} - {""}
    opponent = key(offer.get("opponent"))
    pair = {key(v) for v in offer.get("teams", []) if key(v)}
    near = [e for e in events if abs((instant(e["start"]) - start).total_seconds()) <= TOL_S
            and len(e.get("teams") or []) == 2]
    if not near:
        # any captured event (any state) naming this team? -> its start offset; else nothing captured with this name
        named = [(e, (instant(e["start"]) - start).total_seconds()) for e in every
                 if any(own & aliases(t) for t in e.get("teams") or [])]
        if named:
            e, dt = min(named, key=lambda x: abs(x[1]))
            return "no_event:team_captured_other_start", {"offset_h": round(dt / 3600, 2), "event": e["id"]}
        return "no_event:nothing_captured_at_start_or_name", None
    side = [(e, i) for e in near for i, t in enumerate(e["teams"]) if own & aliases(t)]
    if not side:
        return "mapping:team", {"offer_team": sorted(own), "opponent": opponent,
                                "events_at_start": [[sorted(aliases(t)) for t in e["teams"]] for e in near]}
    ok = []
    for e, i in side:
        sets = [aliases(t) for t in e["teams"]]
        if pair:
            if len(pair) != 2 or not all(v == key(offer.get("team")) or any(v in s for s in sets) for v in pair) \
                    or not pair & sets[1 - i]:
                continue
        elif not opponent or opponent not in sets[1 - i]:
            continue
        ok.append((e, i))
    if not ok:
        return "mapping:opponent", {"offer_opponent": opponent, "offer_pair": sorted(pair),
                                    "events": [[sorted(aliases(t)) for t in e["teams"]] for e, _ in side]}
    found, roster = [], []
    for e, i in ok:
        tid = e["teams"][i]["id"]
        mine = [p for p in players if p.get("team_id") == tid and (not p.get("event_id") or p["event_id"] == e["id"])
                and 0 <= (at - instant(p["observed_at"])).total_seconds() <= MAX_AGE_S]
        roster.extend(p.get("name") for p in mine)
        found += [(e["id"], p["id"]) for p in mine
                  if key(offer.get("player")) in ({key(p.get("name")), *[key(v) for v in p.get("aliases", [])]} - {""})]
    if not roster:
        return "roster:empty", {"event": ok[0][0]["id"]}
    if not found:
        return "mapping:player", {"offer_player": offer.get("player"), "roster": sorted(set(roster))}
    if len(set(found)) != 1:
        return "ambiguous", {"matches": sorted(set(found))}
    return "joined", None


def audit(root, now=None, vlr_eastern=False, sports=("valorant", "cod"), examples=8):
    from sports.new_sports import identity
    at = instant(now) if now else datetime.now(timezone.utc)
    at_iso = at.isoformat()
    out = {"now": at_iso, "vlr_eastern": vlr_eastern, "sports": {}}
    for sport in sports:
        sdir = Path(root) / sport
        events, players, every, inv = inventory(sdir, at, vlr_eastern)
        rep = {"upcoming": dict(inv), "platforms": {}}
        for platform, name in SNAPSHOTS:
            board = _read(sdir / name)
            if board is None:
                continue
            offers = [o for o in board.get("offers") or [] if isinstance(o, dict)]
            age = (at - instant(board["built_at"])).total_seconds() if board.get("built_at") else None
            buckets, ex, offsets, check = Counter(), defaultdict(list), Counter(), Counter()
            for o in offers:
                b, ev = stage(o, events, players, every, at)
                buckets[b] += 1
                if ev and len(ex[b]) < examples:
                    ex[b].append({"player": o.get("player"), "team": o.get("team"), "opponent": o.get("opponent"),
                                  "start": o.get("start"), **ev})
                if b == "no_event:team_captured_other_start":
                    offsets[ev["offset_h"]] += 1
                if not vlr_eastern:
                    r = identity.resolve(o, events, players, now=at_iso)
                    check["resolved" if r.get("resolved") else r.get("reason")] += 1
            rep["platforms"][platform] = {"snapshot_age_s": round(age) if age is not None else None, "offers": len(offers),
                                          "buckets": dict(buckets), "offset_h": {str(k): v for k, v in offsets.items()},
                                          "examples": dict(ex), **({"resolve_check": dict(check)} if check else {})}
        out["sports"][sport] = rep
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root")
    ap.add_argument("--now")
    ap.add_argument("--vlr-eastern", action="store_true")
    a = ap.parse_args(argv)
    if a.root:
        root = Path(a.root)
    else:
        from sports.config import DATA_DIR
        root = DATA_DIR / "new_sports"
    print(json.dumps(audit(root, a.now, a.vlr_eastern), indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
