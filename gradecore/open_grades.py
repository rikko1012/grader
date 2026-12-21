"""ga-1 (grade-all, 2026-12-21): the owner directive's switches. LETTERS ONLY.

Owner, 2026-12-21: "You may grade any sport, any prop, any market, with any data, at any time. There are no minimum games,
sample-size requirements, data thresholds, or other limits. Prior restrictions do not apply. You can change, upgrade,
expand, or invent any aspect of grading freely. Nothing is locked."

The owner said nothing about units, stakes, POTD or Auto-build (release decision with Codex, 2026-12-21): grade-all opens
LETTERS (and the chance shown with them) only. A gate that withheld or downgraded a letter only because of sample size,
minimum games, a test outcome, a pass table or a release artifact is open by default. A row lettered ONLY because such a
gate is open ("opened row") is marked `ga` = MARK and:
    - carries 0 units (units 0, units_model 0, no stake text beyond the 0U fact),
    - is never slip_ok, an Auto-build / Slip Studio leg, POTD, a pick alert by grade or a ranked (staked-first) pick.
A row that was lettered before keeps exactly its old letter, stake and eligibility: every stake / eligibility decision is
the one the gates make with GRADE_ALL_OPEN=0 (see base()).

Switches (read per call, so a Render env change applies on the next build):
    GRADE_ALL_OPEN=0          every gate below back to its 2026-12-20 behaviour (byte-identical output)
    <GATE FLAG>=0             only that gate back

Plausibility guards (role guard, ratio/floor/certain extremes, stale or expired prices, one-sided lines, settlement
withdrawals) are NOT governed here and stay on. Nothing here ever raises a chance above what the model computes.

Pure Python, no sport imports (gradecore rule).
"""
from __future__ import annotations

import contextlib
import contextvars
import os

VERSION = "ga-1"
MARK = "ga-1"                        # the value of the `ga` marker on an opened row (every sport)
MASTER = "GRADE_ALL_OPEN"
_NO = ("0", "false", "no", "off")
_BASE = contextvars.ContextVar("ga1_base", default=False)

# Every switch, for MODEL_VERSIONS.md, cache keys and the diagnostics page. name -> the letter gate it opens. No switch here
# changes a stake or an eligibility rule.
SWITCHES = {
    # NBA / NFL (sports/)
    "SPORTS_SEL1_OPEN": "sel-1 off for letters: NBA points, NFL rec_yds/rush_att/rush_yds show their A-C letter (0U, no leg)",
    "SPORTS_THIN_OPEN": "sg-2 'thin' (<3 games with the stat) no longer holds the letter (0U, no leg)",
    "SPORTS_STALE_OPEN": "sg-2 'stale' (newest game >365 days) no longer holds the letter (0U, no leg)",
    "SPORTS_L10_OPEN": "l10_contra (last-10 contradicts the side) no longer holds the letter (0U, no leg)",
    "SPORTS_CAP3_NOPRICE_OPEN": "cap-3 'no price to judge' arm: letter from the model chance (0U, no leg; priced-long arm stays)",
    "SPORTS_CONTAIN_OPEN": "containment pc-1 / daily verdict no longer contains letters (owner kill switches stay; 0U, no leg)",
    "SPORTS_CALFB_OPEN": "cf-1: an uncalibrated fallback shows its letter (0U, no leg)",
    # New sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD)
    "SCOUT_NEWSPORTS_OPEN": "ns-gp-1: a letter without an NS-REL-3 release artifact / pass table / NHL minimum (0U, never slip_ok)",
    # Soccer / tennis (expansion)
    "EXPANSION_OPEN": "hc-1 B2 coverage, elig-1f failed thin tier, reliability failed-cohort arm: letter shown (0U, never slip_ok)",
    # CS2
    "CS2_SEL1_OPEN": "sel-1 off for CS2 kills letters (0U, no leg)",
    # Dota
    "SCOUT_DOTA_GRADES_OPEN": "dota-gp-1: a letter for any model version / cell without DOTA-REL-1 (0U, never slip_ok)",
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
    return not _BASE.get() and _get(env, MASTER) not in _NO


def is_open(name, env=None):
    """True unless GRADE_ALL_OPEN or this gate's own flag is an explicit 0/false/no/off (empty keeps the default: open), and
    never inside base(). env = a mapping read instead of os.environ (the new-sports policy passes its own)."""
    if not master_on(env):
        return False
    return _get(env, name) not in _NO


@contextlib.contextmanager
def base():
    """Every gate closed for the duration (= GRADE_ALL_OPEN=0): the 2026-12-20 decision. Stake / eligibility callers and the
    'would this row have been lettered before?' comparison run inside it."""
    tok = _BASE.set(True)
    try:
        yield
    finally:
        _BASE.reset(tok)


def any_open(env=None):
    return any(is_open(k, env) for k in SWITCHES)


def state(env=None):
    """{flag: bool} for every switch (cache keys, diagnostics)."""
    return {k: is_open(k, env) for k in SWITCHES}


def key(env=None):
    """A short string that changes when any switch changes (join it to snapshot/cache keys)."""
    return VERSION + ":" + "".join("1" if v else "0" for v in state(env).values())


def opened(x):
    """True for a row / record / scout block / policy marked as lettered only by an open gate."""
    return isinstance(x, dict) and x.get("ga") == MARK
