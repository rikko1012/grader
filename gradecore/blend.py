"""Model + market in log-odds: logit(p) = w*logit(p_model) + (1-w)*logit(p_mkt). w = the model's share.

No market -> the model as it is (w = 1). Width = the overround (devig.width). WIDTH_TOWARD = None: a wide market moves nothing.
"market" (lean on the book more as it gets wider, brief 3.1) and "model" (trust it less, brief section 2) were both guesses, and
neither can be scored on past results: all 8,823 saved NBA / NFL rows with a book chance have an empty width, and the saved price
log pairs both sides of one book once (2026-12-22, cs2_scout_ops/logs/ungate_1222/blend_width.txt). No shown chance ever used it.

Weights come from a table {"<sport>|<market>": w} built by fit_weight on settled forecasts, from the first settled leg: the model
alone (w = 1) is worth SHRINK_N legs. A pair with no fitted weight gets DEFAULT_WEIGHT = 1.
"""
import math

import numpy as np

EPS = 1e-6
SHRINK_N = 100          # legs the model on its own is worth when a weight is fitted
DEFAULT_WEIGHT = 1.0
WIDTH_TOWARD = None     # None | "market" | "model"
WIDTH_CALM, WIDTH_FULL = 0.05, 0.15     # for "market" / "model": no shift up to a 5% margin, the whole shift at 15%


def logit(p):
    p = min(max(float(p), EPS), 1.0 - EPS)
    return math.log(p / (1.0 - p))


def expit(x):
    return 1.0 / (1.0 + math.exp(-x))


def effective_weight(w, width=None):
    """The model's share after the width shift. No width known = no shift."""
    if width is None or WIDTH_TOWARD is None:
        return w
    t = min(max((float(width) - WIDTH_CALM) / (WIDTH_FULL - WIDTH_CALM), 0.0), 1.0)
    if WIDTH_TOWARD == "market":
        return w * (1.0 - t)
    if WIDTH_TOWARD == "model":
        return w + (1.0 - w) * t
    raise ValueError(f"WIDTH_TOWARD must be None, market or model, not {WIDTH_TOWARD!r}")


def blend(p_model, p_mkt=None, w=DEFAULT_WEIGHT, width=None):
    if not 0.0 <= w <= 1.0:
        raise ValueError("w must be between 0 and 1")
    if p_mkt is None:
        return float(p_model)
    e = effective_weight(w, width)
    return expit(e * logit(p_model) + (1.0 - e) * logit(p_mkt))


def weight(table, sport, market):
    return float((table or {}).get(f"{sport}|{market}", DEFAULT_WEIGHT))


def _logits(p):
    c = np.clip(np.asarray(p, float), EPS, 1 - EPS)
    return np.log(c / (1 - c))


def fit_weight(p_model, p_mkt, y, grid=101, prior=SHRINK_N):
    """The w on an even grid with the lowest log loss, where `prior` further legs won exactly as often as the model said (they
    pull toward w = 1). None only with no leg at all. y is 1 win / 0 loss: drop pushes and voids first, any other value raises."""
    lm, lk, y = _logits(p_model), _logits(p_mkt), np.asarray(y, float)
    if not (len(lm) == len(lk) == len(y)):
        raise ValueError("p_model, p_mkt and y must be the same length")
    if not np.all((y == 0) | (y == 1)):
        raise ValueError("y must be 0 or 1: drop pushes and voids before fitting")
    if not len(y):
        return None
    k = prior / len(y)
    y = (y + k / (1.0 + np.exp(-lm))) / (1 + k)
    ws = np.linspace(0.0, 1.0, grid)
    p = np.clip(1.0 / (1.0 + np.exp(-(ws[:, None] * lm + (1 - ws[:, None]) * lk))), EPS, 1 - EPS)
    loss = -(y * np.log(p) + (1 - y) * np.log(1 - p)).mean(axis=1)
    return float(ws[int(np.argmin(loss))])
