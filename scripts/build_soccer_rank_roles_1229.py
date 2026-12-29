"""Freeze official historical soccer roles. Input directories only. No forecasts, lines or results.

Usage: python scripts/build_soccer_rank_roles_1229.py DIRECTORY_WITH_PG05C DIRECTORY_WITH_FINAL_ROSTERS
The first directory contains PG05C-soccer-{competition}.jsonl.gz. The second
contains ESPN events.json and box.jsonl. Only exact agreement of both
independently captured lineups can prove a player's status. No result data
is written to the output, which is reviewed and digest-pinned separately.
"""
from collections import defaultdict, Counter
from datetime import datetime, timezone
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

SEAL = datetime(2026, 12, 11, 7, tzinfo=timezone.utc)


def time_of(raw):
    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if not value.tzinfo:
        raise ValueError("Unzoned time")
    return value


def ident(x):
    return isinstance(x, str) and x.isascii() and x.isdigit() and 0 < len(x) <= 16


def verified(box, schedule, saved):
    comp, event = box["comp"], box["eid"]
    key = f"soccer:espn:{comp}:{event}:{event}"
    (game,) = saved["event"]
    teams = (box["home"], box["away"])
    if (not all(map(ident, [*teams, event])) or len(set(teams)) != 2
            or game["league"] != "soccer" or game["event_id"] != key or game["status"] != "final"
            or game["settlement_source"] != "espn" or game["start_source"] != "espn" or game["reschedules"]
            or game["source_ids"] != [{"source": "espn", "source_id": event}]
            or schedule["done"] is not True or box["st"] != "STATUS_FULL_TIME" or box["period"] not in (None, 2)
            or any(box[k] != schedule[k] for k in ("comp", "date", "home", "away", "st"))
            or any(game[t + "_team_id"] != "soccer:team:espn:" + box[t] for t in ("home", "away"))):
        return
    start = time_of(game["start_utc"])
    if time_of(box["date"]) != start or not start < time_of(game["observed_at"]) <= time_of(game["known_at"]) <= SEAL:
        return
    facts, stamps = {}, set()
    for kind in ("starter", "role", "played"):
        facts[kind] = {}
        for row in saved[kind]:
            pid = row["participant_id" if kind == "played" else "subject_id"]
            stamp = row["observed_at"]
            stamps.add(stamp)
            if (pid in facts[kind] or row["event_id"] != key or row["league"] != "soccer"
                    or row["source"] != "espn" or stamp != row["known_at"] or not start < time_of(stamp) <= SEAL):
                return
            if kind == "played":
                if (row["final"] is not True or row["source_ref"] != event or row["includes_overtime"] != "no"
                        or row["participant_type"] != "player" or row["participation"] != "played"):
                    return
            elif row["status"] != "source_listed":
                return
            facts[kind][pid] = row
    # A prior XI (or even a mix of final refreshes) is not a single final roster.
    if len(stamps) != 1:
        return
    starters, reserves = [[], []], [[], []]
    seen, played = set(), set()
    for p in box["P"]:
        pid = p["pid"]
        if (not ident(pid) or type(p["starter"]) is not bool or type(p["sub"]) is not bool
                or p["ha"] not in ("home", "away") or p["team"] != box[p["ha"]]
                or type(p["app"]) not in (int, float) or p["app"] != int(p["starter"] or p["sub"])):
            return
        pos = teams.index(p["team"])
        label = "soccer:player:espn:" + pid
        starter, role = facts["starter"][label], facts["role"][label]
        if (label in seen or starter["present"] != ("yes" if p["starter"] else "no")
                or role["present"] != "yes" or not role["detail"]
                or (role["detail"] == "Substitute") == p["starter"]):
            return
        seen.add(label)
        if p["starter"] and not p["sub"]:
            starters[pos].append(pid)
        elif p["sub"] and not p["starter"]:
            reserves[pos].append(pid)
        elif p["starter"] or p["sub"]:
            return
        if p["app"] == 1:
            played.add(label)
    if (set(facts["starter"]) != seen or set(facts["role"]) != seen or set(facts["played"]) != played
            or any(len(s) != 11 for s in starters)):
        return
    return [comp, event, game["start_utc"], next(iter(stamps)),
            *[[teams[i], sorted(starters[i]), sorted(reserves[i])] for i in (0, 1)]]


def build(directory, roster):
    by_event = defaultdict(lambda: defaultdict(list))
    for p in sorted(directory.glob("PG05C-soccer-*.jsonl.gz")):
        comp = p.name[len("PG05C-soccer-"):-len(".jsonl.gz")]
        with gzip.open(p, "rt", encoding="utf8") as f:
            for line in f:
                _, _, row = json.loads(line)
                if not row["event_id"].startswith(f"soccer:espn:{comp}:"):
                    raise ValueError("Mixed competition")
                facts = by_event[row["event_id"]]
                if row["kind"] == "event":
                    facts["event"].append(row)
                if row["kind"] == "context" and row["context_kind"] in ("starter", "role"):
                    facts[row["context_kind"]].append(row)
                # The appearance indicator only. No statistic value is consulted.
                if row["kind"] == "stat" and row["source"] == "espn" and row["scope"] == "regulation" and row["stat"] == "shots":
                    facts["played"].append(row)
    events = json.loads((roster / "events.json").read_text(encoding="utf8"))
    boxes = [json.loads(s) for s in (roster / "box.jsonl").read_text(encoding="utf8").splitlines()]
    counts = Counter(x["eid"] for x in boxes)
    out = []
    for box in boxes:
        eid = box["eid"]
        key = f"soccer:espn:{box['comp']}:{eid}:{eid}"
        if counts[eid] != 1 or key not in by_event or eid not in events:
            continue
        try:
            proof = verified(box, events[eid], by_event[key])
        except (KeyError, ValueError, TypeError, AttributeError, IndexError):
            continue
        if proof:
            out.append(proof)
    return sorted(out)


if __name__ == "__main__":
    proofs = build(Path(sys.argv[1]), Path(sys.argv[2]))
    if not proofs:
        raise SystemExit("No verified games")
    payload = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in proofs)
    destination = Path(__file__).resolve().parents[1] / "sports/soccer_starter_roles_1229.jsonl"
    destination.write_text(payload, encoding="ascii", newline="\n")
    print(len(proofs), "games", sum(len(t[2]) for g in proofs for t in g[4:]), "used substitutes",
          len(payload), "bytes", sha256(payload.encode("ascii")).hexdigest())
