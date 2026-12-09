"""Candidate projections for proj-upgrade-1209. Pure functions of pre-match inputs only: every context row used for a scored
row r was logged (first graded) at or before r's own logged_at, on the same book, canonical match, scope and standard line
type. No outcome field is read here.

SH  team-share kills:   lam' = lam_i / sum(lam_team) * sum(line_team)       (5 teammates incl. i, same book/scope/match)
TT  team-total kills:   lam' = line_i * sum(lam_team) / sum(line_team)       (diagnostic, not promotable)
HK  HS from kills line: lam'_hs = lam_hs * (line_kills / lam_kills)          (same player/book/scope/match kills row)
blend weight w (log space): lam_w = lam * (lam' / lam) ** w
Placebos: SHp = SH with the model lambdas permuted at random among the 5 teammates (seeded per group);
          HKp = HK with (line_kills / lam_kills) taken from a random OTHER player's kills row in the same match/book/scope
                (logged <= t; seeded per row).
"""
import bisect
import random
import zlib

SEED = 20261209


def _ctx(rows):
    """Index of standard-line context rows: (match, book, prop, scope) -> {pkey: sorted [(logged_at, id, line, lam, tkey)]}"""
    idx = {}
    for r in rows:
        if r["line_type"] != "standard":
            continue
        k = (r["match"], r["book"], r["prop"], r["scope"])
        idx.setdefault(k, {}).setdefault(r["pkey"], []).append((r["logged_at"], r["id"], r["line"], r["lam"], r["tkey"]))
    for d in idx.values():
        for v in d.values():
            v.sort()
    return idx


def _latest(lst, t, rid):
    """latest context row logged at or before t (ties on time: id <= rid)."""
    i = bisect.bisect_right(lst, (t, rid, float("inf"), float("inf"), "￿"))
    return lst[i - 1] if i > 0 else None


def side_of(lam, line):
    return "More" if lam > line else "Less" if lam < line else None


def compute(rows):
    """-> {row id: {"SH": lam', "TT": lam', "SHp": lam', "HK": lam', "HKp": lam'}} (keys present only where defined)."""
    idx = _ctx(rows)
    out = {}
    for r in rows:
        if r["line_type"] != "standard":
            continue
        d = {}
        t, rid = r["logged_at"], r["id"]
        if r["prop"] == "kills":
            grp = idx.get((r["match"], r["book"], "kills", r["scope"]), {})
            mates = []
            for pk, lst in grp.items():
                x = _latest(lst, t, rid)
                if x is not None and x[4] == r["tkey"]:
                    mates.append((pk, x[2], x[3]))
            pks = {m[0] for m in mates}
            if len(mates) == 5 and r["pkey"] in pks:
                mates.sort()
                me = next(m for m in mates if m[0] == r["pkey"])
                sl, sm = sum(m[1] for m in mates), sum(m[2] for m in mates)
                if sl > 0 and sm > 0:
                    d["SH"] = r["lam"] / sm * sl
                    d["TT"] = r["line"] * sm / sl
                    rng = random.Random(SEED ^ zlib.crc32(f"{r['match']}|{r['book']}|{r['scope']}|{r['tkey']}|{rid}".encode()))
                    lams = [m[2] for m in mates]
                    rng.shuffle(lams)
                    my = lams[[m[0] for m in mates].index(r["pkey"])]
                    d["SHp"] = r["lam"] * (my / sm * sl) / me[2]   # permuted share, applied as a multiplier on own lam
        elif r["prop"] == "hs":
            grp = idx.get((r["match"], r["book"], "kills", r["scope"]), {})
            lst = grp.get(r["pkey"])
            x = _latest(lst, t, rid) if lst else None
            if x is not None and x[3] > 0:
                d["HK"] = r["lam"] * x[2] / x[3]
                others = []
                for pk, l2 in sorted(grp.items()):
                    if pk == r["pkey"]:
                        continue
                    y = _latest(l2, t, rid)
                    if y is not None and y[3] > 0:
                        others.append(y[2] / y[3])
                if others:
                    rng = random.Random(SEED ^ zlib.crc32(f"hkp|{rid}".encode()))
                    d["HKp"] = r["lam"] * rng.choice(others)
        if d:
            out[rid] = d
    return out


def blend(lam, lam_c, w):
    return lam * (lam_c / lam) ** w if lam > 0 and lam_c > 0 else lam


def cand_side(r, lam_c):
    """Candidate side: the live pick, flipped only when the candidate projection is on the other side of the line from the
    live projection. Rows whose live pick disagrees with its own projection side keep the live pick."""
    s0 = side_of(r["lam"], r["line"])
    if s0 is None or s0 != r["pick"]:
        return r["pick"]
    s1 = side_of(lam_c, r["line"])
    return r["pick"] if s1 is None else s1
