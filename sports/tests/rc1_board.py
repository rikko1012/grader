"""rc-1 golden board: the cf-1 golden NFL subset (sports/tests/fixtures/cf1_golden_a11d011d.json) plus six synthetic NFL
markets shaped like the owner's Dec 3 screenshot rows (ids / chances / projections made up, no real player), so the
served pipeline (sports/tests/cf1_golden_pipeline.py) has quotes on every side of the rc-1 threshold:

  rc_under_a     rush_att 2.5 Under 0.9965 (proj 0.67), PrizePicks + Underdog       -> rc-1 Lean when on
  rc_under_rec   rec 1.5 Under 0.955 (proj 0.52), PrizePicks                         -> rc-1 Lean when on
  rc_over        rush_att 5.5 Over 0.9657 (proj 13.6), Underdog                      -> rc-1 Lean when on (Over side)
  rc_book        rush_att 3.5 Under 0.986 on BetRivers, market 0.55 on that side     -> cap-3 passes, rc-1 Lean when on
  ctl_089        rec 3.5 Under 0.89 (proj 2.2), PrizePicks                           -> never touched (below RC_T)
  ctl_certain    rec 4.5 Under 0.9995 (proj 1.2), PrizePicks                         -> sg-2 'certain' hold, never touched
Used by the main-side golden generator too, so it reads only the fixture file."""
import json
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures" / "cf1_golden_a11d011d.json"
EV = "nfl:espn:401873104"
SYN = (  # name, stat, line, platform, po, pu, mu, iv, decimal prices or None, market at this offer or None
    ("rc_under_a", "rush_att", 2.5, "prizepicks", 0.0035, 0.9965, 0.67, [0, 2], None, None),
    ("rc_under_a", "rush_att", 2.5, "underdog", 0.0035, 0.9965, 0.67, [0, 2], None, None),
    ("rc_under_rec", "rec", 1.5, "prizepicks", 0.045, 0.955, 0.52, [0, 2], None, None),
    ("rc_over", "rush_att", 5.5, "underdog", 0.9657, 0.0343, 13.6, [7, 20], None, None),
    ("rc_book", "rush_att", 3.5, "betrivers", 0.014, 0.986, 1.18, [0, 3], [2.05, 1.80],
     {"n": 2, "po": 0.45, "pp": 0.0, "pu": 0.55, "used": ["bovada", "fanduel"]}),
    ("ctl_089", "rec", 3.5, "prizepicks", 0.11, 0.89, 2.2, [0, 4], None, None),
    ("ctl_certain", "rec", 4.5, "prizepicks", 0.0005, 0.9995, 1.2, [0, 2], None, None),
)


def board():
    """-> the NFL board dict (a fresh copy): the golden subset's markets + the synthetic ones."""
    b = json.loads(FIX.read_text(encoding="utf-8"))["boards"]["nfl"]
    by_key = {}
    for i, (name, stat, line, plat, po, pu, mu, iv, dec, mkt) in enumerate(SYN):
        pid = "nfl:player:espn:99" + "".join(str(ord(c) % 10) for c in name)
        fid = f"fc-rc1{i:02d}" + "0" * 15
        rid = f"offer:{plat}:rc1:{name}:{i}"
        b["fc"][fid] = {"at": "2026-12-02T12:00:00Z", "iv": iv, "k": "scout", "ln": line, "m": "sm-1", "md": round(mu),
                        "mu": mu, "po": po, "pp": 0.0, "pu": pu, "ro": 1, "rv": None, "vs": "unvalidated"}
        q = {"f": fid, "g": 1, "l": line, "o": [1, 1], "p": plat, "r": rid, "sc": 1, "su": "2026-12-02T11:00:00Z",
             "t": "2026-12-02T15:00:00Z", "v": "standard"}
        if dec:
            q["d"] = dec
        key = f"{EV}|{pid}|{stat}|full_game"
        m = by_key.get(key)
        if m is None:
            m = by_key[key] = {"alt": 0, "cap": "supported", "e": EV, "hid": None, "k": key, "kn": [], "kr": 0,
                               "mk": {"at": {}, "c": None, "hp": plat, "l": line}, "n": "P", "pid": pid, "pos": "RB",
                               "pr": 1, "promo": 0, "q": [], "ro": "RB", "sc": 1, "st": stat,
                               "tid": "nfl:team:espn:22", "tm": "ARI"}
            b["markets"].append(m)
        m["q"].append(q)
        if mkt:
            m["mk"]["at"][rid] = mkt
    return b
