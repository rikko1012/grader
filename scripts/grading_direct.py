"""PG08. Price comparison from private direct=1 JSONL pages, with PG04 controls unchanged."""

from dataclasses import asdict, replace
from pathlib import Path
import argparse
import gzip
import hashlib
import json

from gradecore.market_input import reference
from gradecore.paired_trials import replay
from . import grading_history as previous

VERSION = "pg08-direct-1"


def _read(stream):
    expected = None
    sport = None
    last = None
    seen = False
    for line in stream:
        page = json.loads(line)
        if (
            page.get("schema") != previous.SCHEMA
            or page.get("price_proof") != "direct-1"
            or page.get("league") not in ("nba", "nfl")
            or page.get("band") != "all"
        ):
            raise ValueError("not an unfiltered direct proof page")
        if seen and (sport != page["league"] or expected is None or expected != page["before"]):
            raise ValueError("incomplete page chain")
        seen = True
        sport = page["league"]
        expected = page["next_before"]
        ceiling = page["before"] or page["upper_rowid"] + 1
        if expected is not None and not 0 < expected < ceiling:
            raise ValueError("no page progress")
        if sum(page["counts"].values()) != page["scanned"]:
            raise ValueError("incomplete scan")
        for r in page["rows"]:
            if (
                r["league"] != sport
                or not (expected or 1) <= r["seq"] < ceiling
                or (last is not None and last <= r["seq"])
            ):
                raise ValueError("out of order")
            if not r.get("reason") and "direct" not in r:
                raise ValueError("missing price proof field")
            last = r["seq"]
            yield r
    if not seen:
        raise ValueError("empty file")


def _sources(r):
    bundle = r.get("direct")
    if not isinstance(bundle, dict):
        raise ValueError("missing direct receipt")
    sources = bundle.get("sources")
    if bundle.get("state") not in {"stored", "missing_constituent"}:
        if sources != []:
            raise ValueError("invalid direct receipt")
        return []
    if not isinstance(sources, list) or not (1 <= len(sources) <= 2):
        raise ValueError("invalid direct input count")
    books, ids = set(), set()
    for s in sources:
        name, key = s["source"], s["id"]
        if (
            name not in ("fanduel", "betrivers")
            or name in books
            or not isinstance(key, str)
            or not key.strip()
            or key in ids
            or key == r["revision"]
        ):
            raise ValueError("invalid direct source identity")
        books.add(name)
        ids.add(key)
    if bundle["state"] == "missing_constituent" and all(s.get("quote") for s in sources):
        raise ValueError("conflicting receipt")
    return sources


def compare(rows, exact=False):
    # Freeze the control population first. Missing prices must never select
    # an older or less favorable control for a given player.
    selected, counts = previous.select(rows, exact=exact)
    values, outcomes = {}, {}
    for token, (o, r) in selected.items():
        ref = reference(r["offer"], _sources(r), o.at, o.start)
        candidate = replace(o, market=ref)
        counts["direct_" + (ref.reason or "matched")] += 1
        counts["bundle_" + r["direct"]["state"]] += 1
        for cause, n in ref.drops:
            counts["drop_" + cause] += n
        for family, *_ in ref.prices:
            counts["valid_" + family] += 1
        values[token] = candidate
        result, state = previous._outcome(candidate, r)
        counts["result_" + state] += 1
        if result:
            outcomes[token] = result

    def output():
        for o, p in replay(values.values(), outcomes.values()):
            r = selected[o.token][1]
            result = outcomes.get(o.token)
            yield dict(
                version=VERSION,
                exact=exact,
                cohort=asdict(o.cohort),
                key=o.key,
                event=o.event,
                start=o.start,
                at=o.at,
                player=o.player,
                line=o.line,
                control=o.control,
                independent=o.independent,
                revision=r["revision"],
                reference=asdict(o.market),
                price_reason=o.market.reason,
                models={k: asdict(v) for k, v in p.items()},
                actual=result.actual if result else None,
                settled=result.known if result else None,
                evidence=r["settlement_id"],
                entry_roi=None,
                release_allowed=False,
            )

    return counts, output()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pages", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("--exact", action="store_true")
    args = p.parse_args()
    opener = gzip.open if args.pages.suffix == ".gz" else open
    with opener(args.pages, "rt", encoding="utf-8") as stream:
        counts, rows = compare(_read(stream), args.exact)
    with gzip.open(args.destination, "xt", encoding="utf-8") as output:
        for row in rows:
            output.write(json.dumps(row, allow_nan=False) + "\n")
    with args.pages.open("rb") as stream:
        digest = hashlib.sha256()
        for part in iter(lambda: stream.read(2**20), b""):
            digest.update(part)
    print(json.dumps(dict(hash=digest.hexdigest(), version=VERSION, counts=counts, release_allowed=False)))


if __name__ == "__main__":
    main()
