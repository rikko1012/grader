"""Build private-data-free, frozen PG04F controls. Operator use only.

python -m scripts.fit_pregame_calibration CORPUS OUTFILE
Reads the two historical cohort files identified in the registration receipt.
Never reads the live ledger. The web and learning services don't train this fit.
"""
import datetime as dt
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from gradecore import paired_trials as pt

CUTOFF = 1797120000  # Dec 13 00:00 UTC
VERSION = "expansion-count-predictive-v1.1"
PROTOCOL = "2fdf6786a8c9f269911ab8773bae26258c5d2c32f3848996e1e3ce060c2601aa"
CORPUS = {
    "tennis": "152003504cf7a5b7bfe005abdc0984293e16406b4fb1ad6f1a892d464eb3d358",
    "soccer": "e3305524c712089b028c172af27e789f016991324501004fc4265ac0ebac3e34",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def coefficient(rows):
    import numpy as np

    events = len({r["event"] for r in rows})
    meta = {"n": len(rows), "events": events}
    if len(rows) < 60 or events < 15:
        return dict(meta, reason="warmup")
    z = pt.logit([d["p"] for d in rows])
    y = np.array([float(d["outcome"] == "over") for d in rows])
    cal = pt._offset_fit(z[:, None], y, z)
    if cal is None:
        return dict(meta, reason="no_convergence")
    # The logistic offset is affine in the original logit. Store just two
    # numbers, then prove equivalence for every training point.
    anchor = np.array([0., 1.])
    a, b = pt.logit(cal(anchor[:, None], anchor))
    slope = b - a
    if not np.allclose(pt.logistic(a + z * slope), cal(z[:, None], z), rtol=0., atol=1e-12):
        raise ValueError("coefficient reconstruction")
    return dict(meta, intercept=round(float(a), 14), slope=round(float(slope), 14))


def train(source, sport):
    seen, groups, counts = set(), defaultdict(list), Counter()
    for row in source:
        if row["s"] != sport or row["id"] in seen:
            raise ValueError("bad population or duplicated id")
        seen.add(row["id"])
        if row["v"] != VERSION:
            counts["other_model"] += 1
            continue
        if row["outcome"] not in ("over", "under"):
            counts["undecided"] += 1
            continue
        if not row["settled"] or not (0 < row["at"] < row["t"] <= row["settled"] < CUTOFF):
            counts["timing"] += 1
            continue
        if (row["variant"] != "unknown" or row.get("art") or row["route"] != VERSION
                or row.get("basis") or row["evidence"] != "offer_id_historical_review"):
            raise ValueError("unplanned input cohort")
        if not (pt.probability(row["p"]) and row["event"] and row["player"] and row["actual"] is not None
                and (row["actual"] != row["line"]) and (row["actual"] > row["line"]) == (row["outcome"] == "over")):
            raise ValueError("unverified outcome")
        key = "|".join((sport, row["stat"], row["period"], row["app"], row.get("settlement") or "unknown"))
        groups[key].append(row)
        counts["train"] += 1
    return {"counts": dict(counts), "rows": len(seen), "fits": {k: coefficient(v) for k, v in sorted(groups.items())}}


def build(source):
    reg = json.loads((source / "PG04F-protocol.receipt.json").read_bytes())
    if reg["spec"] != PROTOCOL or reg["corpus"] != CORPUS:
        raise ValueError("registration mismatch")
    if dt.datetime.fromisoformat(reg["registered"]).timestamp() >= CUTOFF + 86400:
        raise ValueError("late registration")
    article = dict(format="pg04f-1", version=VERSION, registration=reg, train_before=CUTOFF,
                   solver=digest(Path(pt.__file__)), eligible_for_release=False)
    for s, frozen in CORPUS.items():
        path = source / ("cohort-" + s + ".gz")
        if digest(path) != frozen:
            raise ValueError("corpus changed")
        with gzip.open(path, "rt", encoding="utf8") as stream:
            article[s] = train((json.loads(x) for x in stream), s)
    return article


if __name__ == "__main__":
    import sys

    frozen = build(Path(sys.argv[1]))
    encoded = json.dumps(frozen, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
    dest = Path(sys.argv[2])
    with dest.open("xb") as f:
        f.write(encoded.encode())
    print(digest(dest), {s: frozen[s]["counts"] for s in CORPUS})
