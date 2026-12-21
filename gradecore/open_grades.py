"""ga-1 (grade-all, 2026-12-21): the owner directive's switches.

Owner, 2026-12-21: "You may grade any sport, any prop, any market, with any data, at any time. There are no minimum games,
sample-size requirements, data thresholds, or other limits. Prior restrictions do not apply. You can change, upgrade,
expand, or invent any aspect of grading freely. Nothing is locked."

Every gate that withheld or downgraded a letter, stake or chance only because of sample size, minimum games, a test
outcome, a pass table or a shadow/forward-wait status is now OPEN by default. Each gate has its own switch, and one master
switch restores all of them at once:

    GRADE_ALL_OPEN=0          every gate below back to its 2026-12-20 behaviour
    <GATE FLAG>=0             only that gate back

Plausibility guards (role guard, ratio/floor/certain extremes, stale or expired prices, one-sided lines) are NOT governed
here and stay on. Nothing here ever raises a chance above what the model computes: opening a gate only stops withholding
or downgrading the model's own letter, stake or chance.

Pure Python, no sport imports (gradecore rule). Flags are read per call, so a Render env change applies on the next build.
"""
from __future__ import annotations

import os

VERSION = "ga-1"
MASTER = "GRADE_ALL_OPEN"
_NO = ("0", "false", "no", "off")

# Every switch, for MODEL_VERSIONS.md, cache keys and the diagnostics page. name -> what it opens.
SWITCHES = {
    # NBA / NFL (sports/)
    "SPORTS_SEL1_OPEN": "sel-1 off: NBA points, NFL rec_yds/rush_att/rush_yds keep their A-C letters",
    "SPORTS_THIN_OPEN": "sg-2 'thin' (<3 games with the stat) no longer holds a row",
    "SPORTS_STALE_OPEN": "sg-2 'stale' (newest game >365 days) no longer holds a row",
    "SPORTS_L10_OPEN": "l10_contra (last-10 contradicts the side) no longer holds a row",
    "SPORTS_CAP3_NOPRICE_OPEN": "cap-3 'no price to judge' arm off: grade from the model chance (priced-long arm stays)",
    "SPORTS_VALIDATION_OPEN": "vg-1: registry validation status no longer strips edge/confidence/rank or blocks slips",
    "SPORTS_CONTAIN_OPEN": "containment pc-1/daily verdict no longer contains letters (owner kill switches stay)",
    "SPORTS_CALFB_OPEN": "cf-1: an uncalibrated fallback keeps its letter",
    "SPORTS_STAKE_OPEN": "sp-1: NBA/NFL letters get units from the stake policy (no forward-validation gate)",
    "SPORTS_NBA8_OPEN": "nba8: all 8 extra NBA stats on every platform/variant",
    # New sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD)
    "SCOUT_NEWSPORTS_OPEN": "ns-gp-1: letters/stakes/slips without an NS-REL-3 release artifact or pass table",
    "NS_BASE4_OPEN": "ns-base-4: forecasts with 0+ games (population prior), sport-wide/cross-league population fallback",
    # Soccer / tennis (expansion)
    "EXPANSION_OPEN": "elig-1/hc-1/elig-1f/units elig-1s,1d,1p,1c/thin-3/doubles-1/reliability FAILED+EXTREME arms off",
    "EXPANSION_STAKE_OPEN": "expansion letters get units from the gradecore stake policy",
    # CS2
    "CS2_SEL1_OPEN": "sel-1 off for CS2 kills: A-B letters and stakes kept",
    "CS2_SAMPLE_OPEN": "Gate D: no 0U (<5 maps) / 1.5U (<10 maps) sample caps",
    "CS2_SOFT_MARKET_OPEN": "soft-market 1.5U cap off",
    # LoL / Dota
    "LOL_STAKE_OPEN": "LoL letters get units from the stake policy (no 300-settled restriction)",
    "SCOUT_DOTA_GRADES_OPEN": "dota-gp-1: letters for any model version and any cell (no DOTA-REL-1 artifact needed)",
    # New models for markets that had none
    "GA_MODELS_OPEN": "ga-models-1: estimates for markets with no model (periods, priors, fantasy, binary TD)",
}


def _get(env, name):
    """The switch's value: from `env` when it names it, else from the process environment (a policy's env copy, or a test's
    partial mapping, still follows the service's GRADE_ALL_OPEN / per-gate switches)."""
    src = os.environ
    if env is not None:
        try:
            if name in env:
                src = env
        except TypeError:
            pass
    try:
        return str(src.get(name, "") or "").strip().lower()
    except AttributeError:
        return ""


def master_on(env=None):
    return _get(env, MASTER) not in _NO


def is_open(name, env=None):
    """True unless GRADE_ALL_OPEN or this gate's own flag is an explicit 0/false/no/off (empty keeps the default: open).
    env = a mapping read instead of os.environ (the new-sports policy passes its own)."""
    if not master_on(env):
        return False
    return _get(env, name) not in _NO


def state(env=None):
    """{flag: bool} for every switch (cache keys, diagnostics)."""
    return {k: is_open(k, env) for k in SWITCHES}


def key(env=None):
    """A short string that changes when any switch changes (join it to snapshot/cache keys)."""
    return VERSION + ":" + "".join("1" if v else "0" for v in state(env).values())
