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
- usual line: the MEAN of the last MAX_EVENTS prior closing lines, stated only with at least MIN_EVENTS events. The CS2 card's
  "Avg closing line" tile (workspace_linehist) has its own row rule (board book, last 10 games played, stale closings left out), so
  the CS2 producer builds the block from the tile's own rows when the tile shows, and the card (card_grade_inputs.line_vs_usual /
  web/upgrade-cards.js lvuOf) shows no "Line vs usual" item when a closing-basis usual differs from the tile - never two numbers
  under one label;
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


def usual(prior, current_event=None, now=None):
    """prior: iterable of {"event", "start" (ISO str), "line", "seen" (ISO, when this closing was observed), "line_type"}.
    Returns {"usual", "n", "lines", "first", "last"} or None. Dedupes to the latest-seen line per event, drops the current event,
    alternates and events not started before now, keeps the most recent MAX_EVENTS by start."""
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
    rows = sorted(per.values(), key=lambda p: p["start"])[-MAX_EVENTS:]
    if len(rows) < MIN_EVENTS:
        return None
    lines = [float(p["line"]) for p in rows]
    return {"usual": round(sum(lines) / len(lines), 2), "n": len(lines), "lines": lines,
            "first": rows[0]["start"], "last": rows[-1]["start"]}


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
    u = f"{b['usual']:g}"
    return (f"Line {b['line']:g} is {abs(b['gap']):g}{(' ' + unit) if unit else ''} {word} {(w + ' ') if w else ''}usual {u} "
            f"(avg closing line, last {b['n']})")


def side_row(sport, key, event, b, now):
    """Flat row for the append-only side store (research + admin 'unexplained' list)."""
    if not b:
        return None
    return {"version": VERSION, "sport": sport, "key": key, "event": str(event), "line": b["line"], "usual": b["usual"],
            "n": b["n"], "gap": b["gap"], "dir": b["dir"], "explained": b["explained"],
            "codes": ",".join(r["code"] for r in b["reasons"]), "at": now}
