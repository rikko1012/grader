"""The hockey board as it would ship (sports/new_sports/nhl_projection.py of claude/proj-nhl-1227), run over the test weeks of study_nhl_plays_1227.py.
RULES COMMITTED BEFORE THE FIRST RESULT (Dec 27 2026). The log gets sums and errors only.

Why      the study's form rates the teams anew every day. Live that means extra reads or numbers that grow old, so what would ship knows no
         opponent: first-period shots lose their opponent factor (fitted ^.5), the first goal takes 6.2 goals a game for everyone.
Same     test games Nov 15 - Dec 26 2026, history-p1, own share (K and rates from targets before Nov 15), intervals, REGULAR, lines. No setting is
         fitted here; the weeks have been looked at once with the richer form, so this can only confirm or stop it, not improve it.
Listed   first goal: the 22 skaters of a game with the highest chance stand for the listed ones (Dec 27: 18 to 24 a game).
Attach   each part by itself, only if this very code passes the study's rules (1) - (4) again. If not, it is not attached.
Speed    seconds and rows of the busiest day are printed too.
"""
import collections
import sys
import tracemalloc
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import study_nhl_plays_1227 as st  # noqa: E402
from sports.new_sports import nhl_ship as ship  # noqa: E402  (nhl_projection.py of claude/proj-nhl-1227 under this name)

KEY = {"first_goal_scorer": ("full_game", "first_goal_scorer"), "shots_1p": ("first_period", "shots_on_goal")}


def box(r):
    return {"event_id": r["event"], "player_id": r["player"], "scope": "full_game", "start": r["iso"],
            "context": {"role": "skater", "completed": True, "position": {"W": "L"}.get(r["pos"], r["pos"])}, "stats": {k: r["s"][k] for k in ("minutes", "goals")}}


class NoRatings:
    def day(self, start):
        return None


def build(ts, k, lines):
    """Rows of one day through add() and put(). -> packets in the order of (target, line)"""
    board, rows = ship.Board("2026-12-27T00:00:00+00:00"), []
    for t in ts:
        proof = {"player_id": t["player"], "event_id": t["event"], "source_start": t["iso"]}
        values = [{"event_id": p["event"], "value": p["s"][k]} for p in t["seen"] if p["s"].get(k) is not None]
        for line in lines:
            row = {"offer": {"scope": KEY[k][0], "stat": KEY[k][1], "variant": "standard", "line": line}, "link": {"player_id": t["player"], "event_id": t["event"]},
                   "research_log": {"player_id": t["player"], "event_id": t["event"], "scope": KEY[k][0], "stat": KEY[k][1]}}
            board.add(row, proof, lambda _: [box(p) for p in t["seen"]], values)
            rows.append(row)
    board.put(10 ** 9)
    return [r.get(ship.FIELD) for r in rows], board.spent


def main(path, split_path):
    rows = st.load(path, split_path)
    start = {(r["event"], r["player"]): r["iso"] for r in rows}
    T = st.targets(rows, NoRatings(), st.FIT_FROM, list(KEY))
    for k in KEY:
        for t in T[k]:
            t["iso"] = start[t["event"], t["player"]]
        E = [t for t in T[k] if t["start"] < st.TEST and t["p1"] >= st.REGULAR[k]]
        K, rates = st.group_rates(E, k)
        late = [t for t in T[k] if st.TEST <= t["start"] < st.END]
        lines = [.5, 1.5] if k == "shots_1p" else [.5]
        days, said, sec = collections.defaultdict(list), {}, []
        for t in late:
            days[t["start"]].append(t)
        for ts in days.values():
            got, s = build(ts, k, lines)
            if k == "first_goal_scorer":                    # who would be listed, then the game with only those
                game = collections.defaultdict(list)
                for t, p in zip(ts, got):
                    if p:
                        game[t["event"]].append((p["p_over"], t["player"], t))
                ts = [t for g in game.values() for *_, t in sorted(g, key=lambda x: x[:2], reverse=True)[:22]]
                got, s = build(ts, k, lines)
            sec.append((s, len(got)))
            for i, t in enumerate(ts):
                said[t["event"], t["player"]] = got[i * len(lines):(i + 1) * len(lines)]
        st.say(k, "targets", len(late), "with a projection", sum(bool(v[0]) for v in said.values()), "busiest day (seconds, rows)", max(sec))
        if k == "first_goal_scorer":
            total = collections.Counter()
            for (ev, _), v in said.items():
                total[ev] += v[0]["p_over"] if v[0] else 0
            st.say("sum of a game: mean, highest", round(float(np.mean(list(total.values()))), 4), round(max(total.values()), 6))
        for name in ("regular", "all"):
            use = [t for t in late if (said.get((t["event"], t["player"])) or [None])[0] and (name == "all" or t["p1"] >= st.REGULAR[k])]
            pk = [said[t["event"], t["player"]] for t in use]
            # the expected number for the error, as in the study: the shown number is the middle game where the two lie across the line
            mid = np.array([p[0]["p_over"] if k == "first_goal_scorer" else mean(t) for t, p in zip(use, pk)])
            st.judge("SHIPPED " + name, k, use, mid, lambda j, line: pk[j][lines.index(line)]["p_over"], K, rates)
            if k == "shots_1p":
                shown = np.array([p[0]["projection"] for p in pk])
                y, p1 = np.array([t["y"] for t in use], float), np.array([t["p1"] for t in use])
                st.say("SHIPPED", name, "the number shown at 0.5: squared error minus today's", st.boot([t["event"] for t in use], (shown - y) ** 2 - (p1 - y) ** 2),
                       "absolute", st.boot([t["event"] for t in use], np.abs(shown - y) - np.abs(p1 - y)))
    tracemalloc.start()
    build(max(days.values(), key=len), k, lines)
    st.say("peak MB of the busiest day", round(tracemalloc.get_traced_memory()[1] / 2 ** 20, 1))


def mean(t):
    seen = [p["s"] for p in t["seen"]]
    return ship.events([(s["minutes"], s["shots_1p"]) for s in seen if s.get("shots_1p") is not None], ship.minutes([s["minutes"] for s in seen], t["pos"]), ship.SHOTS[t["pos"]])


if __name__ == "__main__":
    main(*sys.argv[1:3])
