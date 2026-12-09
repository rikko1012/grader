"""Loader for the proj-upgrade-1209 study (CS2 market-informed projection candidates). READ-ONLY on a frozen pick-log pull.

    import pu_data as pd_
    rows = pd_.load()               # board rows; TEST rows carry NO outcome fields (masked)
    rows = pd_.load(unmask=True)    # ONLY score.py --test may pass this, after PREREG.md is committed

Source: /admin/picks.json, paged 1,000 rows, one call at a time with /health between calls, pulled 2026-12-09
(cutoff_id 46485, all 46,485 rows). File C:/Users/tikic/cs2_scout_ops/data/picks_1209_cut46485.jsonl.gz, sha256 RAW_SHA.
Every picks row is the FIRST published grade of its line (later regrades go to the forecasts table, not here).
"""
import gzip
import hashlib
import json
import re
from datetime import datetime, timezone

RAW = "C:/Users/tikic/cs2_scout_ops/data/picks_1209_cut46485.jsonl.gz"
RAW_SHA = "fb9273ce5051504738e0683b87a634115a0722206faf8474882559ffdd33ac10"
BOOKS = ("prizepicks", "underdog")
HIDDEN_BO3_FROM = "2026-10-28T17:32:15"          # results_stated.HIDDEN_BO3_FROM
FIT_FROM = "2026-10-20T00:00:00+00:00"           # cm-2 live for kills Maps 1-2
TEST_FROM = "2026-11-22T00:00:00+00:00"          # TEST = canonical match start on/after this
OUTCOME = ("actual", "actual_maps", "hit", "result", "settled_at", "closing_line", "clv", "is_push", "won")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def _j(x, d=None):
    if isinstance(x, (dict, list)):
        return x
    if isinstance(x, str) and x:
        try:
            return json.loads(x)
        except ValueError:
            return d
    return d


def ts(s):
    s = str(s).replace("Z", "+00:00").replace(" ", "T")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def raw():
    if _sha(RAW) != RAW_SHA:
        raise RuntimeError("pull file differs from the frozen pull")
    out = []
    with gzip.open(RAW, "rt", encoding="utf-8") as f:
        for ln in f:
            out.append(json.loads(ln))
    out.sort(key=lambda r: r["id"])
    return out


def _live_source(fa):
    sh = (fa or {}).get("shadow") or {}
    return str((sh.get("lm0") or {}).get("live_source") or "").split(" (")[0]


def load(unmask=False):
    """Board rows (on_board 1/2, PP/UD, test != 1, not hidden BO3.gg route, logged before own listed start, lambda present),
    any line type, any status, with canonical match + start. Outcome fields removed on TEST rows unless unmask."""
    rr = raw()
    res_of, slug_ids = {}, {}
    for r in rr:
        res = _j(r.get("result"), {}) or {}
        res_of[r["id"]] = res
        h = res.get("hltv_match")
        if h:
            slug_ids.setdefault(r["match_slug"], set()).add(str(h))

    def canon(r):
        h = res_of[r["id"]].get("hltv_match")
        slug = r["match_slug"] or ""
        if h:
            return f"hltv:{h}"
        if slug.startswith("hltv-") and slug[5:].isdigit():
            return f"hltv:{slug[5:]}"
        ids = slug_ids.get(slug) or ()
        return f"hltv:{next(iter(ids))}" if len(ids) == 1 else f"slug:{slug}"

    seen = {}
    for r in rr:
        m = canon(r)
        t = ts(r["match_start"])
        d = seen.setdefault(m, {})
        d[t] = d.get(t, 0) + 1
    mstart = {m: sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] for m, d in seen.items()}
    out = []
    for r in rr:
        if r.get("on_board") not in (1, 2) or r.get("book") not in BOOKS or r.get("test") == 1:
            continue
        fa = _j(r.get("factors"), {}) or {}
        if _live_source(fa).endswith("-bo3") and r["logged_at"] >= HIDDEN_BO3_FROM:
            continue
        if ts(r["logged_at"]) >= ts(r["match_start"]):
            continue
        if not isinstance(r.get("lambda"), (int, float)):
            continue
        m = canon(r)
        st = iso(mstart[m])
        if st < FIT_FROM:
            continue
        res = res_of[r["id"]]
        row = {
            "id": r["id"], "logged_at": iso(ts(r["logged_at"])), "match": m, "match_start": st, "day": st[:10],
            "split": "TEST" if st >= TEST_FROM else "FIT",
            "player": r["player"], "pkey": str(r["player"] or "").strip().lower(), "player_id": r.get("player_id"),
            "team": r.get("team"), "tkey": str(r.get("team") or "").strip().lower(), "opponent": r.get("opponent"),
            "prop": r["prop"], "scope": str(r.get("scope") or "12"), "book": r["book"], "line_type": r["line_type"],
            "line": float(r["line"]), "lam": float(r["lambda"]), "pick": r["pick"], "p_more": r.get("p_more"),
            "p_pick": r.get("p_pick"), "grade": r.get("grade"), "units": float(r.get("units") or 0.0),
            "model_version": r.get("model_version"), "status": r.get("status"),
            "kpr": fa.get("kpr"), "hs_pct": fa.get("hs_pct"),
        }
        if row["split"] == "FIT" or unmask:
            act = r.get("actual")
            row["actual"] = float(act) if isinstance(act, (int, float)) else None
            row["hit"] = r.get("hit")
            row["rounds"] = res.get("rounds")
        out.append(row)
    return out


def graded(rows):
    """Scored population: standard lines, settled, numeric actual, not a push (actual != line)."""
    return [r for r in rows if r["line_type"] == "standard" and r["status"] == "settled" and r.get("actual") is not None
            and r["actual"] != r["line"] and r["pick"] in ("More", "Less")]
