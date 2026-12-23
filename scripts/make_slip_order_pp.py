"""Write slip_order_pp.json: wins / settled of PrizePicks letter picks by sport, stat, period and side, up to and including one day.

  python scripts/make_slip_order_pp.py <picks.pkl> <last day, YYYY-MM-DD> [out.json]

picks.pkl: a pandas frame of settled picks with one row per day x app x prop, Grader's side at the last line and the letter as the live rules give
it (columns app, sport, stat, per, side, day, letter, letter_ok, calc, res; the study's cs2_scout_ops/logs/slips_models_1222/check/pool_checked.pkl).
Nothing refreshes the file by itself: run this on a newer frame, then commit the file."""
import json
import sys
from pathlib import Path

SPORTS = ("cs2", "nba", "nfl", "soccer")            # tennis: its PrizePicks lines ended on Dec 6 and its model changed on Dec 22
LETTERS = ("A+", "A", "A-", "B+", "B", "C")


def build(frame, last_day):
    f = frame
    result = f["calc"].where(f["calc"] != "nomatch", f["res"]) if "calc" in f else f["result"]
    f = f.assign(result=result)
    f = f[(f.app == "prizepicks") & f.sport.isin(SPORTS) & f.letter_ok.astype(bool) & f.letter.isin(LETTERS) & f.result.isin(["win", "loss"])
          & (f.day <= last_day)]
    out = {}
    for (sport, stat, per, side), g in f.groupby(["sport", "stat", "per", "side"]):
        out.setdefault(sport, {}).setdefault(f"{stat}|{per}", {})[side] = [int((g.result == "win").sum()), len(g)]
    return {"version": "po-1", "first_day": str(f.day.min()), "last_day": str(f.day.max()), "prior": 30, "centre": 0.54, "own": 0.6, "records": out}


if __name__ == "__main__":
    import pandas as pd
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parents[1] / "slip_order_pp.json"
    doc = build(pd.read_pickle(sys.argv[1]), sys.argv[2])
    text = json.dumps(doc, indent=1)
    import re
    text = re.sub(r"\[\s+(\d+),\s+(\d+)\s+\]", r"[\1, \2]", text)
    out.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(out, doc["first_day"], doc["last_day"], {s: sum(n for m in v.values() for _w, n in m.values()) for s, v in doc["records"].items()})
