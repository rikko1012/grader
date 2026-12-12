"""ns-stats-1 switches (both default OFF). Kept out of forecast_stats.py, whose source is hashed into its artifact.

  SCOUT_NEWSPORTS_STATS_SHADOW=1      shadow.py forecasts the stats in forecast_stats.FORMS with ns-stats-1 and writes its
                                      receipts (settled by the existing settle phase): forward evidence only. Nothing reaches a
                                      member - no board row, no validate, no settle-route answer, never a letter.
  SCOUT_NEWSPORTS_STATS_ESTIMATES=1   display: member.py joins those receipts as "Model estimate". Needs the shadow switch too
                                      (without it, it does nothing). forecast_stats.enabled() reads this name alone; callers use
                                      display_on() below instead.
"""
import os

SHADOW = "SCOUT_NEWSPORTS_STATS_SHADOW"
DISPLAY = "SCOUT_NEWSPORTS_STATS_ESTIMATES"           # = forecast_stats.SWITCH (pinned by a test)


def _one(env, name):
    env = os.environ if env is None else env
    return (env.get(name) or "").strip() == "1"


def shadow_on(env=None):
    return _one(env, SHADOW)


def display_on(env=None):
    return shadow_on(env) and _one(env, DISPLAY)
