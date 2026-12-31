"""Compile a one-time read-only index of public pre-switch CS2 research.

Usage: python scripts/build_cs2_peer_refs.py <local snapshot directory> <prop_grades.csv.gz> <rows.jsonl.gz> <output.json>
Inputs are private original exports. Output contains only identifiers and hashes.
No platform credentials, quotes, names or probabilities are exported. Every pick
must still be visible and independently verifiable on the running server.
"""
from collections import Counter, defaultdict
from pathlib import Path
import csv
import gzip
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_peer_legacy as legacy
import research_cs2 as R


def documents(root, folder):
    files = sorted((root / folder).glob("*.json.gz"))
    if not files:
        raise ValueError(f"Missing {folder} export")
    for path in files:
        with gzip.open(path, "rt", encoding="utf-8-sig") as stream:
            yield json.load(stream)


def boxes(root):
    games = {}
    nick = defaultdict(set)
    schema = "match date event lan map_no map player team opp k d ek ed adr eadr kast ekast rating swing hs own opp_score"
    for page in documents(root, "hltv"):
        if page["cols"] != schema.split():
            raise ValueError("Unrecognized scoreboard schema")
        for row in page["rows"]:
            mid, day, pid, tid, opp = row[0], row[1], row[6], row[7], row[8]
            if day >= legacy.START.date().isoformat():
                continue
            name = page["players"][str(pid)]
            team, opponent = (page["teams"][str(x)][0] for x in (tid, opp))
            v = games.setdefault((mid, pid), dict(id=mid, player_id=pid, team_id=tid, team=team, opponent=opponent,
                                                  opp_id=opp, date=day, player=name, maps=[]))
            if (v["team_id"], v["opp_id"], v["player"], v["date"]) != (tid, opp, name, day):
                v["invalid"] = True
            nick[mid, R._norm(name)].add(pid)
            v["maps"].append([row[4], R.map_key(row[5]), row[9], row[10], None, row[19], row[20], row[21]])
    for (mid, pid), v in games.items():
        v["maps"].sort(key=lambda m: m[0])
        if len(nick[mid, R._norm(v["player"])]) != 1:
            v["invalid"] = True
    return games


def firsts(root, folder):
    out, seen = {}, set()
    for doc in documents(root, folder):
        for f in doc["rows"]:
            if f.get("kind") != "first" or legacy.utc(f["logged_at"]) >= legacy.START:
                continue
            key = f["pick_id"]
            if not legacy.positive(key) or not legacy.positive(f["id"]) or key in out or f["id"] in seen:
                raise ValueError("Multiple first forecasts")
            seen.add(f["id"])
            if folder == "finputs":
                gi = f.get("inputs") or {}
                perf = gi.get("perf") or {}
                share = perf.get("round_share") or {}
                f = dict(id=f["id"], logged_at=f["logged_at"], match_start=f["match_start"],
                         line=f.get("line"), projection=f.get("lambda"), prop=gi.get("prop"), scope=gi.get("scope"),
                         line_type=gi.get("line_type"), pids=perf.get("hltv_player_ids") or [], opponent=perf.get("hltv_opp_team"),
                         team=share.get("team_id"), opp=share.get("opp_id"), standin=gi.get("is_standin"),
                         confirmed=gi.get("roster_confirmed"))
            out[key] = f
    return out


def agrees(p, f):
    return bool(f and f["logged_at"] == p["logged_at"] and f["match_start"] == p["match_start"])


def fingerprint(players, entries, first):
    """Reject many-to-one or changing aliases, including ambiguity in other games.

    Another first forecast can corroborate only a name and team, never a
    quote or a value. A conflict on the original listing cannot be repaired.
    """
    ids, reverse, witness = defaultdict(set), defaultdict(set), set()
    candidates = defaultdict(set)
    for key, f in entries.items():
        p = players.get(key)
        if not p or not legacy.positive(p.get("player_id")):
            continue
        old = p["player_id"]
        ids[old].update(f["pids"])
        for pid in f["pids"]:
            reverse[pid].add(old)
        if (len(f["pids"]) != 1 or not legacy.positive(f["pids"][0]) or not agrees(p, f)
                or not agrees(p, first.get(key)) or f["id"] != first[key]["id"]
                or f["line"] != p["line"] or f["projection"] != p["lambda"]
                or type(p.get("on_board")) is not int or type(p.get("test")) is not int
                or p.get("on_board") != 1 or p["test"] not in (0, 2)
                or not legacy.positive(f["opponent"]) or not legacy.positive(f["opp"])
                or f["opp"] != f["opponent"] or f["opp"] == f["team"]
                or p["book"] not in ("prizepicks", "underdog") or not p.get("team")
                or (legacy.utc(p["match_start"]) - legacy.utc(p["logged_at"])).total_seconds() < 1800
                or f["standin"] is not False or not legacy.positive(f["team"])):
            continue
        row = old, f["pids"][0], R._norm(p["player"]), R._norm(p["team"]), f["team"]
        candidates[row].add(f["id"])
        if f["confirmed"] is True:
            witness.add(row)
    bindings = defaultdict(set)
    for old, pid, name, team, team_id in candidates:
        bindings[old, pid, name, team].add(team_id)
    return {(old, name, team): (pid, team_id, (old, pid, name, team, team_id) in witness)
            for (old, pid, name, team, team_id), seen in candidates.items()
            if ids[old] == {pid} and reverse[pid] == {old}
            and len(bindings[old, pid, name, team]) == 1
            and (len(seen) >= 2 or (old, pid, name, team, team_id) in witness)}


def grade_archive(path):
    grades = {}
    with gzip.open(path, "rt", encoding="utf8", newline="") as stream:
        for row in csv.DictReader(stream):
            key = (row["book"], row["line_id"])
            grades[key] = row if key not in grades else None
    return grades


def exact_market(p, v, grade):
    # Some early picks have no surviving input packet. If a later forecast
    # names the player without confirming its lineup, it may only identify a
    # candidate. Also require the independent exact original platform market.
    try:
        n = len(p["scope"])
        values = [m[5 if p["prop"] == "hs" else 2] for m in v["maps"][:n]]
        return (grade and grade["status"] == "graded" and grade["odds_type"] == "standard"
                and grade["matchid"] == str(v["id"]) and grade["book"] == p["book"]
                and grade["line_id"] == p["market_id"]
                and (R._norm(grade["player"]), R._norm(grade["team"]), R._norm(grade["opponent"]))
                == (R._norm(v["player"]), R._norm(v["team"]), R._norm(v["opponent"]))
                and legacy.utc(grade["start_time"]) == legacy.utc(p["match_start"])
                and grade["market"] == ("headshots" if p["prop"] == "hs" else "kills")
                and grade["maps"] == {"1": "1", "12": "1-2", "123": "1-3"}[p["scope"]]
                and float(grade["line"]) == p["line"] and float(grade["actual"]) == p["actual"]
                and grade["result"] == ("higher" if p["actual"] > p["line"] else "lower" if p["actual"] < p["line"] else "push")
                and grade["map_values"] == "+".join(str(m) for m in values))
    except legacy.BAD:
        return False


def prior_forecasts(path, wanted):
    # A separate historical export contains the actual first-line value and
    # earliest-start checks, including many rows with no saved model inputs.
    out = {}
    with gzip.open(path, "rt", encoding="utf8") as stream:
        for line in stream:
            item = json.loads(line)
            if item["forecast_id"] not in wanted:
                continue
            if item["forecast_id"] in out:
                raise ValueError("Duplicate audited forecast")
            keep = ("pick_id", "made_at", "start", "start_canonical", "event_id", "line", "projection_mean",
                    "made_after_match_earliest_listed_start", "made_after_match_first_settlement",
                    "suspect_inplay", "revision_kind")
            out[item["forecast_id"]] = {k: item[k] for k in keep}
    return out


def archived(p, mid, a, direct):
    if a is None:
        return direct
    try:
        return (a["revision_kind"] == "first" and a["pick_id"] == p["id"]
                and a["line"] == p["line"] and a["projection_mean"] == p["lambda"]
                and a["made_after_match_earliest_listed_start"] is False
                and a["made_after_match_first_settlement"] is False and a["suspect_inplay"] is False
                and legacy.utc(a["made_at"]) == legacy.utc(p["logged_at"])
                and legacy.utc(a["start"]) == legacy.utc(p["match_start"])
                and (legacy.utc(a["start_canonical"]) - legacy.utc(a["made_at"])).total_seconds() >= 1800
                and (a["event_id"] == "hltv:" + str(mid)
                     or (direct and a["event_id"] == "slug:" + p["match_slug"])))
    except legacy.BAD:
        return False


def make(root, archive, snapshot):
    grades = grade_archive(archive)
    first = firsts(root, "fcompact")
    entries = firsts(root, "finputs")
    games = boxes(root)
    players, earliest = {}, {}
    for page in documents(root, "picks"):
        for src in page["picks"]:
            if src["id"] in first or src["id"] in entries:
                if src["id"] in players:
                    raise ValueError("Duplicate pick reference")
                players[src["id"]] = {k: src.get(k) for k in legacy.FIELDS + ["test"]}
                try:
                    e = json.loads(src["result"])
                    mid = e["hltv_match"]
                    if not legacy.positive(mid) or e.get("source") != "hltv":
                        continue
                    for stamp in (src.get("match_start"), (e.get("schedule") or {}).get("original"),
                                  (e.get("schedule") or {}).get("start_lo"), src.get("settled_at")):
                        if stamp:
                            earliest[mid] = min(earliest.get(mid, legacy.START), legacy.utc(stamp))
                except legacy.BAD:
                    continue
    audited = prior_forecasts(snapshot, {"fc:" + str(f["id"]) for f in first.values()})
    people = fingerprint(players, entries, first)
    counts = Counter()
    selected = {}
    for key, p in players.items():
        if not (agrees(p, first.get(key)) and p.get("player") and p.get("team") and p.get("result")):
            continue
        pair = people.get((p["player_id"], R._norm(p["player"]), R._norm(p["team"])))
        if not pair:
            continue
        try:
            mid = json.loads(p["result"]).get("hltv_match")
        except legacy.BAD:
            continue
        pid, tid, confirmed = pair
        v = games.get((mid, pid))
        if not v or v.get("invalid") or v["team_id"] != tid:
            continue
        opp = v["opp_id"]
        f = entries.get(key)
        if not confirmed and (f or not exact_market(p, v, grades.get((p["book"], p["market_id"])))):
            continue
        if f and (not agrees(p, f) or f["id"] != first[key]["id"] or f["line"] != p["line"]
                  or f["projection"] != p["lambda"] or f["prop"] != p["prop"] or str(f["scope"]) != str(p["scope"])
                  or f["line_type"] != "standard" or f["pids"] != [pid] or f["team"] != tid or f["opp"] != opp
                  or f["opponent"] != opp or f["standin"] is not False or f["confirmed"] is not True):
            continue
        if mid not in earliest or (earliest[mid] - legacy.utc(p["logged_at"])).total_seconds() < 1800:
            continue
        if not archived(p, mid, audited.get("fc:" + str(first[key]["id"])), f is not None):
            continue
        market = (p["prop"], str(p["scope"]))
        if not legacy.confirms(R, p, v, v["opponent"], market, legacy.START):
            continue
        k = mid, pid, tid, opp, *market
        rank = legacy.utc(p["logged_at"]), str(p["id"])
        counts["verified"] += 1
        if k not in selected or rank > selected[k][0]:
            ref = [*k, key, first[key]["id"]]
            selected[k] = rank, ref + [legacy.stamp(p, ref)]
    rows = [selected[k][1] for k in sorted(selected)]
    if not rows:
        raise ValueError("No supported pre-switch releases")
    print("Verified receipts", counts["verified"], "unique records", len(rows), "matches", len({x[0] for x in rows}),
          "opponents", len({x[3] for x in rows}))
    return rows


def encode(rows):
    return "[\n" + ",\n".join(json.dumps(row, separators=(",", ":")) for row in rows) + "\n]\n"


if __name__ == "__main__":
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    content = encode(make(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])))
    if len(content) > 1500000:
        raise ValueError("Index exceeds runtime budget")
    Path(sys.argv[4]).write_text(content, encoding="utf8", newline="\n")
