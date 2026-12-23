"""Sports switches - all OFF unless the environment says otherwise (owner brief 2).

  SPORTS_UI      the member page /sports
  SPORTS_API     the JSON API /api/sports/*  (the page needs it too)
  SPORTS_INGEST  the worker's ingestion / settlement jobs (python -m sports.worker ...)
  SPORTS_TRAIN   the worker's training / fitting jobs

On = "1", "true", "yes" or "on" (any case). Anything else, or unset, is off. server.py reads SPORTS_UI / SPORTS_API with
its own two-line check BEFORE importing anything from sports, so with the flags off the web process never imports this
package. Rollback = set the flags off (no database restore, no esports rollback).
"""
import os

FLAGS = ("SPORTS_UI", "SPORTS_API", "SPORTS_INGEST", "SPORTS_TRAIN")
_ON = {"1", "true", "yes", "on"}

# unpark-3-1220 (owner 2026-12-20 "No more shadow tests. I want actual results."): soccer switches that were built OFF and
# tested better (or fix correctness) are LIVE. They are set to "1" when the sports service starts (sports.service
# apply_default_flags; its scheduled jobs inherit them) and by the GitHub history backfill, never on import, so tests keep
# their explicit off checks. Each one's rollback is the value "0" in Render (any value but "1" is off, as before).
#   SOCCER_FM_ZERO_FILL     fm-zero-1: FotMob omits crosses / dribbles when 0 -> a FotMob minutes game without the stat is a
#                           0 game in history AND settlement (coupled: fm_zero_settle_on follows it). Holdout: dribbles letters
#                           49.4% -> 71.2%, letter days under 53% 90 -> 2.
#   SOCCER_GA_PRIOR         ga-prior-1: goals / assists shrink toward the thin-1 population rate (Brier better in the tune and
#                           the late window; removes the goals letters that hit 38.8% / 43.1%).
#   SOCCER_FM_LINK_1203     fl-1203: FotMob 'Joshua King' (1422593) = ESPN 'Josh King' (409541). The esports web service
#                           reads unset as on (workspace_expansion.member_games), so the card and the forecast read the
#                           same games; rollback "0" on both services.
#   SOCCER_HALF_THIN_GUARD  half-thin-guard-1: a 1H / 2H line under 5 exact half games gets no forecast instead of a
#                           full-match prior priced as a half (correctness).
SOCCER_LIVE_1220 = ("SOCCER_FM_ZERO_FILL", "SOCCER_GA_PRIOR", "SOCCER_FM_LINK_1203", "SOCCER_HALF_THIN_GUARD")


def apply_soccer_live(env=os.environ):
    """setdefault "1" for SOCCER_LIVE_1220 on env (an explicit Render value, e.g. the rollback "0", always wins)."""
    for k in SOCCER_LIVE_1220:
        env.setdefault(k, "1")


# tennis-live-1222 (owner 2026-12-22 "what have you did for models everything looks the same"): the web process set tennis
# switches in server.DEFAULT_ON on 2026-12-22, but forecasts are made HERE, so they changed nothing. Set where they work:
#   SCOUT_TENNIS_SIDES=c3   the joint win model replaces the live chance (sports/tennis_sides.py). Chosen on lines to Dec 16
#                           (3,530 props: sides 62.2% vs live 57.5%); matches starting after that, never used: 164/268 vs
#                           150/268 (+5.2 pts, match interval -1.5 to +11.1), log loss -0.070 (-0.121 to -0.017).
#                           Rollback "shadow" (recorded, not shown); "c6" = the average of c3 and the live chance.
#   TENNIS_THIN_LEAN_CAP=1  a letter made from under 5 past matches is a Lean. Those letters won 154/355 (Nov 18 - Dec 4) and
#                           79/164 (Dec 5 - 20). Rollback "0".
# Not here: TENNIS_POP_SHRINK. It moves the same chance as c3, is worse on the same rows, and its letters won 50/116.
TENNIS_LIVE_1222 = {"SCOUT_TENNIS_SIDES": "c3", "TENNIS_THIN_LEAN_CAP": "1"}


def apply_tennis_live(env=os.environ):
    """setdefault TENNIS_LIVE_1222 on env (an explicit Render value always wins). Sports service start-up only."""
    for k, v in TENNIS_LIVE_1222.items():
        env.setdefault(k, v)


def on(name: str) -> bool:
    if name not in FLAGS:
        raise KeyError(name)
    return os.environ.get(name, "").strip().lower() in _ON


def state() -> dict:
    return {f: on(f) for f in FLAGS}


class FlagOff(RuntimeError):
    pass


def require(name: str):
    if not on(name):
        raise FlagOff(f"{name} is off (set {name}=1 to run this)")
