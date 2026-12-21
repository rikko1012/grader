"""PG-02. Model allocation is binding. No letter-derived stake by default.

The legacy display-only mode below is retained for reproducible comparisons
and explicit rollback with SCOUT_UNITS_ALL=1. It never changes model outputs.
All published stakes, including held or capped rows, use the original model
amount with this mode off. Existing receipts are never regenerated.

DISPLAY / STAKE LAYER ONLY, outside every frozen and model-hashed file. The grader, the verdict, the pick log, learning, closing
lines and settlement are untouched: every logged forecast keeps the model's own stake, so evaluation by model version is
unchanged and nothing historical is rewritten.

Legacy opt-in behavior only:
  units        the stake a member sees: the model's own stake when it is above 0, else the letter's stake from the table below
               (capped by the stake caps that already apply to that pick - TAPE 0.5U, stand-in 1U, long break 1U, small sample
               1.5U, market 1.5U - and never under FLOOR).
  units_model  the model's own number before this layer (after the CS2 same-match cap). Every SELECTION path - Auto-build,
               Slip Studio, slip batches, recommended slips, posts, the exposure panel, parity EV, 'Bets only', swaps, My Picks
               forecast checks - keeps reading this number (model_units), so the floor never adds a Lean or a gated letter to a
               slip, a post or a 'bet' count.

Rows with no Grader side (no forecast, side not offered, one-sided lines, extra-book copies, holds, BO3.gg shadow, benched,
outage with no saved grade) get no stake: there is no pick to stake.

Default: SCOUT_UNITS_ALL=0 (read per call, no deploy) - every surface draws exactly what it drew before (no units_model key,
the old stakes). The flag joins the cache key of every body it changes (key()).

Root module: workspace_* adapters and server.py use it; sports/ never imports it (import isolation) and root tests may import it.
"""
import math
import os
import re
import threading

VERSION = "ua-1"
FLOOR = 0.5

# CS2, LoL, soccer, tennis letters (CS2 grader.units_for_p / LoL forecast.BANDS: the same numbers); Lean = the floor
ESPORTS = {"A+": 3.0, "A": 2.0, "A-": 1.5, "B+": 1.0, "B": 0.5, "B-": 0.5}
# NBA / NFL letters (sports-gp-1 bands A / B / C)
SPORTS = {"A": 1.0, "B": 0.5, "C": 0.5}

_CAP_RE = re.compile(r"(?:max|capped) ([0-9.]+)U")


def enabled():
    """Opt in to the historical display policy only. Missing or invalid values fail closed."""
    return _opt_in("SCOUT_UNITS_ALL")


def key():
    """The flag's part of a cache key (any body this layer changes). os-3 (offer_sides: unavailable sides / one-sided offers) works
    on the same bodies, so its switches join here - only when set away from their defaults (the key reads as before otherwise).
    elig-1s (soccer / tennis held rows at 0U) joins the same way: nothing at its default."""
    import offer_sides
    from offer_contracts import expansion_reliability
    # ga-1: the per-switch entries read each switch's OWN value (as before 2026-12-21); the grade-all state joins as one entry
    # only when it is away from its default (open), so the key at the defaults is unchanged and any toggle changes it.
    return (("ua", enabled()) + offer_sides.key() + _ga_key() + (() if _env_on("EXPANSION_RELIABILITY") else (("st-rel", False),)) + (() if _env_on("EXPANSION_ELIG_ZERO_STAKE") else (("e1s", False),)) +
            (() if _env_on("EXPANSION_ELIG_DISPLAY") else (("e1d", False),)) + (() if _env_on("EXPANSION_ELIG_PASSED_STAKE") else (("e1p", False),)) +
            (() if expansion_chance_withhold_on() else (("ecw", False),)) +
            (() if _env_on("EXPANSION_ELIG_FAILED_THIN") else (("e1f", False),)) + ((("xrg", True),) if _opt_in("EXPANSION_RATIO_GUARD") else ()) +
            ((("e1u", True),) if elig_unpassed_thin_on() else ()) + ((("e1dz", True),) if elig_doubles_zero_on() else ()) +
            (() if _env_on("EXPANSION_ELIG_COMPONENT_STAKE") else (("e1c", False),)))


def _env_on(name):
    """A default-ON switch's own value (0 / false / off / no = off)."""
    return os.environ.get(name, "1").strip().lower() not in ("0", "false", "off", "no")


def _ga_key():
    """ga-1 (owner 2026-12-21): the grade-all switches join the key only when one is set away from its default (open)."""
    from gradecore import open_grades
    st = open_grades.state()
    return () if all(st.values()) else (("ga", open_grades.key()),)


ELIG_ZERO_VERSION = "elig-1s"


def elig_zero_stake_on():
    """elig-1s (expansion-elig-1204): soccer / tennis rows whose model used no player game, or that elig-1 / hc-1 held at Lean,
    show a 0U stake (not the Lean floor). Default ON as a containment hold (binding mandate "Lean, 0U"; it overrides ua-1's
    "Leans 0.5U" for these rows only - an open owner call). EXPANSION_ELIG_ZERO_STAKE=0 restores ua-1 exactly."""
    return os.environ.get("EXPANSION_ELIG_ZERO_STAKE", "1").strip().lower() not in ("0", "false", "off", "no") and not _ga_expansion()


def elig_failed_thin_on():
    """elig-1f on the member page (= the worker's sports.expansion_elig.failed_on, same variable): a 1-4-game thin line whose
    tier failed its registered walk-forward test (any tier not passed with EXPANSION_ELIG_UNPASSED_THIN=1) is a held line here too (Lean, 0U, no chance), including a letter carried from before the release.
    Default ON. Rollback of elig-1f = EXPANSION_ELIG_FAILED_THIN=0 on BOTH services (worker: the forecast keeps its letter;
    web: such a line is no longer treated as held)."""
    return os.environ.get("EXPANSION_ELIG_FAILED_THIN", "1").strip().lower() not in ("0", "false", "off", "no") and not _ga_expansion()


def ratio_guard_on():
    """xrg-1 on the member page (= the worker's sports.expansion_elig.ratio_on, same variable): a >= 85% line with the
    projection over 2x / under half the line is a held line here too. Default OFF since the combined-1204 policy pass (no
    tested basis: cs2_scout_ops/logs/combined_1204/POLICY_EVIDENCE.md); EXPANSION_RATIO_GUARD=1 on BOTH services turns it on."""
    if os.environ.get("EXPANSION_RATIO_GUARD", "").strip().lower() in ("0", "false", "off", "no"):
        return False
    return _opt_in("EXPANSION_RATIO_GUARD") or _ga_expansion()     # ga-1: ON while EXPANSION_OPEN is open (= the worker)


def elig_unpassed_thin_on():
    """elig-1f's 'close' / 'untested' / missing-tier arm (= the worker's sports.expansion_elig.unpassed_on, same variable).
    Default OFF (no failed registered test behind it); EXPANSION_ELIG_UNPASSED_THIN=1 on BOTH services turns it on."""
    return _opt_in("EXPANSION_ELIG_UNPASSED_THIN")


def elig_doubles_zero_on():
    """elig-1's hold on a tennis DOUBLES row whose population tier PASSED its walk-forward (= the worker's
    sports.expansion_elig.doubles_zero_on, same variable). Doubles rows have 0 player games by design (the population model
    takes no pair input), so 0 games is not a data defect there; default OFF since the combined-1204 review (the row keeps its
    letter, chance and stake as on main). EXPANSION_ELIG_DOUBLES_ZERO=1 on BOTH services holds them again."""
    return _opt_in("EXPANSION_ELIG_DOUBLES_ZERO")


def _ga_expansion():
    """ga-1 (owner 2026-12-21): the soccer / tennis evidence holds are open (EXPANSION_OPEN / GRADE_ALL_OPEN, default open;
    =0 restores elig-1s / elig-1f / elig-1p / elig-1c / elig-1d exactly). Same variable as the worker
    (sports.expansion_elig.ga_open), so both services agree."""
    from gradecore.open_grades import is_open
    return is_open("EXPANSION_OPEN")


def _opt_in(name):
    """A default-OFF switch: on only for an explicit 1 / true / on / yes (an empty or blank value stays OFF)."""
    return os.environ.get(name, "").strip().lower() in ("1", "true", "on", "yes")


ELIG_PASSED_VERSION = "elig-1p"
EXPANSION_WITHHOLD_VERSION = "ecw-1"


def elig_passed_stake_on():
    """elig-1p (expansion-elig-1204 round 2, PREREG_ADDENDUM_3 section 2): a soccer / tennis letter on a thin line with 1-4 player
    games whose walk-forward tier passed (synthetic lines only) keeps its letter and shows the tested stake rule's 0U ("stakes
    wait for settled real lines"), not ua-1's table stake. Default ON; EXPANSION_ELIG_PASSED_STAKE=0 restores ua-1 for these rows."""
    return os.environ.get("EXPANSION_ELIG_PASSED_STAKE", "1").strip().lower() not in ("0", "false", "off", "no") and not _ga_expansion()


ELIG_COMPONENT_VERSION = "elig-1c"


def elig_component_stake_on():
    """elig-1c (expansion-elig-1204, PREREG_ADDENDUM_4 section 2): a soccer / tennis component-model line (not thin, not doubles)
    whose walk-forward tier is failed / close / untested shows its stored 0U (main's own stake text), not ua-1's table stake; the
    letter and chance stay. Default ON; EXPANSION_ELIG_COMPONENT_STAKE=0 restores ua-1 for these rows."""
    return os.environ.get("EXPANSION_ELIG_COMPONENT_STAKE", "1").strip().lower() not in ("0", "false", "off", "no") and not _ga_expansion()


def expansion_chance_withhold_on():
    """ecw-1 (expansion-elig-1204 round 2, PREREG_ADDENDUM_3 section 4): a held soccer / tennis line (no player games, coverage
    gap, a few-games model that never passed its test, or a >= 85% chance with the projection over 2x / under half the line)
    shows no chance anywhere a member reads it. Default ON; EXPANSION_CHANCE_WITHHOLD=0 shows the chances again."""
    return os.environ.get("EXPANSION_CHANCE_WITHHOLD", "1").strip().lower() not in ("0", "false", "off", "no")


def table_units(letter, table=ESPORTS):
    """The stake the letter carries in the table; a Lean / no letter / anything else = FLOOR."""
    return float(table.get(str(letter or "").replace("−", "-"), FLOOR))


def shown(model_units, letter=None, table=ESPORTS, cap=None, floor_only=False):
    """The stake a member sees: the model's own when above 0; else the letter's stake, cut by the stake cap that applies, never
    under FLOOR. floor_only: FLOOR whatever the letter (a pick the same-match cap pushed out of a full team group)."""
    try:
        m = float(model_units or 0.0)
    except (TypeError, ValueError):
        m = 0.0
    if m > 0:
        return m
    if floor_only:
        return FLOOR
    u = table_units(letter, table)
    if cap is not None:
        try:
            u = min(u, float(cap))
        except (TypeError, ValueError):
            pass
    return max(FLOOR, u)


def model_units(x):
    """The model's own stake of a row / verdict / record scout block: units_model when this layer set it, else units."""
    if not isinstance(x, dict):
        return 0.0
    return x["units_model"] if "units_model" in x else x.get("units")


def positive(amount):
    """Never use the truthiness of a number or string as approval."""
    return type(amount) in (int, float) and 0 < amount < math.inf


def approved(x):
    """Fail closed on a zero from EITHER policy, also for cached legacy reads."""
    if not isinstance(x, dict) or any(x.get(k) for k in
            ("no_stake", "hold", "chance_withheld", "letter_held", "unavailable", "side_unavailable",
             "shadow", "hltv_retry")) or x.get("available") is False or x.get("state") == "UNAVAILABLE":
        return False
    return positive(model_units(x)) and positive(x.get("units"))


def staked(x):
    """Whether the model staked this pick, regardless of the old presentation floor."""
    return positive(model_units(x))


def current_units(x):
    """Current record only. No value at all on an unavailable offer. Never raise a cap."""
    if x.get("units") is None or enabled():
        return x.get("units")
    if x.get("side_unavailable") or x.get("unavailable") or x.get("available") is False:
        # Outages have no model output. Preserve the existing zero for this
        # explicit outage sentinel only. A closed side never draws a stake.
        if (x.get("kept_from_board") is False and x.get("state") == "UNAVAILABLE"
                and x.get("unavailable") and not x.get("side_unavailable")
                and not x.get("side") and type(x["units"]) in (float, int) and x["units"] == 0):
            return 0.0
        return None
    return min(model_units(x), x["units"]) if approved(x) else 0.0


def _current(x):
    if not isinstance(x, dict) or "units" not in x:
        return x
    u = current_units(x)
    if x["units"] == u:
        return x
    return dict(x, units=u)


# ------------------------------------------------------------------------------------------------------------- CS2
def flag_cap(g, side=None, line_level=True):
    """The smallest stake cap among the grade's flags ('max 1U', 'capped 1.5U'), or None. A TAPE FIGHT cap counts only on the
    side it applies to; line_level=False leaves it out (another line's chip: TAPE is about this line's record)."""
    low = None
    for f in (g or {}).get("flags") or []:
        f = str(f)
        m = _CAP_RE.search(f)
        if not m:
            continue
        if f.startswith("TAPE FIGHT"):
            if not line_level or (side and (g or {}).get("tape_fight") not in (None, side)):
                continue
        c = float(m.group(1))
        low = c if low is None else min(low, c)
    return low


_ZERO_COLON = re.compile(r"\b0 units: ")
_ZERO_TAIL = re.compile(r"(?:,| -) 0 units\b")


def reason_text(s):
    """The verdict's reason without its '0 units' wording (the pick now carries a stake); the fact itself stays:
    '... - 0 units: only 3 recent Maps 1-2' -> '... - only 3 recent Maps 1-2'; '... leans Over 52.0%, 0 units' -> '... leans
    Over 52.0%'."""
    if not isinstance(s, str) or "0 units" not in s:
        return s
    return _ZERO_TAIL.sub("", _ZERO_COLON.sub("", s))


def _cs2_open(x):
    """A CS2 board row / verdict / chip that has a Grader side members can take (a side not offered, a shadow or an outage
    placeholder has none)."""
    if not isinstance(x, dict) or not x.get("side"):
        return False
    if x.get("unavailable") or x.get("side_unavailable") or x.get("shadow") or x.get("available") is False:
        return False
    return x.get("state") != "UNAVAILABLE"


CAP_UNKNOWN = "unknown"     # a board row saved before ua-1 (no ua_cap yet): its flag caps are not known until its next regrade


def cs2_apply(x, cap=None):
    """In place: units_model = the model's stake, units = the shown stake (see shown). A row the same-match cap pushed to 0
    (cap_n + units_full) gets FLOOR; a held letter (lc-1) reads Lean and gets FLOOR; cap CAP_UNKNOWN (a board row graded before
    ua-1) gets FLOOR until its regrade - never more than the card, which reads the live flags. Returns x."""
    if "units_model" in x:
        return x                                   # already applied (an outage card copying a board row)
    m = float(x.get("units") or 0.0)
    x["units_model"] = x.get("units") if x.get("units") is not None else 0.0
    if m > 0:
        return x
    cap_dropped = bool(x.get("cap_n") and x.get("units_full")) or cap == CAP_UNKNOWN
    letter = None if x.get("letter_held") else x.get("model_grade")
    x["units"] = shown(0.0, letter, ESPORTS, None if cap == CAP_UNKNOWN else cap, floor_only=cap_dropped)
    if "reason" in x:
        x["reason"] = reason_text(x.get("reason"))
    return x


def dota_apply(sc):
    """In place on a Dota record's scout block (dota-grades-on-1211), routed as CS2 (cs2_apply) and LoL (server.py, shown(units_policy,
    grade)): units_model = the shared policy's own stake, units = shown(that stake, the letter) - the model's stake when above 0,
    else the ESPORTS table (A+ 3, A 2, A- 1.5, B+ 1, B / B- 0.5), a Lean FLOOR (0.5U). A no-op with ua-1 off. Returns sc."""
    if not isinstance(sc, dict) or "units_model" in sc or not enabled():
        if isinstance(sc, dict) and "units" in sc and not enabled():
            sc["units"] = current_units(sc)
        return sc
    m = sc.get("units")
    sc["units_model"] = float(m) if m is not None else 0.0
    sc["units"] = shown(sc["units_model"], sc.get("grade"), ESPORTS)
    return sc


def cs2_rows(rows):
    """board_payload's last step (after ec-1, the same-match cap and the cap_reason loop). Each row's private _ua_cap (the
    smallest stake cap among its grade flags, saved with the board grade) is popped either way."""
    on = enabled()
    for x in rows or []:
        cap = x.pop("_ua_cap", None)
        if on and _cs2_open(x):
            cs2_apply(x, cap)
        elif not on and "units" in x:
            x["units"] = current_units(x)
    return rows


def _same_line(a, b):
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


def cs2_card(res):
    """/api/grade: the verdict and the 'Nearby lines' chips (new dicts; the pick log row was built before this). The cap comes
    from the card's own grade flags, the same ones the board saved."""
    if not isinstance(res, dict):
        return res
    if not enabled():
        out = dict(res)
        if "verdict" in res:
            out["verdict"] = _current(res["verdict"])
        if isinstance(res.get("ladder"), list):
            out["ladder"] = [_current(x) for x in res["ladder"]]
        return res if out == res else out
    g = res.get("grade") if isinstance(res.get("grade"), dict) else {}
    out = dict(res)
    v = res.get("verdict")
    if _cs2_open(v):
        out["verdict"] = cs2_apply(dict(v), flag_cap(g, v.get("side")))
    if isinstance(res.get("ladder"), list):
        chips = []
        for x in res["ladder"]:
            if isinstance(x, dict) and _cs2_open(x) and x.get("state") != "SCOUT":
                vv = out.get("verdict") or {}
                if vv.get("side") and "units_model" in vv and _same_line(x.get("line"), g.get("line")):
                    x = dict(x, units=vv["units"], units_model=vv["units_model"])      # the card's own line: its verdict
                else:
                    x = cs2_apply(dict(x), flag_cap(g, x.get("side"), line_level=False))
            chips.append(x)
        out["ladder"] = chips
    return out


def held_row(x):
    """lc-1: a held CS2 letter reads Lean - with this layer on it carries the Lean stake (FLOOR), the model's 0 kept."""
    if enabled() and _cs2_open(x):                 # a side the feed no longer offers: no pick to stake, held or not
        x["units_model"] = 0.0
        x["units"] = FLOOR
    return x


# ------------------------------------------------------------------------------------------------------------- copy
CS2_TABLE_TEXT = "A+ 3U · A 2U · A− 1.5U · B+ 1U · B 0.5U · B− 0.5U · Lean 0.5U"
SPORTS_TABLE_TEXT = "A 1U · B 0.5U · C 0.5U · Lean 0.5U"


# ------------------------------------------------------------------------------------------------------- static pages
_MARK_MEMO = {}
_MARK_LOCK = threading.Lock()


def mark_html(body):
    """ua-1 on: a static member page (the classic /sports shell) gets data-ua="1" on its <html>, so its scripts word stakes the way
    the hub shows them. Memoised per page OBJECT (the shared gzip / ETag copies are cached by body identity); off: the body as is."""
    if not enabled() or not isinstance(body, bytes):
        return body
    hit = _MARK_MEMO.get(id(body))
    if hit is not None and hit[0] is body:
        return hit[1]
    with _MARK_LOCK:                               # single flight: 700 members on a cold page get one copy (one gzip), as upgrade_page
        hit = _MARK_MEMO.get(id(body))
        if hit is not None and hit[0] is body:
            return hit[1]
        k = body.find(b"<html")
        if k < 0 or body[k + 5:k + 6] not in (b" ", b">"):
            return body
        out = body[:k] + b'<html data-ua="1"' + body[k + 5:]
        if len(_MARK_MEMO) > 16:                   # a handful of pages; old versions drop when a file changes
            _MARK_MEMO.clear()
        _MARK_MEMO[id(body)] = (body, out)
        return out


def elig_display_on():
    """elig-1d (expansion-elig-1204): on a soccer / tennis line whose model used no player game, a carried pre-elig letter is shown as
    Lean and the stake reason states the model's own sample. Default ON (containment). Independent of elig-1s (the 0U choice), so
    "Leans 0.5U" can be restored with EXPANSION_ELIG_ZERO_STAKE=0 alone. EXPANSION_ELIG_DISPLAY=0 restores main's display."""
    return os.environ.get("EXPANSION_ELIG_DISPLAY", "1").strip().lower() not in ("0", "false", "off", "no") and not _ga_expansion()
