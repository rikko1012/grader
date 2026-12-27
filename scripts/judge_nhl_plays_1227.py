"""Settled hockey lines against scripts/study_nhl_plays_1227.py, on the owner's PC only. RULES COMMITTED BEFORE THE FIRST RESULT (Dec 27 2026).

    python scripts/judge_nhl_plays_1227.py <history_nhl.db> <fitted.json> <periods/nhl.json.gz>

Lines    first stored offer of a player, stat, app and line of a game, status final: ice time, plus/minus, first goal (Dec 13 - 21). Power-play
         points and faceoffs won need the split store, which is not on this PC: not proven against lines.
Before   the skater's games that started 6 h or more before that offer was read; ratings from games 12 h or more before the UTC day of the game.
Numbers  the "FITTED" object of the study's log (settings from games before Nov 15), history-p1 as stored with the offer.
First    ice time, plus/minus: error against history-p1's; sides right against always Under, history-p1's side and break-even (53.45%, a
goal     standard Underdog pick in two); both with 95% intervals over whole games. With payouts (Underdog): the side with the higher
         chance x payout, its mean return against always Under's return, 1.0x paying 1.871 for 1.
         First goal: Over only. Log loss against the player's own record drawn to the group's rate; mean return of the lines whose chance x
         payout is above break-even, and of all lines.
Attach   needs the study's gates AND, where lines were offered both ways, more sides right than always Under here (difference above 0) and no
         lower return than always Under. The interval is reported; a few games cannot prove more.
"""
import collections
import datetime as D
import gzip
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import study_nhl_plays_1227 as st  # noqa: E402
from sports.new_sports import nhl_plays as np_  # noqa: E402

PAY = 3.5 ** .5


def main(db, fitted, lines):
    st.base.LEVEL = (.025, .975)
    doc = json.loads(Path(fitted).read_text(encoding="utf-8"))
    fit, rates = doc["fit"], doc["rates"]
    rows = st.load(db)
    rate, by = st.Ratings(rows), collections.defaultdict(list)
    for r in rows:
        by[r["player"]].append(r)
    first = {}
    for x in json.load(gzip.open(lines)):
        r = x["record"]
        if x["status"] == "final" and r["stat"] in ("minutes", "plus_minus", "first_goal_scorer") and len(r["players"]) == 1:
            k = r["event"], r["players"][0], r["stat"], r["platform"], r["line"]
            if k not in first or r["as_of"] < first[k]["record"]["as_of"]:
                first[k] = x
    got, missed = collections.defaultdict(list), collections.Counter()
    for (ev, pl, stat, app, line), x in first.items():
        now = [r for r in by[pl] if r["event"] == ev]
        seen = [r for r in reversed(by[pl]) if r["start"] <= st.at(x["record"]["as_of"]) - D.timedelta(hours=6)][:40]
        p1 = (x["record"]["predictions"].get("p1") or {}).get("projection")
        if not now or len(seen) < 5 or p1 is None:
            missed[stat, "no box" if not now else "history"] += 1
            continue
        r = now[0]
        t = {"event": ev, "player": pl, "pos": r["pos"], "team": r["team"], "opp": r["opp"], "seen": seen, "rt": rate.day(r["start"]), "app": app,
             "line": line, "y": x["outcome"], "p1": p1, "pay": {s: (v or {}).get("multiplier") for s, v in x["record"]["sides"].items()}}
        t["toi"] = st.shape(t, rates["minutes"], fit["minutes"])
        got[stat].append(t)
    print("without a forecast", dict(missed))
    for stat, ts in got.items():
        if stat == "first_goal_scorer":
            game = collections.defaultdict(dict)
            for t in ts:
                game[t["event"]][t["player"]] = np_.events(st.pairs(t, "goals"), t["toi"], rates["goals"][t["pos"]], fit["goals"], t["rt"]["goals"][1].get(t["opp"], 1.))
            for t in ts:
                t["mid"] = t["over"] = np_.first_goal(game[t["event"]], st.game_goals(t), fit["first"])[t["player"]]
        for t in ts:
            if stat == "minutes":
                t["mid"], t["over"] = t["toi"], np_.normal_over(t["toi"], fit["minutes"]["sd"], t["line"])
            elif stat == "plus_minus":
                a, b = np_.plus_minus(st.pairs(t, stat), t["toi"], st.strength(t), fit[stat])
                t["mid"], t["over"] = a - b, np_.difference_over(a, b, t["line"])
        ts = [t for t in ts if t["y"] != t["line"]]
        ev, won = [t["event"] for t in ts], np.array([t["y"] > t["line"] for t in ts])
        a = lambda k: np.array([t[k] for t in ts], float)
        print("==", stat, "lines", len(ts), "games", len(set(ev)), collections.Counter(t["app"] for t in ts), "Under won", round(float((~won).mean()), 3))
        power = 1 if stat == "minutes" else 2
        print("  error today", round(float((np.abs(a("p1") - a("y")) ** power).mean()), 4), "minus history-p1's", st.boot(ev, np.abs(a("mid") - a("y")) ** power - np.abs(a("p1") - a("y")) ** power))
        over = np.clip(a("over"), .001, .999)
        print("  said", round(float(over.mean()), 4), "came true", round(float(won.mean()), 4))
        rec = []
        for t in ts:
            v = [p["s"]["goals" if stat == "first_goal_scorer" else stat] for p in t["seen"][:20]]
            rec.append((sum(x > t["line"] for x in v) + 16 * float(won.mean())) / (len(v) + 16) if stat != "first_goal_scorer" else float(won.mean()))
        ll = lambda p: -np.log(np.where(won, p, 1 - p))
        print("  log loss", round(float(ll(over).mean()), 4), "minus", "the group's own rate, known only afterwards" if stat == "first_goal_scorer" else "own record", st.boot(ev, ll(over) - ll(np.clip(rec, .001, .999))))
        if stat != "first_goal_scorer":
            right, under, old = ((over > .5) == won) * 1., (~won) * 1., ((a("p1") > a("line")) == won) * 1.
            print("  sides right", round(right.mean(), 4), "always Under", round(under.mean(), 4), "history-p1", round(old.mean(), 4), "break-even .5345 | minus always Under", st.boot(ev, right - under),
                  "| minus history-p1", st.boot(ev, right - old), "| Over picked", round(float((over > .5).mean()), 3))
        u = [i for i, t in enumerate(ts) if t["app"] == "underdog" and t["pay"].get("over") and (stat == "first_goal_scorer" or t["pay"].get("under"))]
        if u:
            e, back = [ev[i] for i in u], lambda i, side: ts[i]["pay"][side] * PAY * (won[i] == (side == "over")) - 1
            if stat == "first_goal_scorer":
                print("  return of all", len(u), st.boot(e, [back(i, "over") for i in u]))
                pick = [i for i in u if over[i] * ts[i]["pay"]["over"] * PAY > 1]
                print("  return of picks worth it", len(pick), st.boot([ev[i] for i in pick], [back(i, "over") for i in pick]) if pick else "-")
            else:
                best = [max(("over", "under"), key=lambda s: (over[i] if s == "over" else 1 - over[i]) * ts[i]["pay"][s]) for i in u]
                m, n = np.array([back(i, s) for i, s in zip(u, best)]), np.array([back(i, "under") for i in u])
                print("  Underdog lines", len(u), "return of the model's side", st.boot(e, m), "always Under", st.boot(e, n), "difference", st.boot(e, m - n))


if __name__ == "__main__":
    main(*sys.argv[1:4])
