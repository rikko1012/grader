"""REFERENCE ONLY (tests): board_view.signal and the rg-1 part of quote_x exactly as on origin/main a11d011d (before n4s-1 and
NBA push conditioning, Codex decision 2026-12-03 item 1). Every league outside N4_SPLIT_LEAGUES / PUSH_COND_LEAGUES and every
half line must give the same x, key for key (sports/tests/test_n4_split_push_1203.py)."""
from sports.board_view import (CONF_VERSION, GAP_CAP_PTS, GAP_PTS, SORT_PENALTY, THIN_N, WIDE_REL, lean_of)


def signal(po, pu, mu, line, mkc, l10=None, iv=None):
    """One quote's row signal -> {"ln", "pl", "e", "g", "c", "cw", "s", "n", "v"} (see above)."""
    line = float(line)
    lean = lean_of(po, pu, mu, line)
    edge = gap = None
    if mkc:
        gap = 100.0 * (po - mkc["po"])
        if lean:
            edge = 100.0 * ((po if lean == "over" else pu) - (mkc["po"] if lean == "over" else mkc["pu"]))
            if edge <= 0:                                   # N4: the market prices this side at least as high
                lean, edge = None, None
    out = {"ln": lean, "v": CONF_VERSION, "n": (mkc or {}).get("n") or 0}
    if gap is not None:
        out["g"] = round(gap, 2)
    if not lean:
        out.update(c=1, cw=["No lean"])
        return out
    pl = po if lean == "over" else pu
    out["pl"] = round(pl, 4)
    s, why = 1, []
    if pl >= 0.55 - 1e-12:
        s += 1
        why.append("Grader chance >= 55%")
    if pl >= 0.60 - 1e-12:
        s += 1
        why.append("Grader chance >= 60%")
    if edge is not None and edge >= 3 - 1e-9:
        s += 1
        why.append("edge >= 3 pts")
    if edge is not None and edge >= 6 - 1e-9:
        s += 1
        why.append("edge >= 6 pts")
    if edge is None:
        why.append("no market chance at this line")

    def cap(n, txt):
        nonlocal s
        s = min(s, n)
        why.append(f"{txt} (max {n})")
    if not l10 or l10[3] < THIN_N:
        cap(2, "thin history")
    if iv and iv[0] is not None and iv[1] is not None and (iv[1] - iv[0]) > WIDE_REL * max(abs(line), 1):
        cap(3, "wide distribution")
    if gap is not None and abs(gap) >= GAP_PTS - 1e-9:
        cap(3, "model vs market gap")
    single = mkc is not None and (mkc.get("n") or 0) < 2
    big = gap is not None and abs(gap) > GAP_CAP_PTS + 1e-9
    if single:
        cap(2, "market estimate from one source")
    if big:
        cap(2, "model vs market gap over 15 pts")
    out.update(c=s, cw=why)
    if edge is not None:
        out["e"] = round(edge, 3)
        out["s"] = round(edge - (SORT_PENALTY if (single or big) else 0.0), 3)
    return out


