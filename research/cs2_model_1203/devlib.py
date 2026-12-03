"""Shared loader + match-clustered bootstrap for the CS2 model track (2026-12-03). DEVELOPMENT ONLY data."""
import gzip, json, math
import numpy as np

DEV = "C:/Users/tikic/cs2_scout_ops/logs/model_1203/cs2/data/dev_props.jsonl.gz"
SPLIT = "2026-11-10"
R0 = 21.74132969862184          # perf-2 constant rounds per map
MAPS = {"1": 1, "12": 2, "123": 3}
SEED = 20261203


def load():
    rows = [json.loads(l) for l in gzip.open(DEV, "rt", encoding="utf-8")]
    kills = {(r["player"], r["event"], r["scope"]): r for r in rows if r["stat"] == "kills"}
    for r in rows:
        r["half"] = "early" if r["start"][:10] < SPLIT else "late"
        mp = r.get("maps_played_total")
        r["fmt2"] = r["fmt"] if r["fmt"].startswith("BO") and "offer" not in r["fmt"] else (
            "BO1" if mp == 1 else ("BO3+" if mp and mp >= 2 else r["fmt"]))
        po, pu = r.get("p_over"), r.get("p_under")
        r["pc"] = po / (po + pu) if po is not None and pu is not None and po + pu > 0 else None
        r["hit"] = None if r["outcome"] == "push" else float(r["side_model"] == r["outcome"])
        r["over"] = None if r["outcome"] == "push" else float(r["outcome"] == "over")
        tot = math.log((r["actual"] + 0.5) / (r["lam"] + 0.5))
        r["e_total"] = tot
        ra = r.get("rounds_act")
        r["e_rounds"] = math.log(ra / (R0 * MAPS[r["scope"]])) if ra else None
        r["e_rate"] = tot - r["e_rounds"] if ra else None
        if r["stat"] == "hs":
            k = kills.get((r["player"], r["event"], r["scope"]))
            if k is not None and k["src"] == r["src"]:
                r["lam_k"] = k["lam"]
                r["e_kills_part"] = math.log((k["actual"] + 0.5) / (k["lam"] + 0.5))
                r["e_hspk_part"] = tot - r["e_kills_part"]
        # roles: AWPer from the Nov 5 snapshot; entry = opening attempts / round in the top tercile of non-AWPers (cut fixed below)
        r["role"] = None
    cut = np.quantile([r["open_rate"] for r in rows if r.get("open_rate") is not None and r.get("is_awper") is False], 2 / 3)
    for r in rows:
        if r.get("is_awper") is True:
            r["role"] = "AWPer"
        elif r.get("is_awper") is False and r.get("open_rate") is not None:
            r["role"] = "entry" if r["open_rate"] >= cut else "other rifler"
        else:
            r["role"] = "unknown"
    return rows, float(cut)


class Boot:
    """Match-clustered bootstrap: draws of event counts, applied as row weights, in chunks."""

    def __init__(self, events, B=2000, seed=SEED, chunk=250):
        ev = np.asarray(events)
        self.uniq, self.idx = np.unique(ev, return_inverse=True)
        self.B, self.chunk = B, chunk
        rng = np.random.default_rng(seed)
        self.draws = [np.bincount(rng.integers(0, len(self.uniq), len(self.uniq)), minlength=len(self.uniq))
                      .astype(np.float32) for _ in range(B)]

    def weights(self):
        for s in range(0, self.B, self.chunk):
            yield np.stack(self.draws[s:s + self.chunk])[:, self.idx]

    def run(self, fn, mask=None):
        """fn(W) -> vector over draws; W rows = draws, columns = all rows. Returns point (W=1), lo, hi."""
        n = len(self.idx)
        point = float(fn(np.ones((1, n), np.float32))[0])
        vals = np.concatenate([fn(W) for W in self.weights()])
        vals = vals[np.isfinite(vals)]
        return point, float(np.quantile(vals, 0.025)), float(np.quantile(vals, 0.975))


def wmean(x, m):
    x = np.where(m, np.nan_to_num(x), 0.0); m = m.astype(np.float32)
    return lambda W: (W @ x) / np.maximum(W @ m, 1e-9)


def wdiff(x, m1, m2):
    a, b = wmean(x, m1), wmean(x, m2)
    return lambda W: a(W) - b(W)


def wslope(x, y, m):
    xm = np.where(m, np.nan_to_num(x), 0.0); ym = np.where(m, np.nan_to_num(y), 0.0); mm = m.astype(np.float32)

    def f(W):
        N, Sx, Sy = W @ mm, W @ xm, W @ ym
        Sxx, Sxy = W @ (xm * xm), W @ (xm * ym)
        return (N * Sxy - Sx * Sy) / np.maximum(N * Sxx - Sx * Sx, 1e-9)
    return f


def logit_slope(p, y, m, iters=12):
    """Calibration slope: logistic regression of y on logit(p), weighted; vectorised over draws."""
    p = np.clip(np.where(m, np.nan_to_num(p, nan=0.5), 0.5), 1e-4, 1 - 1e-4)
    x = np.log(p / (1 - p)); yy = np.where(m, np.nan_to_num(y), 0.0); mm = m.astype(np.float64)

    def f(W):
        W = W.astype(np.float64) * mm
        a = np.zeros(W.shape[0]); b = np.ones(W.shape[0])
        for _ in range(iters):
            eta = a[:, None] + b[:, None] * x[None, :]
            mu = 1 / (1 + np.exp(-eta)); v = mu * (1 - mu) * W
            g0 = (W * (yy - mu)).sum(1); g1 = (W * (yy - mu) * x).sum(1)
            h00 = v.sum(1); h01 = (v * x).sum(1); h11 = (v * x * x).sum(1)
            det = h00 * h11 - h01 * h01
            a = a + (h11 * g0 - h01 * g1) / det; b = b + (-h01 * g0 + h00 * g1) / det
        return b
    return f
