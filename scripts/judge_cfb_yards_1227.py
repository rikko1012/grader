"""cfb-yards-1 against real settled lines, on this computer only. RULES COMMITTED BEFORE ANY RESULT (Dec 27 2026).

    python scripts/judge_cfb_yards_1227.py <history.db> <fit.json> <ap-reconciled.json> <periods/cfb.json.gz>

Needs the preserved college history (the owner decides whether it may be on this computer) and the numbers the two studies fitted on games before
Nov 1. Lines: Dec 13-19 (period study PG-09) and Dec 23-25 (member boards), full game, both sides offered at the standard payout, stats of
cfb_yards.PARTS, settled. One row per player, game, stat and number, however many apps offered it; a result on the line is left out.
Forecast: the shipped formula on games that started 24 h or more earlier. No setting may change after this look.
Reported per stat and together, intervals by whole games: error of the new middle, of history-p1 and of the line itself; log loss of the
shown chance (pull .46) and of today's; sides won by the new side, by history-p1's side, by always Under, against break-even (54.2%).
A stat whose new log loss or error is worse than today's here with an interval above 0 is taken off again. A few hundred lines cannot prove a
profitable side; stakes stay 0U whatever this shows.
"""
import collections
import gzip
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402

from scripts import study_cfb_yards_1227 as st  # noqa: E402
from sports.new_sports import cfb_yards as cy  # noqa: E402


def lines(reconciled, periods):
    out = {}
    for r in json.load(open(reconciled, encoding="utf8")):
        if r["sport"] == "cfb" and r["period"] == "full_game" and r["stat"] in cy.PARTS and r["both"] and r["payout"] in (None, 1, 1.0) \
                and len(r["players"]) == 1 and r["actual"] is not None:
            out[str(r["event"]).split(":")[-1], str(r["players"][0]).split(":")[-1], r["stat"], r["line"]] = r["actual"]
    for x in json.load(gzip.open(periods)):
        r = x["record"]
        if x["status"] == "final" and r["scope"] == "full_game" and r["stat"] in cy.PARTS and set(r["sides"]) == {"over", "under"} \
                and all(v.get("multiplier") in (None, 1, 1.0) for v in r["sides"].values()) and len(r["players"]) == 1:
            out[r["event"].split(":")[-1], r["players"][0].split(":")[-1], r["stat"], r["line"]] = x["outcome"]
    return out


def main(history, fit, reconciled, periods):
    fit = json.load(open(fit, encoding="utf8"))
    rows = st.load(history)
    rate = st.Ratings(rows)
    have = lines(reconciled, periods)
    want = collections.defaultdict(list)
    for (ev, pl, stat, line), y in have.items():
        want[ev, pl].append((stat, line, y))
    print("lines", len(have), "games", len({k[0] for k in have}))
    got = []
    keep = [r for r in rows if (r["event"].split(":")[-1], r["player"].split(":")[-1]) in want]
    people = {r["player"] for r in keep}
    ts = st.targets([r for r in rows if r["player"] in people], rate, all_rows=rows)
    for stat, use in ts.items():
        for t in use:
            for s, line, y in want.get((t["event"].split(":")[-1], t["player"].split(":")[-1]), ()):
                if s != stat or y == line:
                    continue
                rating = lambda opp, side: t["rt"][side][1].get(opp, 1.)
                parts = {k: cy.component(k, t["parts"][k], t["who"], t["opp"], fit, rating, t["mis"]) for k in cy.PARTS[s]}
                d = cy.distribution(s, parts, fit)
                over, under, _ = cy.chances(d, line)
                p = min(.999, max(.001, over / (over + under)))
                z0 = (round(st.ge.typical(t["p1"], line, "cfb", s, ""), 2) - line) / st.ge.spread("cfb", s, max(line, .3), "")
                got.append((t["event"], s, y, line, d.middle(), t["p1"], st.PULL * math.log(p / (1 - p)), st.ge.FORM * max(-1.5, min(1.5, z0))))
    for s in ("together",) + st.STATS:
        g = [x for x in got if s in ("together", x[1])]
        if len(g) < 10:
            continue
        ev = [x[0] for x in g]
        y, line, mid, p1, new, old = (np.array([x[i] for x in g], float) for i in range(2, 8))
        won, sig = y > line, lambda z: 1 / (1 + np.exp(-z))
        ll = lambda z: -np.log(np.where(won, sig(z), 1 - sig(z)))
        show = lambda v: "%.3f [%.3f, %.3f]" % ((lambda m, i: (m, *i))(*st.boot(ev, v)))
        if s != "together":
            print(s, "error line %.2f today %.2f new %.2f" % tuple(np.abs(q - y).mean() for q in (line, p1, mid)), "| new minus today", show(np.abs(mid - y) - np.abs(p1 - y)))
        print(s, len(g), "lines", len(set(ev)), "games | log loss new minus today", show(ll(new) - ll(old)), "| won: new side", show((new > 0) == won),
              "| history-p1 side", show((p1 > line) == won), "| Under", show(~won), "| break-even .542")


if __name__ == "__main__":
    main(*sys.argv[1:])
