"""Offline validation of paired pregame pages. Count independent events within each version."""

from collections import defaultdict
from forecast_feedback import opportunity as op
from . import pair_forms as pf


def summarize(pages):
    group = defaultdict(list)
    head = None
    ids = set()
    n = 0
    for page in pages:
        signature = tuple(page[k] for k in ("sport", "basis", "version", "top", "last", "protocol"))
        if head is None:
            head = signature
        if (
            signature != head
            or page["basis"] != "pairs"
            or page["protocol"] != pf.DIGEST
            or page["release"] is not False
        ):
            raise ValueError("mixed studies")
        for row in page["rows"]:
            r = row["record"]
            q = r["quote"]
            f = r["forecast"]
            model = f["model"]
            actual = row["result"]
            n += 1
            if (
                row["id"] != n
                or row["key"] in ids
                or op.digest(r) != row["digest"]
                or pf.identity(q, model) != row["key"]
                or r["protocol"] != pf.DIGEST
                or r["production"] is not True
                or q["sport"] != head[0]
                or not max(op.ts(pf.REG), op.ts(q["seen"]), op.ts(q["history_at"]))
                <= op.ts(r["issued"])
                <= op.ts(r["sealed"])
                < pf.deadline(q)
            ):
                raise ValueError("invalid identity or clock")
            ids.add(row["key"])
            if model == pf.MODEL:
                rebuilt = pf.predict(q, r["samples"], op.ts(r["issued"]))
                if not rebuilt or op.digest(rebuilt) != op.digest(f):
                    raise ValueError("could not reproduce")
            if actual["state"] == "observed" and not (
                len(actual["parts"]) == 2
                and all(op.number(v) for v in actual["parts"])
                and actual["actual"] == sum(actual["parts"])
                and op.ts(actual["known"]) > op.ts(q["start"])
            ):
                raise ValueError("unmatched final")
            group[(model, q["sport"], q["stat"], q["period"], q["platform"])].append((q, f, actual))
    if not head or n != head[3]:
        raise ValueError("missing rows")
    stats = []
    for key, rows in sorted(group.items()):
        for method in ("form", "opponent"):
            eligible = [(q, f, a) for q, f, a in rows if method == "form" or f["opponent"] is not None]
            sample = [(q, f, a["actual"]) for q, f, a in eligible if a["state"] == "observed"]
            item = dict(zip(("model", "sport", "stat", "period", "book"), key))
            item.update(
                method=method,
                rows=len(rows),
                eligible=len(eligible),
                observed=len(sample),
                events=len({q["event"] for q, _, _ in sample}),
            )
            if sample:
                for term in dict.fromkeys(("line", "form", method)):
                    errors = [
                        (
                            q["line"]
                            if term == "line"
                            else f["display"]["total"]
                            if term == "form"
                            else f["opponent"]
                        )
                        - v
                        for q, f, v in sample
                    ]
                    item[term + "_mae"] = sum(map(abs, errors)) / len(errors)
                    item[term + "_bias"] = sum(errors) / len(errors)
            stats.append(item)
    return stats
