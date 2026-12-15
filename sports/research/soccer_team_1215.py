"""Local-only control and input coverage audit. Never write an opportunity row."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from forecast_feedback.opportunity import ts
from sports import expansion_forecasts, expansion_research
from sports.projection_candidates import opportunity_soccer as pitch

STATS = ("passes_attempted", "saves")


def _read(path):
    with gzip.open(path) as src:
        return json.load(src)


def _reviewed(archive):
    """Choose before checking grade or outcome. No repeated quotes for a player/market."""
    cohort = {}
    for x in sorted(archive, key=lambda r: (r["made_at"], r["id"])):
        if (
            x["stat"] not in STATS
            or x["scope"] not in ("full_game", "regulation")
            or not x["identity_ok"]
            or x.get("history_scope") != "regulation"
            or x.get("settlement_scope") not in ("regulation", None)
            or x.get("extra_time") not in ("none", None)
            or x.get("letter_basis") == "chance_payout_unknown"
            or ts(x["made_at"]) >= ts(x["start"])
        ):
            continue
        key = tuple(x[k] for k in ("event_id", "player_id", "stat", "platform", "scope"))
        cohort.setdefault(key, x)
    out = {}
    for stat in STATS:
        a = [
            x
            for x in cohort.values()
            if x["stat"] == stat
            and x["grade"] == "A+"
            and x["reviewed"]
            and x["outcome"] in ("over", "under")
            and x["actual"] is not None
            and ts(x["known_at"]) > ts(x["start"])
        ]
        out[stat] = {}
        for key, rows in (
            ("including_legacy", a),
            ("explicit_regulation", [x for x in a if x.get("settlement_scope") == "regulation"]),
        ):
            if rows:
                out[stat][key] = {
                    "offers": len(rows),
                    "events": len({x["event_id"] for x in rows}),
                    "wins": sum(x["side"] == x["outcome"] for x in rows),
                    "predicted": round(mean(x["p_side"] for x in rows), 5),
                    "mae": round(mean(abs(x["projection"] - x["actual"]) for x in rows), 5),
                }
    return out


def _first(archives):
    saved = {}
    for path in archives:
        doc = _read(path)
        at = ts(doc["built_at"])
        for o in doc["offers"]:
            if (
                o.get("stat") not in STATS
                or o.get("promotional")
                or o["variant"] not in ("standard", "balanced")
                or not 0 <= at - ts(o["observed_at"]) < 300
                or at >= ts(o["start"])
            ):
                continue
            f = doc["forecasts"].get(expansion_forecasts.offer_key(o))
            ps = doc["research"].get(expansion_research.key(o))
            if (
                not f
                or not ps
                or f["identity"] != ps.get("identity")
                or f["offer_revision"] != o["revision"]
                or f.get("history_scope") != "regulation"
                or f.get("extra_time")
                or f.get("settlement_scope", "regulation") != "regulation"
                or ts(f["made_at"]) > at
            ):
                continue
            e = f["identity"]["event_id"]
            key = (e, f["identity"]["player_id"], o["platform"], o["stat"], o["scope"], o["offer_id"])
            if key not in saved or saved[key][0] > at:
                saved[key] = (at, o, f, ps, doc["research_events"].get(e, []))
    return saved


def _available(r, cutoff):
    return max(ts(r["known_at"]), ts(r["observed_at"])) <= cutoff


class Archive:
    """Read saved revisions by ESPN identity, using both knowledge and observation clocks."""

    def __init__(self, paths, saved):
        players, events = {k[1] for k in saved}, {k[0] for k in saved}
        self.starters = defaultdict(list)
        self.data = defaultdict(list)
        self.dates = defaultdict(list)
        for path in paths:
            with gzip.open(path) as src:
                for raw in src:
                    rev, rid, x = json.loads(raw)
                    if x["kind"] == "event":
                        self.dates[x["event_id"]].append((rev, rid, x))
                    elif (
                        x["kind"] == "stat"
                        and x["participant_id"] in players
                        and x["stat"] in (*STATS, "minutes")
                        and x.get("scope") == "regulation"
                    ):
                        self.data[x["participant_id"], x["stat"]].append((rev, rid, x))
                    elif (
                        x["kind"] == "context"
                        and x.get("context_kind") == "starter"
                        and x["event_id"] in events
                    ):
                        self.starters[x["event_id"], x["subject_id"]].append(x)

    def event(self, eid, cutoff, status="final"):
        known = [row for row in self.dates[eid] if _available(row[2], cutoff)]
        if known:
            e = max(known, key=lambda r: r[:2])[2]
            if e["status"] == status:
                return e
        return None

    def history(self, pid, stat, cutoff):
        latest = {}
        for _, _, x in sorted(self.data[pid, stat], key=lambda r: r[:2]):
            if _available(x, cutoff):
                latest[x["event_id"], x["source"]] = x
        out = []
        for (key, source), r in latest.items():
            ev = self.event(key, cutoff)
            if ev and r["final"] and r["participation"] == "played" and r["value"] is not None:
                out.append(
                    {
                        "event_id": key,
                        "source": source,
                        "date": ev["start_utc"],
                        "value": r["value"],
                        "known_at": r["known_at"],
                    }
                )
        return out


def audit(directory):
    files = sorted(directory.glob("raw-research-*-soccer.gz"))
    saved = _first(files)
    archive = Archive(directory.glob("PG05C-soccer-*.jsonl.gz"), saved)
    coverage = {s: Counter() for s in STATS}
    for (event, pid, _, stat, *_rest), (at, o, f, ps, entries) in saved.items():
        c = coverage[stat]
        ev = archive.event(event, at, "scheduled")
        clubs = {ev["home_team_id"], ev["away_team_id"]} if ev else set()
        c.update(
            offers=1,
            two_sided=int(len(o["sides"]) == 2),
            target_clubs=int(len(clubs) == 2 and None not in clubs),
            used_context=int(bool(f.get("context_used"))),
            possession=int(any("possession" in str(x).lower() for x in (entries, ps, f))),
            starter_saved=int(any(_available(x, at) for x in archive.starters[event, pid])),
            lineup_display=int(
                any(
                    x.get("label") == "Starting lineup" and ts(x["known_at"]) <= at
                    for x in ps.get("context_rows", [])
                )
            ),
            past_opponent_label=int(any(x.get("opponent") for x in ps.get("games", []))),
            minutes_display=int(any(x["stat"] == "minutes" and x["games"] for x in ps.get("stats", []))),
            sot_form_display=int(
                any(
                    x.get("source") == "football-data"
                    and "on target" in x.get("label", "").lower()
                    and ts(x["known_at"]) <= at
                    for x in entries
                )
            ),
            market_display=int(
                any(
                    x.get("source") in ("kalshi", "polymarket") and 0 <= at - ts(x["checked_at"]) < 900
                    for x in entries
                )
            ),
        )
        for cutoff, point in [(ts(f["made_at"]), "issue"), (at, "snapshot")]:
            pairs = pitch._paired(
                archive.history(pid, stat, cutoff),
                archive.history(pid, "minutes", cutoff),
                cutoff,
                event,
                linked=f["identity"] if stat == "saves" else None,
            )
            supported = len(pairs) >= 3 and sum(r[3] for r in pairs) >= 90
            c["paired_" + point] += int(supported)
            c["prior_same_clubs_" + point] += int(
                supported
                and any(
                    (g := archive.event(r[1], cutoff)) and clubs == {g["home_team_id"], g["away_team_id"]}
                    for r in pairs
                )
            )
    return {
        "snapshots": len(files),
        "coverage": coverage,
        "controls": _reviewed(_read(directory / "earliest-props15-soccer.gz")),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(audit(parser.parse_args().directory), indent=2, sort_keys=True))
