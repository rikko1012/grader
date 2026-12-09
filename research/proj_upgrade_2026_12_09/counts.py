"""Counts only (no outcome is read): population size, coverage and side flips per candidate, FIT and TEST. Run before the
freeze to size the test; loads with masking (TEST outcomes absent)."""
import sys
from collections import Counter

sys.dont_write_bytecode = True
import pu_data as P  # noqa: E402
import cands as C  # noqa: E402

rows = P.load()
cand = C.compute(rows)
scored = [r for r in rows if r["line_type"] == "standard" and r["status"] == "settled" and r["pick"] in ("More", "Less")]
print("loaded board rows", len(rows), "standard settled", len(scored))
for sp in ("FIT", "TEST"):
    s = [r for r in scored if r["split"] == sp]
    print(f"\n== {sp}: rows {len(s)}, matches {len({r['match'] for r in s})}, days {min(r['day'] for r in s)}..{max(r['day'] for r in s)}")
    print("  by prop/scope", sorted(Counter((r['prop'], r['scope']) for r in s).items()))
    print("  by book", sorted(Counter(r['book'] for r in s).items()))
    print("  pick == sign(lam-line):", sum(C.side_of(r['lam'], r['line']) == r['pick'] for r in s), "of", len(s))
    print("  live Over share %.1f" % (100 * sum(r['pick'] == 'More' for r in s) / len(s)))
    for key, prop in (("SH", "kills"), ("TT", "kills"), ("SHp", "kills"), ("HK", "hs"), ("HKp", "hs")):
        base = [r for r in s if r["prop"] == prop]
        cov = [r for r in base if key in cand.get(r["id"], {})]
        for w in (0.5, 1.0):
            fl = [r for r in cov if C.cand_side(r, C.blend(r["lam"], cand[r["id"]][key], w)) != r["pick"]]
            fo = sum(1 for r in fl if r["pick"] == "Less")
            print(f"  {key:4s} w={w}: {prop} rows {len(base)}, covered {len(cov)} ({100*len(cov)/max(1,len(base)):.0f}%),"
                  f" matches {len({r['match'] for r in cov})}, flips {len(fl)} (to Over {fo}, to Under {len(fl)-fo}),"
                  f" staked flips {sum(1 for r in fl if r['units'] > 0)}")
