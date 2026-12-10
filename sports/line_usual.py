"""lu-1: "Line vs usual" - compare an offered line with the player's usual line and name the pre-game reason it moved.

Owner 2026-11-29: "if a line is higher than usual there must be a reason; we must figure out that reason whenever we grade."

Shared, pure (no I/O, no network): the esports server (CS2 / LoL) and the sports worker (NBA / NFL / soccer / tennis) build the
inputs from their own bounded, precomputed stores and call block(). Nothing here moves a side, a chance, a letter or a stake:
every reason is weight 0 (owner grading-factor rule) until its registered walk-forward test passes
(research/eval_1129/PREREG_LX2.md). Member text states definite, dated, pre-game facts only (owner no-unsure-labels rule);
a gap with no definite reason shows the gap alone, and the unexplained case is logged for admin follow-up.

Definitions (one definition everywhere - card, side store, registration):
- like-for-like key: same player id, stat, period/scope, platform and line type; STANDARD lines only (goblin / demon /
  alternate / promo lines are priced off the standard by design and never count as a move);
- prior lines: the CLOSING line (last line seen before lock) of each earlier event of that key, one per event, current event
  excluded, only events that started before now;
- usual line: the MEAN of the last MAX_EVENTS prior closing lines, stated only with at least MIN_EVENTS events. CS2 (lc-4): the
  card's "Avg closing line" tile and the CS2 usual line are ONE function (workspace_linehist.eligible_l10: the newest 10 games of
  the player's HLTV series that have a closing line on this app, stale closings left out, ineligible games left out without
  refilling the window from game 11) with ONE eligibility lookup, so both show the same mean over the same "last N eligible
  games"; the card guard (card_grade_inputs.lvu_tile_clash / web/upgrade-cards.js lvuOf: no "Line vs usual" item when a
  closing-basis usual differs from the tile) stays as a safety net - never two numbers under one label;
- side category (lc-6, owner 2026-11-30 "one-sided lines"): every closing carries the category its OWN stored offer record
  states (side_category: both sides listed = two_sided_standard, one = one_sided_over / one_sided_under, a record that does not
  say = unverified_sides). A usual line is built only from prior closings of the current line's category (side_exclusion);
  a one-sided offer is never compared with a two-sided closing as though the difference were a line move, and side
  availability is never inferred from what an older filter allowed. Excluded closings stay stored unchanged;
- moved: |line - usual| >= ABS_MIN and >= REL_MIN of the usual line (the lx-1 thresholds).

Two different comparisons, two different records (owner 2026-11-29: keep their records, labels and timestamps distinct):
- the USUAL-LINE BLOCK (this module's block(); member card "Line vs usual"): the CURRENT line versus the closing lines of the
  player's PRIOR games (other events). Its date is "as of" the latest prior game in the mean (block "last", from usual() "last";
  "first" = the oldest). It is context only - weight 0, not used in the grade - and is the only one of the two a member card shows;
- the CLOSING COMPARISON (admin only: cs2_line_usual.closing_report, lol/center/line_usual_store.closing_compare, the sports
  worker's closing compare): THIS pick's original line (the side-store row written at grade time) versus THIS event's own verified
  pre-lock closing line, i.e. "line movement after the grade, relative to the original side". It has its own rows, label and
  timestamps (graded / observed / lock), is never on a member card, and is not evidence of profit or accuracy.
Neither is a grading factor: the line-vs-usual gap has no demonstrated predictive benefit.
"""
from __future__ import annotations

import math
from statistics import median

VERSION = "lu-1"
MIN_EVENTS = 3
MAX_EVENTS = 10
ABS_MIN = 1.0
REL_MIN = 0.10
SLATE_REL = 0.05            # peers on the same event + platform moved >= 5% the same way -> the book re-priced the slate
SLATE_MIN_PEERS = 4

STANDARD = {"standard", "balanced", None, ""}   # Underdog "balanced" = its standard pick'em line (EXPANSION_UD_BALANCED_STANDARD)

# Registered reason codes (PREREG_LX2.md). Order = display priority. Each sport adapter emits Fact dicts with one of these codes.
CODES = (
    "teammate_out",        # a teammate who played in the usual-line games is ruled out tonight (definite status only)
    "player_returning",    # the player himself returns from a listed absence
    "role_up",             # starting now after coming off the bench / snap share / AWP role change, vs the usual-line games
    "minutes_up",          # recent minutes / maps / snaps clearly above the usual-line games
    "usage_up",            # recent usage / target share above the usual-line games
    "format_longer",       # more games/maps expected than in the usual-line games (BO5, Maps 1-3, best-of-5 Slam, Bo3 decider)
    "format_shorter",
    "favourite_more",      # his team's win chance tonight is clearly above its median in the usual-line games
    "underdog_more",
    "opponent_weaker",     # opponent rank / allowance clearly weaker than the median opponent of the usual-line games
    "opponent_stronger",
    "opponent_standin",    # opponent fields a stand-in / changed lineup tonight
    "team_changed",        # the player is on a different team than in the usual-line games
    "form_up",             # his recent output is above the usual line by a definite margin (stated as numbers)
    "form_down",
    "pace_up",             # game environment: pace / total / spread implies more volume
    "pace_down",
    "rest_change",         # back-to-back tonight vs rested in the usual-line games (or the reverse)
    "slate_repriced",      # the platform moved most lines on this event the same way (not about this player)
)
UP = {"teammate_out", "player_returning", "role_up", "minutes_up", "usage_up", "format_longer", "favourite_more",
      "opponent_weaker", "opponent_standin", "form_up", "pace_up"}
DOWN = {"format_shorter", "underdog_more", "opponent_stronger", "form_down", "pace_down"}
EITHER = {"team_changed", "rest_change", "slate_repriced"}   # direction is carried by the fact itself ("points")


def is_standard(line_type) -> bool:
    return (line_type.lower() if isinstance(line_type, str) else line_type) in STANDARD


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


# lc-6: side-availability categories (one name everywhere: cards, side stores, admin audits)
TWO_SIDED = "two_sided_standard"
ONE_SIDED_OVER = "one_sided_over"
ONE_SIDED_UNDER = "one_sided_under"
UNVERIFIED_SIDES = "unverified_sides"
SIDE_CATEGORIES = (TWO_SIDED, ONE_SIDED_OVER, ONE_SIDED_UNDER, UNVERIFIED_SIDES)
OTHER_SIDE_CATEGORY = "other_side_category"     # exclusion reason: a prior closing of another established category
SIDE_EXCLUSIONS = (UNVERIFIED_SIDES, OTHER_SIDE_CATEGORY)


def side_category(over, under):
    """The category one stored offer record states. over / under: True = the record lists that side, False = it does not,
    None = the record does not say (unread, not confirmed by the feed). Any None -> unverified_sides; neither side listed ->
    unverified_sides (no offer to compare)."""
    if over is True and under is True:
        return TWO_SIDED
    if over is True and under is False:
        return ONE_SIDED_OVER
    if over is False and under is True:
        return ONE_SIDED_UNDER
    return UNVERIFIED_SIDES


def side_exclusion(category, closing_category):
    """None when a prior closing of closing_category may count in the usual line of a line of `category`; else the reason:
    unverified_sides (either record does not establish its sides) or other_side_category (two established, different
    categories)."""
    if category not in SIDE_CATEGORIES[:3] or closing_category not in SIDE_CATEGORIES[:3]:
        return UNVERIFIED_SIDES
    return None if category == closing_category else OTHER_SIDE_CATEGORY


def sides_check(graded_category, closing_category):
    """Closing comparison: "verified" (both records establish the same category), "uncertain" (either record does not
    establish its sides: reported apart, never in the verified headline or its denominator) or "differs" (two established,
    different categories: not compared at all - a one-sided offer is not a line move of a two-sided one)."""
    why = side_exclusion(graded_category, closing_category)
    return "verified" if why is None else "uncertain" if why == UNVERIFIED_SIDES else "differs"


def usual(prior, current_event=None, now=None, category=None):
    """prior: iterable of {"event", "start" (ISO str), "line", "seen" (ISO, when this closing was observed), "line_type"} (with
    category given, also "category": that closing's own side_category). Returns {"usual", "n", "lines", "first", "last"} or None.
    Dedupes to the latest-seen line per event, drops the current event, alternates and events not started before now, keeps the
    most recent MAX_EVENTS by start. category (lc-6, default None = exactly as before): an event whose latest-seen closing
    fails side_exclusion(category, its category) is left out before the window is taken (as the producers' other eligibility
    exclusions), and the answer also carries "side_excluded": [(event, reason)] (the closings themselves are not touched)."""
    per = {}
    for p in prior or ():
        ev, line, st = p.get("event"), p.get("line"), p.get("start")
        if ev is None or not _num(line) or not st or not is_standard(p.get("line_type")):
            continue
        if current_event is not None and str(ev) == str(current_event):
            continue
        if now is not None and st >= now:
            continue
        cur = per.get(str(ev))
        if cur is None or (p.get("seen") or "") > (cur.get("seen") or ""):
            per[str(ev)] = p
    side_excluded = []
    if category is not None:
        for ev in sorted(per, key=lambda e: per[e]["start"]):
            why = side_exclusion(category, per[ev].get("category"))
            if why:
                side_excluded.append((ev, why))
                del per[ev]
    rows = sorted(per.values(), key=lambda p: p["start"])[-MAX_EVENTS:]
    if len(rows) < MIN_EVENTS:
        return None
    lines = [float(p["line"]) for p in rows]
    out = {"usual": round(sum(lines) / len(lines), 2), "n": len(lines), "lines": lines,
           "first": rows[0]["start"], "last": rows[-1]["start"]}
    if category is not None:
        out["side_excluded"] = side_excluded
    return out


def moved(line, u):
    """'above' / 'below' / None for line vs the usual block u."""
    if not u or not _num(line) or not _num(u.get("usual")):
        return None
    gap = float(line) - u["usual"]
    rel = gap / max(abs(u["usual"]), 1.0)
    if gap >= ABS_MIN and rel >= REL_MIN:
        return "above"
    if gap <= -ABS_MIN and rel <= -REL_MIN:
        return "below"
    return None


def slate_shift(peer_rel_gaps, direction):
    """Fact for 'the platform moved most lines on this event the same way', from the other players' relative gaps (same event,
    same platform, standard lines, each vs their own usual). None unless at least SLATE_MIN_PEERS peers."""
    xs = [g for g in peer_rel_gaps or () if _num(g)]
    if len(xs) < SLATE_MIN_PEERS or direction not in ("above", "below"):
        return None
    m = median(xs)
    if (direction == "above" and m >= SLATE_REL) or (direction == "below" and m <= -SLATE_REL):
        return {"code": "slate_repriced", "points": "up" if direction == "above" else "down",
                "text": f"Most lines on this match moved the same way ({len(xs)} other players, median {m * 100:+.0f}% vs their usual)",
                "source": "board lines", "used": False}
    return None


def _ok_fact(f, direction):
    if not isinstance(f, dict) or f.get("code") not in CODES or not isinstance(f.get("text"), str) or not f["text"].strip():
        return False
    want = "up" if direction == "above" else "down"
    pts = f.get("points") or ("up" if f["code"] in UP else "down" if f["code"] in DOWN else None)
    return pts == want


def block(line, u, facts=(), peer_rel_gaps=(), basis="", hedge=None):
    """The usual-line block (card / side store; never the closing comparison), or None when there is no usual line. It carries
    u's "first" / "last" (prior games' start range) when u has them. facts: adapter Fact dicts
    {"code", "text", "points"?, "source", "as_of"?, "used": bool}. Only facts pointing the way the line moved are kept, ordered
    by CODES priority, max 4; each kept reason carries "points" (the way it points = the way the line moved), so the card can check
    an EITHER-code reason's direction again. hedge: optional compiled regex - a fact whose text matches it is dropped (member pages never show
    unsure wording)."""
    if not u:
        return None
    direction = moved(line, u)
    gap = round(float(line) - u["usual"], 2)
    out = {"version": VERSION, "line": float(line), "usual": u["usual"], "n": u["n"], "gap": gap, "dir": direction,
           "basis": basis, "reasons": [], "explained": None}
    for k in ("first", "last"):                 # the prior games' start range (usual()); "last" = the usual line's "as of" date
        if isinstance(u.get(k), str) and u[k]:
            out[k] = u[k]
    if direction is None:
        return out
    keep = [f for f in facts or () if _ok_fact(f, direction) and not (hedge and hedge.search(f["text"]))]
    s = slate_shift(peer_rel_gaps, direction)
    if s:
        keep.append(s)
    seen, reasons = set(), []
    want = "up" if direction == "above" else "down"
    for f in sorted(keep, key=lambda f: CODES.index(f["code"])):
        if f["code"] in seen:
            continue
        seen.add(f["code"])
        reasons.append({"code": f["code"], "text": f["text"].strip(), "source": f.get("source") or "",
                        "as_of": f.get("as_of"), "points": want, "used": bool(f.get("used"))})
    out["reasons"] = reasons[:4]
    out["explained"] = bool(reasons)
    return out


GENDERED = {"his", "her", "hers", "him", "he", "she"}


def headline(b, unit="", who=""):
    """Member sentence for a moved line, numbers only (definite), gender-neutral:
    "Line 21.5 is 3 above usual 18.5 (avg closing line, last 6)". who: an optional neutral determiner ("the"); a gendered word is
    ignored (the card serves men's and women's leagues alike)."""
    if not b or not b.get("dir"):
        return None
    word = "above" if b["dir"] == "above" else "below"
    w = who.strip() if isinstance(who, str) else ""
    w = "" if w.lower() in GENDERED else w
    u, gap = gap_text(b)
    return (f"Line {b['line']:g} is {gap}{(' ' + unit) if unit else ''} {word} {(w + ' ') if w else ''}usual {u} "
            f"(avg closing line, last {b['n']})")


def gap_text(b):
    """qa-boards-1210 (boards-17): the usual line and the gap as members read them, one decimal at most ("5.71 above usual 17.79" ->
    "5.7 above usual 17.8"); the gap is taken from the printed usual so the sentence adds up. The block's own numbers are unchanged."""
    u = round(float(b["usual"]), 1)
    return f"{u:g}", f"{round(abs(float(b['line']) - u), 1):g}"


def side_row(sport, key, event, b, now):
    """Flat row for the append-only side store (research + admin 'unexplained' list)."""
    if not b:
        return None
    return {"version": VERSION, "sport": sport, "key": key, "event": str(event), "line": b["line"], "usual": b["usual"],
            "n": b["n"], "gap": b["gap"], "dir": b["dir"], "explained": b["explained"],
            "codes": ",".join(r["code"] for r in b["reasons"]), "at": now}
