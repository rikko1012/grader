"""sa-1221 self-audit (owner 2026-12-21: "My pc shouldn't need to be running"). The extreme-chance audit that ran every 3 h on the
owner's PC (cs2_scout_ops/extreme_check.py + extreme_check_dota.py, RUNBOOK step 3b) runs here, on the web service, off the request
path, and PROTECTS ITSELF: a flagged row is held from members (no letter, stake, side or chance) until an audit reads it clean.

Kill switch SCOUT_SELF_AUDIT=0: no thread, no read, no write, and every hook below returns its input object unchanged (today exactly).

What one audit reads: every sport's shared snapshot (the same snapshot the member board is served from - potd.board's reads), one
record at a time from the snapshot index (never one parse of a whole board body). It always reads the RAW snapshot, never the held
overlay, so a held row is judged on its real values and released only when they pass.

Checks (ported from extreme_check.py / extreme_check_dota.py, same thresholds; P_MIN 0.85, LOW 0.5, HIGH 2.0, GAP 0.25, MKT_T 0.65,
MIN_LINE 1.0, FRESH_S 900):
  flagged     a row PRINTING a chance >= 85% (its side's chance, both chances on a no-side row, or the os-3 "Model: <side> x%" label)
              whose (a) line >= 1 and projection < half the line (Under) / > double the line (Over), or (b) exact-line book price of
              its side (>= 1 independent, fresh, settlement-confirmed two-sided book family other than the row's own) is <= 65% or
              25+ points under the printed chance. -> HELD, whatever it prints as (pick, Lean / 0U, held row).
  held_printing  (NFL + NBA) a row under a Sports hold code printing ANY chance. -> HELD.
  withheld_leak  a record marked chance_withheld with a chance field filled or a percent in its member text. -> HELD.
  dota_flag   a Dota 'Model estimate' side >= 85% (or the implied side of a one-sided <= 15% estimate) tripping rule (a). -> HELD.
  report only displayed_extremes (unflagged side rows >= 85%), soccer / tennis ratio-only flags (RUNBOOK 3b KNOWN OWNER CALL: xrg-1
              stays off by evidence - held only with SCOUT_SELF_AUDIT_X_RATIO=1), Dota feed / estimate health (dota_fail), and the
              book-check exclusions.
  Card ladder and NFL outside-population checks are sampled on the same snapshot. Card-only findings,
  worker and memory warnings are diagnostic only. External uptime and out-of-index period rows still need separate monitoring.

Holds: {sport: {(book, row id): info}}. A sport whose snapshot could not be read keeps its holds (an unread board is never clean).
Saved in <data dir>/self_audit.json (survive restarts); each run appends one line to self_audit_log.jsonl (capped).

Where a hold shows (one-line hooks, each a no-op without holds): the board body (board_body), the line card (card_body), the
Auto-build / Slip Studio pool (drop_legs), Pick of the Day (held_record in potd.exclusion), member pick alerts
(workspace_alerts.live_rows). The forecast store, pick log, receipts and settlement are never touched (display only).

Timing: first run SCOUT_SELF_AUDIT_FIRST_S (600 s) after the warm start, then every SCOUT_SELF_AUDIT_EVERY_S (10,800 s) from the
SAVED last run time. Never while the sports scheduler runs grades-daily or model-forward (read from the sports ops document):
busy -> try again in DEFER_S; state unreadable -> try again, and after UNKNOWN_MAX_DEFERS tries run anyway (this audit reads the web
service's own snapshots, it starts no sports job) and say so in the record.
"""
import collections
import hashlib
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

VERSION = "sa-1221"
SPORTS = ("cs2", "lol", "dota", "nba", "nfl", "soccer", "tennis")
CW_LEAGUES = ("nfl", "nba")
X_SPORTS = ("soccer", "tennis")
P_MIN, LOW, HIGH, GAP, MKT_T, MIN_LINE = 0.85, 0.5, 2.0, 0.25, 0.65, 1.0
FRESH_S, CLAMP_S = 900, 300
FAMILY = {"betrivers": "kambi", "unibet_au": "kambi"}
PICKEM = ("prizepicks", "underdog", "sleeper", "dabble", "betr", "parlayplay", "chalkboard", "draftkings_pick6")
CHANCE_KEYS = ("p_side", "p_over", "p_under", "p_push")
GUARD_JOBS = ("grades-daily", "model-forward")
DEFER_S = 300
UNKNOWN_MAX_DEFERS = 6
LOG_MAX_BYTES = 2 * 1024 * 1024
PAUSE_S = 0.002                 # a breath every PAUSE_EVERY records: members' threads come first
PAUSE_EVERY = 400
HISTORY_KEEP = 20
ABSENT_KEEP_S = 24 * 3600       # a held line missing from a read keeps its hold this long after it was last read (then dropped)

# ---------------------------------------------------------------------------------------------- hold-code map (= extreme_check.py)
_HOLD_SHORT = {"cap": "Priced far from even", "gate": "Letters switched off", "ratio_low": "Projection far below line",
               "ratio_high": "Projection far above line", "l10_contra": "Last 10 games disagree",
               "floor": "Not enough player data", "certain": "Forecast out of range", "thin": "Fewer than 3 games",
               "stale": "No game in the last year", "small_low": "Projection far below line",
               "role_low": "Projection far below line", "role_high": "Projection far above line", "av_out": "Ruled out",
               "av_injured_reserve": "Injured reserve", "av_suspended": "Suspended", "av_inactive": "Inactive",
               "side": "Side not offered", "unsupported": "Outside tested range", "price_old": "Price too old"}
_HUB_SHORT = {"hub:no_edge": "No edge over books", "hub:no_side": "No clear side", "hub:no_grade_yet": "No grade yet",
              "hub:no_grade": "No grade", "hub:over_only": "Over only", "hub:under_only": "Under only",
              "hub:not_graded": "Line not graded", "hub:not_modelled": "Line not modelled",
              "hub:not_supported": "Market not supported", "hub:new_line": "New line"}
HOLD_CODES = {}
for _c, _s in list(_HOLD_SHORT.items()) + list(_HUB_SHORT.items()):
    HOLD_CODES[_s] = (HOLD_CODES[_s] + "/" + _c) if _s in HOLD_CODES else _c
HOLD_CODES.setdefault("Stat not graded", "hub:stat_not_graded")
HOLD_CODES.setdefault("No forecast", "hub:no_forecast")
ORIG_SIDE_SHORT = "Original projection disagrees"
ORIG_SIDE_REASONS = ("The original projection was on the other side of this line. The adjusted projection is for research only.",
                     "The original projection was exactly at this line. The adjusted projection is for research only.")
HOLD_CODES.setdefault(ORIG_SIDE_SHORT, "pa1b:orig_side_unverified")
# review 2026-12-21: extreme_check fails CLOSED on this code (an exit = the owner looks), because it means the D5 display text was
# reworded - not that the row is held. An automatic hold on it would blank every such NFL no-side row's chance on a wording change
# (24 rows on 2026-12-20), so here it is reported (held_printing_unverified), never held.
REPORT_ONLY_CODES = ("pa1b:orig_side_unverified",)
REASON_CODES = {"Held: projection is under 25% of the line": "ratio_low", "Held: projection is over 4x the line": "ratio_high",
                "Held: last-10 results contradict the lean": "l10_contra",
                "Held: projection is at the model's floor (no usable inputs)": "floor",
                "Held: the forecast puts 100% on one side (degenerate distribution)": "certain",
                "Held: the forecast puts all its weight on one side (degenerate distribution)": "certain",
                "Held: fewer than *": "thin", "Held: no game with this stat in the last year": "stale",
                "Held: projection is under 25% of a line the player recently cleared": "small_low",
                "Held: the line is more than double the projection": "role_low",
                "Held: the projection is more than double the line": "role_high",
                "Held: the model rates this player outside the range it was tested on": "unsupported",
                "Held: books price this side near *": "unsupported",
                "Held: books price Over near *": "unsupported", "Held: books price Under near *": "unsupported",
                "Grader grades lines priced near even.": "cap",
                "Ruled out (ESPN injury report)": "av_out", "Injured reserve (ESPN injury report)": "av_injured_reserve",
                "Suspended (ESPN injury report)": "av_suspended", "Inactive (official game-day list)": "av_inactive",
                "Over only line - Grader grades lines that offer both sides": "side",
                "Under only line - Grader grades lines that offer both sides": "side",
                "Grader's side is not offered on this line": "side",
                "* grades are switched off.": "gate", "* model not validated - projection only": "gate",
                "Held: this price was last checked more than *": "price_old",
                "The original projection was far below the line*": "ratio_low/small_low/role_low",
                "The original projection was far above the line*": "ratio_high/role_high",
                "The original projection hit the minimum estimate*": "floor",
                "The original forecast put nearly all its weight on one side*": "certain",
                # sa-1221: this module's own hold texts (a self-audit hold is a hold like any other)
                "Held: the books price this side well below Grader's estimate at this line": "sa:books"}
X_REASON_CODES = (("Grader's projection", "is more than twice the line", "x:ratio_high"),
                  ("Grader's projection", "is under half the line", "x:ratio_low"),
                  ("The model used under 5 of this player's past", "while more are stored", "x:coverage"),
                  ("The model used under 5 of this player's past", "", "x:failed"),
                  ("The model used none of this player's past", "", "x:zero"))
X_HOLD_CODES = {"No player games": "x:zero", "No player matches": "x:zero",
                "Under 5 player games": "x:coverage/x:failed", "Under 5 player matches": "x:coverage/x:failed",
                "History only": "x:history_only"}


def hold_code(h):
    """-> the hold's code (reason text first, then the short label), "hub:<x>" for the hub's own no-grade rows, or
    "unmapped:<label>" (= extreme_check.hold_code)."""
    if not h:
        return None
    reason = str(h.get("reason") or "")
    for t, c in REASON_CODES.items():
        if (t.endswith("*") and reason.startswith(t[:-1])) or (t.startswith("*") and reason.endswith(t[1:])) or reason == t:
            return c
    for pre, part, c in X_REASON_CODES:
        if reason.startswith(pre) and part in reason:
            return c
    short = h.get("short") or h.get("label") or "?"
    if short == ORIG_SIDE_SHORT and reason in ORIG_SIDE_REASONS:
        return "hub:orig_side"
    return HOLD_CODES.get(short) or X_HOLD_CODES.get(short) or "unmapped:" + short


def sports_hold(code):
    return bool(code) and not code.startswith(("hub:", "unmapped:"))


# ---------------------------------------------------------------------------------------------- the checks (pure)
def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _t(s):
    t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def pkey(r):
    return "|".join(str(x) for x in ((r.get("event") or {}).get("id"), (r.get("player") or {}).get("id"),
                                     (r.get("market") or {}).get("stat"), (r.get("market") or {}).get("period")))


def rkey(r):
    o = r.get("offer") or {}
    return (str(o.get("platform")), str(o.get("offer_id")))


PCT = re.compile(r"\d\s*%")
LEAK_TEXT = (("offer_fact", "label"), ("offer_fact", "text"), ("offer_fact", "stake"), ("validation", "label"),
             ("validation", "detail"), (None, "stake_reason"))
PCT_REASON_CODES = ("ratio_low", "small_low", "unsupported")


def leaked(r):
    """= extreme_check.leaked: chance fields still filled on a chance_withheld record, then member text printing a percent (the
    record's own threshold / book-price hold reason cut out first)."""
    s = r.get("scout") or {}
    out = [k for k in CHANCE_KEYS if s.get(k) is not None]
    out += ["shown." + k for k in CHANCE_KEYS if (s.get("shown") or {}).get(k) is not None]
    if (s.get("offer_fact") or {}).get("model_p") is not None:
        out.append("offer_fact.model_p")
    h = s.get("hold") or {}
    hr = str(h.get("reason") or "") if hold_code(h) in PCT_REASON_CODES else ""
    for blk, k in LEAK_TEXT + (("hold", "reason"),):
        v = (s.get(blk) or {}).get(k) if blk else s.get(k)
        if not isinstance(v, str):
            continue
        if hr:
            v = v.replace(hr, "")
        if PCT.search(v):
            out.append(f"{blk}.{k}" if blk else k)
    return out


def printed(r):
    """= extreme_check.printed: [(kind, side, p)] every chance the hub prints on this record."""
    s = r.get("scout") or {}
    sh = s.get("shown") if (s.get("shown") or {}).get("basis") == "excl_push" else None
    src = sh or s
    out = []
    if s.get("side") in ("over", "under") and _num(src.get("p_side")):
        out.append(("side", s["side"], src["p_side"]))
    elif _num(src.get("p_over")) and _num(src.get("p_under")):
        o, u = (r.get("offer") or {}).get("over") or {}, (r.get("offer") or {}).get("under") or {}
        if o.get("offered") is not False:
            out.append(("both", "over", src["p_over"]))
        if u.get("offered") is not False:
            out.append(("both", "under", src["p_under"]))
    of = s.get("offer_fact") or {}
    if of.get("kind") == "model_side_not_offered" and _num(of.get("model_p")):
        out.append(("os3", of.get("model_side"), of["model_p"]))
    return out


def _offered(r):
    o = r.get("offer") or {}
    return [s for s in ("over", "under") if (o.get(s) or {}).get("offered") is not False]


def dota_printed(r):
    ch = (r.get("dota_estimate") or {}).get("chances") or {}
    return [(s, ch[s]) for s in _offered(r) if _num(ch.get(s))]


def ratio_why(side, mu, line):
    why = []
    if _num(mu) and _num(line) and line >= MIN_LINE:
        if side == "under" and mu < LOW * line:
            why.append(f"line {line} > 2x proj {mu:.2f}")
        if side == "over" and mu > HIGH * line:
            why.append(f"proj {mu:.2f} > 2x line {line}")
    return why


def _family(p):
    p = str(p or "").split(":")[-1].lower()
    return FAMILY.get(p, p)


def _confirmed(p, sport):
    try:
        from workspace_api import settlement_confirmed
        return bool(settlement_confirmed(str(p or "").split(":")[-1].lower(), sport))
    except Exception:                                  # noqa: BLE001 - no table: every book is unconfirmed (an exclusion)
        return False


def slim(r):
    """The few fields exact_books reads of a sibling row (kept for every row; a full record is kept only for candidates)."""
    o = r.get("offer") or {}
    side = lambda v: {k: (v or {}).get(k) for k in ("offered", "price", "ask")}     # noqa: E731
    return {"k": rkey(r), "line_type": (r.get("market") or {}).get("line_type"), "state": (r.get("state") or {}).get("kind"),
            "platform": o.get("platform"), "seen_at": o.get("seen_at"), "over": side(o.get("over")), "under": side(o.get("under"))}


def exact_books(r, sib, board_at, sport):
    """= extreme_check.exact_books over slim siblings -> ({"n", "p_over", "families"} or None, exclusion or None)."""
    o = r.get("offer") or {}
    line = o.get("line")
    if not _num(line):
        return None, "no_exact_line_price"
    if abs(line - round(line)) < 1e-9:
        return None, "whole_line"
    own, me = _family(o.get("platform")), rkey(r)
    why, fam = [], collections.defaultdict(list)
    for x in sib.get((pkey(r), line), ()):
        if x["k"] == me or x["line_type"] != "standard":
            continue
        if x["state"] not in (None, "ok"):
            continue
        p, ov, un = x["platform"], x["over"], x["under"]
        if str(p).split(":", 1)[0] in PICKEM or ov.get("ask") is not None or un.get("ask") is not None \
                or str(p).split(":")[-1] in ("polymarket", "kalshi"):
            why.append("exchange_only")
            continue
        if not (ov.get("offered") and un.get("offered") and _num(ov.get("price")) and _num(un.get("price"))
                and ov["price"] > 1 and un["price"] > 1):
            why.append("one_sided")
            continue
        try:
            age = (_t(board_at) - _t(x["seen_at"])).total_seconds()
        except Exception:                              # noqa: BLE001
            age = None
        if age is not None and age < -CLAMP_S:
            age = None
        if age is None or age > FRESH_S:
            why.append("stale")
            continue
        if not _confirmed(p, sport):
            why.append("settlement_unconfirmed")
            continue
        f = _family(p)
        if f == own:
            why.append("own_family_only")
            continue
        io, iu = 1 / ov["price"], 1 / un["price"]
        fam[f].append(io / (io + iu))
    if not fam:
        for w in ("stale", "one_sided", "settlement_unconfirmed", "own_family_only", "exchange_only"):
            if w in why:
                return None, w
        return None, "no_exact_line_price"
    lo = lambda p: math.log(min(max(p, 1e-6), 1 - 1e-6) / (1 - min(max(p, 1e-6), 1 - 1e-6)))     # noqa: E731
    per = {f: sum(v) / len(v) for f, v in fam.items()}
    m = sum(lo(p) for p in per.values()) / len(per)
    return {"n": len(per), "p_over": 1 / (1 + math.exp(-m)), "families": sorted(per)}, None


def x_ratio_held():
    return os.environ.get("SCOUT_SELF_AUDIT_X_RATIO", "0").strip() == "1"


def _row(sport, r, **kw):
    s, o = r.get("scout") or {}, r.get("offer") or {}
    out = {"sport": sport, "key": list(rkey(r)), "prop": pkey(r), "player": (r.get("player") or {}).get("name"),
           "stat": (r.get("market") or {}).get("stat"), "platform": o.get("platform"), "line": o.get("line"),
           "proj": s.get("projection"), "grade": s.get("grade"), "units": s.get("units")}
    out.update(kw)
    return out


def is_candidate(sport, r):
    """True when a record needs its full copy kept for the second step (cheap: most rows are not)."""
    s = r.get("scout") or {}
    if s.get("chance_withheld") or r.get("dota_estimate"):
        return True
    allp = printed(r)
    if any(x[2] >= P_MIN - 1e-12 for x in allp):
        return True
    return bool(sport in CW_LEAGUES and allp and sports_hold(hold_code(s.get("hold") or None)))


def audit_records(sport, records, board_at=None, kept=None):
    """records: an iterable of display records (read once). -> {"holds": {key: info}, "report": {bucket: [rows]},
    "counts": {bucket: n}, "rows": n}. Holds are the rows to hide; report rows are listed for the owner only.
    kept: {key: info} held now. A row held for its BOOK price that still prints >= 85% stays held when the book check cannot run on
    this read (no fresh / confirmed exact-line price): the rule was not evaluated, so the row is not clean."""
    sib, cands, n = collections.defaultdict(list), [], 0
    dh = {"estimates": 0, "kills_rows": 0, "malformed": [], "stale": []}
    for r in records:
        n += 1
        if not isinstance(r, dict):
            continue
        if sport == "dota":
            _dota_health(r, dh)
        sib[(pkey(r), (r.get("offer") or {}).get("line"))].append(slim(r))
        if is_candidate(sport, r):
            cands.append(r)
        if PAUSE_S and n % PAUSE_EVERY == 0:
            time.sleep(PAUSE_S)
    board_at = board_at or datetime.now(timezone.utc).isoformat()
    holds = {}
    rep = {k: [] for k in ("flag_picks", "flag_lean", "flag_held", "held_printing", "withheld_leak", "dota_flag",
                           "x_ratio_report", "held_printing_unverified", "displayed_extremes", "dota_extremes", "exclusions")}

    def hold(r, bucket, why, **kw):
        row = _row(sport, r, bucket=bucket, why=list(why), **kw)
        rep[bucket].append(row)
        k = rkey(r)
        if k in holds:
            holds[k]["why"] = sorted(set(holds[k]["why"]) | set(why))
            holds[k]["buckets"] = sorted(set(holds[k]["buckets"]) | {bucket})
            if kw.get("hide_as") and not holds[k].get("hide_as"):
                holds[k]["hide_as"] = kw["hide_as"]
        else:
            holds[k] = dict(row, buckets=[bucket])

    for r in cands:
        s, o = r.get("scout") or {}, r.get("offer") or {}
        code = hold_code(s.get("hold") or None)
        allp = printed(r)
        if s.get("chance_withheld"):
            lk = leaked(r)
            if lk:
                hold(r, "withheld_leak", ["withheld leak: " + ", ".join(lk)], hold_code=code)
        if sport in CW_LEAGUES and sports_hold(code) and allp and code in REPORT_ONLY_CODES:
            kind_, side_, p_ = max(allp, key=lambda x: x[2])
            rep["held_printing_unverified"].append(_row(sport, r, printed_as=kind_, side=side_, p=round(p_, 4), hold_code=code))
        elif sport in CW_LEAGUES and sports_hold(code) and allp:
            kind_, side_, p_ = max(allp, key=lambda x: x[2])
            hold(r, "held_printing", [f"held ({code}) row prints a chance"], printed_as=kind_, side=side_, p=round(p_, 4),
                 hold_code=code)
        if sport == "dota" and r.get("dota_estimate"):
            de = r.get("dota_estimate") or {}
            mu = s.get("projection") if s.get("projection") is not None else de.get("projection")
            pr = dota_printed(r)
            dc = [("estimate", side, p) for side, p in pr if p >= P_MIN - 1e-12]
            if len(_offered(r)) == 1 and pr and pr[0][1] <= 1 - P_MIN + 1e-12:
                side, p = pr[0]
                dc.append(("implied", "under" if side == "over" else "over", 1 - p))
            for kind, side, p in dc:
                why = ratio_why(side, mu, o.get("line"))
                if why:
                    hold(r, "dota_flag", why, printed_as=kind, side=side, p=round(p, 4), proj=mu,
                         hide_as="ratio_low" if side == "under" else "ratio_high")
                else:
                    rep["dota_extremes"].append(_row(sport, r, printed_as=kind, side=side, p=round(p, 4), proj=mu))
        pr = [x for x in allp if x[2] >= P_MIN - 1e-12]
        if not pr:
            continue
        kind, side, p = max(pr, key=lambda x: x[2])
        mu, line = s.get("projection"), o.get("line")
        rwhy = ratio_why(side, mu, line)
        bwhy, hide_as = [], ("ratio_low" if side == "under" else "ratio_high") if rwhy else None
        bk, ex = exact_books(r, sib, board_at, sport)
        if bk:
            bp = bk["p_over"] if side == "over" else 1 - bk["p_over"]
            if bp <= MKT_T + 1e-12 or p - bp >= GAP - 1e-12:
                bwhy.append(f"books {bp:.0%} at this exact line ({bk['n']} feed{'s' if bk['n'] > 1 else ''}) vs Grader {p:.1%}")
                hide_as = hide_as or "books"
        if ex:
            rep["exclusions"].append(_row(sport, r, exclusion=ex, side=side, p=round(p, 4)))
            was = (kept or {}).get(rkey(r)) or {}
            if not bk and was.get("hide_as") == "books":
                bwhy.append(f"kept: the books check could not run on this read ({ex})")
                hide_as = hide_as or "books"
        why = rwhy + bwhy
        if not why:
            if kind == "side":
                rep["displayed_extremes"].append(_row(sport, r, printed_as=kind, side=side, p=round(p, 4)))
            continue
        if sport in X_SPORTS and not bwhy and not x_ratio_held():
            # RUNBOOK 3b KNOWN OWNER CALL: soccer / tennis count-model ratio picks flag while xrg-1 stays off by evidence
            rep["x_ratio_report"].append(_row(sport, r, printed_as=kind, side=side, p=round(p, 4), why=why))
            continue
        bucket = ("flag_picks" if (s.get("grade") in ("A", "B", "C") or (s.get("units") or 0) > 0) else "flag_lean") \
            if kind == "side" else "flag_held"
        hold(r, bucket, why, printed_as=kind, side=side, p=round(p, 4), hide_as=hide_as)
    counts = {k: len(v) for k, v in rep.items()}
    for k in rep:
        rep[k] = rep[k][:60]                           # the owner record lists at most 60 rows per bucket (counts stay exact)
    return {"holds": holds, "report": rep, "counts": counts, "rows": n, "dota_health": dh}


DOTA_FEED_MAX_S, DOTA_STALE_H, DOTA_MIN_ROWS, DOTA_SUM_TOL = 30 * 60, 24.0, 10, 0.02


def _dota_health(r, dh):
    """= extreme_check_dota.failures' per-row part (estimate malformed / stale, kills rows), counted while the rows stream."""
    if "kills" in str((r.get("market") or {}).get("stat") or "").lower():
        dh["kills_rows"] += 1
    de = r.get("dota_estimate")
    if not de:
        return
    dh["estimates"] += 1
    ch, sides = de.get("chances") or {}, _offered(r)
    vals = [ch.get(x) for x in sides]
    ok = bool(sides) and all(_num(v) and 0 <= v <= 1 for v in vals) and _num(de.get("projection"))
    if ok and len(sides) == 2 and abs(sum(vals) - 1) > DOTA_SUM_TOL:
        ok = False
    nm = f"{(r.get('player') or {}).get('name')} {(r.get('market') or {}).get('stat')} {(r.get('offer') or {}).get('line')}"
    if not ok:
        dh["malformed"].append(nm)
    try:
        if (datetime.now(timezone.utc) - _t(de.get("made_at"))).total_seconds() > DOTA_STALE_H * 3600:
            dh["stale"].append(nm)
    except Exception:                                  # noqa: BLE001
        dh["stale"].append(nm + " (made_at unreadable)")


def dota_failures(feeds, dh, now):
    """= extreme_check_dota.failures without the capture part (report only here: a health fact, never a hold)."""
    out = []
    for name, f in (feeds or {}).items():
        st = (f or {}).get("state")
        try:
            age = now - _t(f.get("at")).timestamp()
        except Exception:                              # noqa: BLE001
            age = None
        if st != "ok" or age is None or age > DOTA_FEED_MAX_S:
            out.append(f"feed_not_ok:{name} (state {st}, age {'?' if age is None else int(age)} s)")
    if not feeds:
        out.append("feed_not_ok:none (board lists no feeds)")
    if not dh["estimates"] and dh["kills_rows"] >= DOTA_MIN_ROWS:
        out.append(f"estimates_missing (0 estimates on {dh['kills_rows']} kills rows)")
    if dh["malformed"]:
        out.append(f"estimate_malformed: {len(dh['malformed'])} rows, e.g. {dh['malformed'][:3]}")
    if dh["stale"]:
        out.append(f"estimate_stale (> {DOTA_STALE_H:g} h): {len(dh['stale'])} rows, e.g. {dh['stale'][:3]}")
    return out


# ---------------------------------------------------------------------------------------------- the hold (display only)
WITHHELD_STAKE = "No stake: Grader shows no chance on this line"       # = workspace_sports.WITHHELD_STAKE
HIDE_TEXT = {"ratio_low": ("Projection far below line", "Held: the line is more than double the projection"),
             "ratio_high": ("Projection far above line", "Held: the projection is more than double the line"),
             "books": ("Books disagree", "Held: the books price this side well below Grader's estimate at this line")}


def hide(rec, info=None):
    """Hide one display record in place: no letter, stake, side or chance anywhere it prints (record, os-3 label, Dota estimate).
    A row that already has a hold keeps it; a flagged row without one gets the rule it broke, in the board's own definite words."""
    s = rec.get("scout")
    if not isinstance(s, dict):
        return rec
    try:
        import workspace_sports
        workspace_sports.withhold_record(rec)          # cw-1204's own scrub: chances, shown, os-3 label / detail / stake text
    except Exception:                                  # noqa: BLE001 - the plain scrub below still runs
        s.update(p_side=None, p_over=None, p_under=None, p_push=None, chance_withheld=True)
        s.pop("shown", None)
    s = rec["scout"]
    for k in ("featured", "no_stake", "uncalibrated"):
        s.pop(k, None)
    s.update(side=None, grade=None, units=None, chance_withheld=True)
    if "units_model" in s:
        s["units_model"] = None
    if "letter_held" in s:
        s["letter_held"] = True
    if s.get("stake_reason") is not None:
        s["stake_reason"] = WITHHELD_STAKE
    if not s.get("hold"):
        short, reason = HIDE_TEXT.get((info or {}).get("hide_as") or "", HIDE_TEXT["ratio_low" if (info or {}).get("side") == "under"
                                                                                  else "ratio_high"])
        s["hold"] = {"label": "Model estimate", "reason": reason, "short": short}
        v = s.get("validation")
        s["validation"] = dict(v if isinstance(v, dict) else {}, label=short, detail=reason)
    of = s.get("offer_fact")
    if isinstance(of, dict):
        of = s["offer_fact"] = dict(of)
        of.pop("model_p", None)
        for k in ("label", "text", "stake"):
            if isinstance(of.get(k), str) and PCT.search(of[k]):
                of[k] = WITHHELD_STAKE if k == "stake" else None
    v = s.get("validation")
    if isinstance(v, dict):
        for k in ("label", "detail"):
            if isinstance(v.get(k), str) and PCT.search(v[k]):
                s["validation"] = v = dict(v, **{k: (s.get("hold") or {}).get("reason") if k == "detail" else None})
    if isinstance(s.get("stake_reason"), str) and PCT.search(s["stake_reason"]):
        s["stake_reason"] = WITHHELD_STAKE
    h = s.get("hold")
    if isinstance(h, dict) and hold_code(h) not in PCT_REASON_CODES and isinstance(h.get("reason"), str) and PCT.search(h["reason"]):
        s["hold"] = dict(h, reason=PCT.sub("", h["reason"]))
    rec.pop("dota_estimate", None)
    rec.pop("parity", None)                            # board_parity's EV / band / size rest on the held chance
    s.pop("p_raw", None)
    if "slip_ok" in rec:
        rec["slip_ok"] = False
    return rec


_CARD_NULL = ("p_side", "p_over", "p_under", "p_push", "model_p", "p_saved", "p_pick", "p_raw", "grade", "letter", "units",
              "units_model", "chance", "chances")


def _scrub_doc(v, keys):
    if isinstance(v, dict):
        if isinstance(v.get("scout"), dict) and isinstance(v.get("offer"), dict) and rkey(v) in keys:
            hide(v, keys.get(rkey(v)))
        for k in list(v):
            if k in _CARD_NULL:
                v[k] = None
            elif k in ("shown", "dota_estimate", "parity"):
                v.pop(k)
            elif k == "ladder" and isinstance(v[k], list):
                v[k] = []
            else:
                _scrub_doc(v[k], keys)
    elif isinstance(v, list):
        for x in v:
            _scrub_doc(x, keys)


# ---------------------------------------------------------------------------------------------- state
_LOCK = threading.Lock()
_STATE = {"holds": {}, "gen": 0, "loaded": False, "last_run_at": None, "last": None, "history": [], "running": False,
          "deferred": 0, "next_at": None, "thread": None, "rounds": {}}
_CACHE = {}                                            # ("board", sport) / ("card", sport, book, rid) -> (in object, gen, out)


def enabled():
    return os.environ.get("SCOUT_SELF_AUDIT", "1").strip() != "0"


def every_s():
    try:
        return max(600.0, float(os.environ.get("SCOUT_SELF_AUDIT_EVERY_S") or 10800))
    except ValueError:
        return 10800.0


ROUND_RUNS = 4                  # every card is read within so many runs, or the owner is told (site_watch.read_audit)
ROUND_KEEP = 5000               # cards remembered for a league (a full board has about 400 to check)


def rounds_on():
    """SCOUT_AUDIT_ROUNDS=0: every run starts with the same cards, and those past its limits are never read."""
    return os.environ.get("SCOUT_AUDIT_ROUNDS", "1").strip() != "0"


def first_s():
    try:
        return max(0.0, float(os.environ.get("SCOUT_SELF_AUDIT_FIRST_S") or 600))
    except ValueError:
        return 600.0


def _dir():
    d = os.environ.get("CS2_DATA_DIR")
    if d:
        return Path(d)
    import workspace_api
    return workspace_api.data_dir()


def path():
    return _dir() / "self_audit.json"


def log_path():
    return _dir() / "self_audit_log.jsonl"


def _load():
    """Holds and the last run time from disk, once (a restart keeps every hold until an audit reads the row clean)."""
    with _LOCK:
        if _STATE["loaded"]:
            return
        _STATE["loaded"] = True
        try:
            doc = json.loads(path().read_text(encoding="utf-8"))
        except Exception:                              # noqa: BLE001 - no file yet / unreadable: start empty, say so
            doc = None
        if isinstance(doc, dict):
            holds = {}
            for sp, rows in (doc.get("holds") or {}).items():
                if sp in SPORTS and isinstance(rows, list):
                    holds[sp] = {(str(r["key"][0]), str(r["key"][1])): r for r in rows
                                 if isinstance(r, dict) and isinstance(r.get("key"), list) and len(r["key"]) == 2}
            _STATE["holds"] = {k: v for k, v in holds.items() if v}
            _STATE["last_run_at"] = doc.get("last_run_at")
            _STATE["last"] = doc.get("last")
            _STATE["history"] = list(doc.get("history") or [])[-HISTORY_KEEP:]
            _STATE["rounds"] = _load_rounds(doc.get("rounds"))
            _STATE["gen"] += 1


def _load_rounds(doc):
    """The place in the round survives a restart. Anything unreadable in it is read again."""
    out = {}
    for sport, r in (doc if isinstance(doc, dict) else {}).items():
        if sport in CW_LEAGUES and isinstance(r, dict) and type(r.get("runs")) is int and r["runs"] >= 0:
            read, leaks = (r.get(k) if isinstance(r.get(k), dict) else {} for k in ("read", "leaks"))
            out[sport] = {"runs": r["runs"], "read": {k: t for k, t in read.items() if _num(t)},
                          "leaks": {k: [x for x in v if x in LEAKS] for k, v in leaks.items() if isinstance(v, list)}}
    return out


def _save():
    with _LOCK:
        doc = {"version": VERSION, "saved_at": _iso(time.time()), "last_run_at": _STATE["last_run_at"], "last": _STATE["last"],
               "history": _STATE["history"][-HISTORY_KEEP:], "rounds": _STATE["rounds"],
               "holds": {sp: list(v.values()) for sp, v in _STATE["holds"].items()}}
    p = path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, default=str, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def _append_log(entry):
    p = log_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > LOG_MAX_BYTES:
            lines = p.read_text(encoding="utf-8").splitlines()
            p.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str, separators=(",", ":")) + "\n")
    except OSError:
        pass


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def holds_of(sport):
    """{(book, row id): info} held for this sport right now ({} with the switch off)."""
    if not enabled():
        return {}
    if not _STATE["loaded"]:
        _load()
    return _STATE["holds"].get(sport) or {}


def held_key(sport, book, rid):
    h = holds_of(sport)
    return bool(h) and (str(book), str(rid)) in h


def held_record(sport, rec):
    h = holds_of(sport)
    return bool(h) and isinstance(rec, dict) and rkey(rec) in h


def reset():
    with _LOCK:
        _STATE.update(holds={}, gen=_STATE["gen"] + 1, loaded=False, last_run_at=None, last=None, history=[], running=False,
                      deferred=0, next_at=None, rounds={})
        _CACHE.clear()


# ---------------------------------------------------------------------------------------------- member hooks
_MAKE_LOCKS = {}


def _cached(key, obj, make):
    """One held copy per (key, input object, hold generation), single flight: 700 members asking for a new board body while a
    hold is on wait for ONE copy instead of making 700 (never a request-time pile-up)."""
    gen = _STATE["gen"]
    hit = _CACHE.get(key)
    if hit and hit[0] is obj and hit[1] == gen:
        return hit[2]
    with _LOCK:
        if len(_MAKE_LOCKS) > 1024:
            _MAKE_LOCKS.clear()
        lk = _MAKE_LOCKS.setdefault(key, threading.Lock())
    with lk:
        hit = _CACHE.get(key)
        if hit and hit[0] is obj and hit[1] == gen:
            return hit[2]
        out = make()
        if len(_CACHE) > 512:
            _CACHE.clear()
        _CACHE[key] = (obj, gen, out)
    return out


def board_body(sport, body, snap=None):
    """The board body as members get it: unchanged (the same object) with no hold on this sport; else one held copy per body
    object and hold generation. Fast path: an index row's own record bytes replaced in place; any row not found -> one parse."""
    h = holds_of(sport)
    if not h or not isinstance(body, (bytes, bytearray)):
        return body

    raw_index = (snap or {}).get("index")

    def make():
        index = raw_index
        if isinstance(index, dict) and not all(isinstance(a, str) and isinstance(b, str) for a, b in index):
            index = {(str(a), str(b)): x for (a, b), x in list(index.items())}     # Dota / CS2 ids may be numbers
        if isinstance(index, dict) and not any(k in index for k in h):
            return body                                # every held line left this board: nothing to hide on it
        out, missing = bytes(body), []
        for k, info in h.items():
            x = index.get(k) if isinstance(index, dict) else None
            if isinstance(index, dict) and x is None:
                continue                               # not on this board (never a full parse for a line that left)
            raw = x.get("rec") if isinstance(x, dict) else None
            if isinstance(raw, (bytes, bytearray)) and out.count(raw) == 1:
                rec = json.loads(raw)
                out = out.replace(raw, json.dumps(hide(rec, info), default=str, separators=(",", ":")).encode())
            else:
                missing.append(k)                      # CS2 / Dota index rows carry no record bytes: one parse
        if missing:
            try:
                doc = json.loads(out)
            except ValueError:
                return out
            hit = False
            for r in doc.get("records") or []:
                if isinstance(r, dict) and rkey(r) in h:
                    hide(r, h[rkey(r)])
                    hit = True
            if hit:
                out = json.dumps(doc, default=str, separators=(",", ":")).encode()
        return out
    return _cached(("board", sport), body, make)


def _card_prop(doc):
    """The prop (pkey) of a card doc: its own record (doc["record"], every card builder's shape), else the first embedded display
    record (breadth first, in document order - never a sibling record nested further down)."""
    own = doc.get("record") if isinstance(doc, dict) else None
    if isinstance(own, dict) and isinstance(own.get("scout"), dict) and isinstance(own.get("offer"), dict):
        return pkey(own)
    stack = collections.deque([doc])
    while stack:
        v = stack.popleft()
        if isinstance(v, dict):
            if isinstance(v.get("scout"), dict) and isinstance(v.get("offer"), dict) and isinstance(v.get("market"), dict):
                return pkey(v)
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return None


def _scrub_siblings(v, h):
    """A non-held card that NAMES held lines: an embedded display record of a held line is hidden; a books-table entry of a held
    line ({"platform", "row_id", "p_side", "grade", "scout_side"} - every card builder's "books" list) loses its chance, letter and
    side. -> how many were changed."""
    n = 0
    if isinstance(v, dict):
        if isinstance(v.get("scout"), dict) and isinstance(v.get("offer"), dict) and rkey(v) in h:
            hide(v, h[rkey(v)])
            return 1
        if "row_id" in v and "platform" in v and (str(v.get("platform")), str(v.get("row_id"))) in h:
            for k in _CARD_NULL + ("scout_side", "side", "lean"):
                if v.get(k) is not None:
                    v[k] = None
            return 1
        for x in v.values():
            n += _scrub_siblings(x, h)
    elif isinstance(v, list):
        for x in v:
            n += _scrub_siblings(x, h)
    return n


def _drop_rungs(v, lines):
    """Remove ladder rungs at the held lines -> how many were removed."""
    n = 0
    if isinstance(v, dict):
        for k, x in v.items():
            if k == "ladder" and isinstance(x, list):
                v[k] = [g for g in x if not (isinstance(g, dict) and g.get("line") in lines)]
                n += len(x) - len(v[k])
            else:
                n += _drop_rungs(x, lines)
    elif isinstance(v, list):
        for x in v:
            n += _drop_rungs(x, lines)
    return n


def card_body(sport, book, rid, body):
    """A line card's body: unchanged unless it is a held line's card (every chance, letter, stake and ladder rung removed) or
    another line's card of a prop with a held line (the held lines' ladder rungs removed). One copy per body and generation."""
    h = holds_of(sport)
    k = (str(book), str(rid))
    if not h or not isinstance(body, (bytes, bytearray)):
        return body
    if k not in h:
        names = set()
        for i in h.values():
            if i.get("player"):                        # both spellings a card body may use (ASCII-escaped or raw UTF-8)
                names.add(json.dumps(i["player"])[1:-1].encode())
                names.add(json.dumps(i["player"], ensure_ascii=False)[1:-1].encode("utf-8"))
        if not any(n and n in body for n in names):
            return body                                # no held player on this card: not parsed

    def make():
        try:
            doc = json.loads(body)
        except ValueError:
            return body
        if k in h:
            _scrub_doc(doc, {k: h[k]})
        else:
            lines = {i.get("line") for i in h.values() if i.get("prop") and i.get("prop") == _card_prop(doc)}
            n = _scrub_siblings(doc, h)                # the books table / embedded records naming a held line
            if lines:
                n += _drop_rungs(doc, lines)
            if not n:
                return body
        return json.dumps(doc, default=str, separators=(",", ":")).encode()
    return _cached(("card", sport, k[0], k[1]), body, make)


def gen():
    """The hold generation (None with the switch off): a parsed-board cache keyed on it re-parses once per hold change."""
    return _STATE["gen"] if enabled() else None


def hide_records(sport, recs):
    """The shared parsed board (workspace_books.records - extra-book tabs, EV, markets, DraftKings, distinct): held lines hidden in
    place, so a same-line copy on another app never carries the held chance or letter. No hold = the list untouched."""
    h = holds_of(sport)
    if h and isinstance(recs, list):
        for r in recs:
            if isinstance(r, dict) and isinstance(r.get("offer"), dict) and rkey(r) in h:
                hide(r, h[rkey(r)])
    return recs


def drop_legs(sport, legs):
    """Auto-build / Slip Studio pool: held lines are never a leg (the same list object with no hold on this sport)."""
    h = holds_of(sport)
    if not h or not legs:
        return legs
    return [g for g in legs if (str(g.get("book")), str(g.get("row_id"))) not in h]


# ---------------------------------------------------------------------------------------------- the run
def scheduler_state(ops):
    """-> ("busy" | "clear" | "unknown", detail). Busy while the sports scheduler runs grades-daily or model-forward (a running
    child has a pid in /api/sports/admin/ops scheduler.jobs)."""
    jobs = ((ops or {}).get("scheduler") or {}).get("jobs") if isinstance(ops, dict) else None
    if not isinstance(jobs, dict):
        return "unknown", "sports scheduler state unreadable"
    running = [j for j in GUARD_JOBS if isinstance(jobs.get(j), dict) and jobs[j].get("pid")]
    if running:
        return "busy", "sports job running: " + ", ".join(running)
    return "clear", ""


def read_ops(srv):
    """The sports ops document (one small admin read: a short-lived admin token minted by the one sports hook), or None."""
    try:
        import urllib.request
        import workspace_sports
        base = os.getenv("SPORTS_API_BASE", "").rstrip("/")
        token = workspace_sports.admin_token(srv)
        if not base.startswith("https://") or not token:
            return None
        req = urllib.request.Request(base + "/api/sports/admin/ops", headers={"Authorization": "Bearer " + token})

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=10) as r:
            raw = r.read(8 * 1024 * 1024 + 1)
        return None if len(raw) > 8 * 1024 * 1024 else json.loads(raw)
    except Exception:                                  # noqa: BLE001 - unreadable = unknown, never busy / clear
        return None


def snapshot_of(srv, sport):
    """(snapshot, None) or (None, why): the snapshot the sport's member board is served from (potd.board's reads)."""
    import workspace_api
    if sport not in workspace_api.read_sports():
        return None, "off"
    if sport == "cs2":
        return workspace_api.snapshot(srv), None
    if sport == "lol":
        return workspace_api._adapter("lol").snapshot(srv), None
    if sport in X_SPORTS and os.environ.get(f"SCOUT_{sport.upper()}_ENABLED") != "1":
        return None, "off"
    return workspace_api._adapter(sport).snapshot(srv, sport), None


def records_of(sport, snap):
    """Every display record of the snapshot index, one at a time (bytes decoded per row, never the whole body)."""
    import workspace_api
    for (book, rid), x in list(((snap or {}).get("index") or {}).items()):
        try:
            if sport == "cs2":
                rec = workspace_api.record_of(x)
            elif isinstance(x, dict) and "rec" in x:
                rec = x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])
            else:
                rec = x
        except (KeyError, TypeError, ValueError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("offer"), dict):
            o = rec["offer"]
            if o.get("platform") is None or o.get("offer_id") is None:
                rec = dict(rec, offer=dict(o, platform=o.get("platform") or book, offer_id=o.get("offer_id") or rid))
            yield rec


_BOARD_AT = re.compile(rb'"board_at":"([^"]{10,40})"')


def _body_board_at(body):
    """The board body's own board_at (CS2 / LoL snapshots carry no as_of; extreme_check reads the body's board_at), from its head
    only - never a parse of the body."""
    if not isinstance(body, (bytes, bytearray)):
        return None
    m = _BOARD_AT.search(bytes(body[:512]))
    return m.group(1).decode("ascii", "replace") if m else None


def _line_read_check(g, targets, snap, read, out):
    """NFL hot cards without a native forecast. Verify their own output,
    then inspect only eligibility on their exact source. A source ladder
    never stands in for a target ladder, price or native forecast."""
    index = snap["index"]
    first = index[targets[0]]
    fid = first.get("lf")
    if not isinstance(fid, str) or not fid or any(index[k].get("lf") != fid for k in targets):
        return "line_read_source_conflict"
    if len(targets) > 2:
        return "line_read_too_many"
    fields = ("e", "pid", "st", "scope", "model", "at")
    binding = tuple(first.get(k) for k in fields)
    if not all(binding) or binding[3:5] != ("full_game", "sm-1") or "|".join(binding[:4]) != g["prop"]:
        return "line_read_identity"

    def same(x):
        return tuple(x.get(k) for k in fields) == binding

    sources = [key for _, key, absent in sorted(g["options"])
               if not absent and index[key].get("fid") == fid and same(index[key])]
    if not sources:
        return "line_read_no_source"
    source = sources[0]
    line = index[source].get("l")
    if not _num(line) or any(index[k].get("l") != line for k in sources):
        return "line_read_source_line"
    at = snap.get("at")
    if not _num(at):
        at = _t(snap.get("as_of") or snap.get("board_at")).timestamp()
    if _t(first["at"]).timestamp() > at:
        return "line_read_clock"

    for key in [*targets, source]:
        x = index[key]
        if not same(x) or key != (x.get("p"), x.get("rid")):
            return "line_read_identity"
        code, doc = read(key)
        rec = doc.get("record") or {}
        pinned = x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])
        if code != 200 or rec != pinned or rkey(rec) != key or pkey(rec) != g["prop"] or rec.get("sport") != "nfl":
            return "line_read_card_mismatch"
        o, s = rec["offer"], rec["scout"]
        if (not x.get("rev") or o.get("revision") != x["rev"] or o.get("revision_kind") != "exact"
                or not _num(x.get("l")) or o.get("line") != x["l"] or not x.get("read_rev")
                or s.get("read_rev") != x["read_rev"] or s.get("model_version") != x["model"]
                or s.get("forecast_at") != x["at"]):
            return "line_read_revision"
        card = doc.get("sports_card")
        if key != source:
            if (x.get("fid") is not None or x["l"] == line or x.get("wh") or s.get("chance_withheld")
                    or _num(s.get("units")) and s["units"] > 0 or rec.get("slip_ok") is True
                    or not any(p >= P_MIN - 1e-12 for _, _, p in printed(rec))
                    or any(not _num(x.get(k)) or not 0 <= x[k] <= 1 or x[k] != s.get(field)
                           for k, field in (("po", "p_over"), ("pu", "p_under"), ("pp", "p_push")))
                    or abs(x["po"] + x["pu"] + x["pp"] - 1) > .0002):
                return "line_read_probability"
            ttl = 300 if key[0].split(":")[-1] in ("kalshi", "polymarket", "novig") else FRESH_S
            if (not o.get("seen_at") or not 0 <= at - _t(o["seen_at"]).timestamp() < ttl
                    or ("expires_at" in o and _t(o["expires_at"]).timestamp() <= at)):
                return "line_read_price_stale"
            if not isinstance(card, dict):
                return "line_read_missing_card"
            if doc.get("forecast") is not None or card.get("forecast") is not None:
                return "line_read_unexpected_card"
            if card.get("detail") is not None:
                detail = card["detail"]
                if isinstance(detail, dict) and (detail.get("bins") or detail.get("ladder")):
                    out["ladder_leak"] += 1
                return "line_read_unexpected_ladder"
            continue

        # workspace_sports.line_doc names the pinned forecast separately
        # from the cached player file. Both must identify the same version.
        meta = doc.get("forecast") or {}
        fc, detail = (card or {}).get("forecast") or {}, (card or {}).get("detail") or {}
        if (meta.get("id") != fid or meta.get("logged_at") != x["at"] or meta.get("model_version") != x["model"]
                or fc.get("at") != x["at"] or fc.get("model") != x["model"] or fc.get("line") != line
                or not isinstance(detail.get("ladder"), list)):
            return "line_read_forecast_mismatch"
        reasons = fc.get("reasons")
        if not isinstance(reasons, list) or any(not isinstance(r, str) for r in reasons):
            return "line_read_missing_reasons"
        if "outside_validated_population" in reasons:
            out["outside_validated_population"] += 1
            if len(out["examples"]) < 30:
                out["examples"].append({"key": list(targets[0]), "reason": "outside_validated_population"})
        elif len(reasons) >= 12:                       # workspace_sports._fc truncates at 12
            return "line_read_reasons_truncated"
    return None


LEAKS = ("ladder_leak", "outside_validated_population")


def _card_id(*what):
    return hashlib.blake2b(repr(what).encode("utf8", "surrogatepass"), digest_size=8).hexdigest()


def _keep_round(targets, track, done, leaks, out, now):
    """What this run read goes into the round. out["left"] = targets no run of the round has read: failed, or out of its time."""
    left, due, kept = 0, 0, {}
    for g in targets:
        why = g.get("why") or ()
        if g.get("done") and not why:
            done[g["id"]] = now
            continue
        if why or g.get("missed"):
            done.pop(g["id"], None)                    # read first at the next run
        if not why:
            why = leaks.get(g["prop_id"]) or ()        # it leaked, and was not read clean since: it still does
            for reason in why:
                out[reason] += 1
        if why:
            kept[g["prop_id"]] = list(why)
        open_ = not g.get("done") and not g.get("nothing") and g["id"] not in done
        left, due = left + open_, due + (open_ and g["due"])
    out["left"] = left
    track["read"] = dict(sorted(done.items(), key=lambda x: x[1])[-ROUND_KEEP:])
    track["leaks"] = kept
    if not due:                                        # one that fails only now was read in this round: it is due in the next one
        track["runs"] = 0


def card_checks(sport, snap, records, reader, *, limit=300, budget=90, track=None, now=None):
    """One representative per prop. Read pre-audit cards against their pinned snapshot.
    Never infer a clean card from a timeout, missing file or quota. No member-facing mutation.

    track: this league's round, kept from run to run and changed here: {"runs": since the last full one, "read": {card: when}, "leaks":
    {prop: reasons}}. The run starts with the cards that leaked, goes on with those the round has not reached and reads the others again
    with what is left of its time, the oldest first."""
    props = {}
    index = snap.get("index") or {}
    for r in records:
        sc, line = r.get("scout") or {}, r["offer"].get("line")
        code = hold_code(sc.get("hold"))
        hidden = bool(sc.get("chance_withheld")) or code == "price_old"
        hot = sport == "nfl" and any(p >= P_MIN - 1e-12 for _, _, p in printed(r))
        role = code in ("role_low", "role_high", "unsupported")
        g = props.setdefault(pkey(r), {"prop": pkey(r), "hidden": set(), "free": set(), "role": False, "tier": 5})
        g["role"] |= role
        key = rkey(r)
        x = index.get(key) or {}
        # workspace_sports.scout_at can price a line using a borrowed line read (fid=None).
        # sports_card only exposes forecast and detail when that exact card has a fid.
        no_ladder = "fid" in x and not x["fid"]
        rank = (not hot, hidden, {"prizepicks": 0, "underdog": 1}.get(key[0], 2),
                line if _num(line) else math.inf)
        g.setdefault("options", []).append((rank, key, no_ladder))
        if hidden:
            g["hidden"].add(line)
        elif not sports_hold(code) and any(_num(sc.get(k)) for k in ("p_over", "p_under")):
            g["free"].add(line)
        tier = 0 if role else 1 if hot else 2 if hidden and code != "price_old" else 3 if hidden else 5
        g["tier"] = min(g["tier"], tier)
        g["hot"] = g.get("hot", False) or hot
    targets = sorted((g for g in props.values() if g["tier"] < 5), key=lambda g: g["tier"])
    done, leaks = {}, {}
    if track is not None:
        done = {k: t for k, t in track["read"].items() if 0 <= now - t < ROUND_RUNS * every_s()}
        leaks = track["leaks"]
        for g in targets:                              # a prop that is held or printed another way than before is a new card to read
            g.update(prop_id=_card_id(g["prop"]), id=_card_id(g["prop"], g["tier"], g["hot"]))
            g["due"] = g["id"] not in done or g["prop_id"] in leaks
        targets.sort(key=lambda g: (g["prop_id"] not in leaks, done.get(g["id"], 0)))
    deadline = time.monotonic() + budget
    out = {"targets": len(targets), "read": 0, "failed": 0, "unread": 0, "ladder_leak": 0,
           "outside_validated_population": 0, "examples": [], "no_ladder": 0, "attempts": 0,
           "recovered": 0, "misses": {}, "skipped": 0}

    def inspect_card(key, g):
        code, doc = reader(*key, snap=snap)
        if code != 200 or rkey(doc["record"]) != key or pkey(doc["record"]) != g["prop"]:
            return "identity_or_status"
        card = doc.get("sports_card") or {}
        detail = card.get("detail")
        if not isinstance(detail, dict) or not isinstance(detail.get("ladder"), list):
            return "missing_detail"
        why = []
        if g["hot"]:
            reasons = (card.get("forecast") or {}).get("reasons")
            if not isinstance(reasons, list):
                return "missing_reasons"
            if "outside_validated_population" in reasons:
                why.append("outside_validated_population")
        for rung in detail["ladder"]:
            if rung.get("p_over") is None and rung.get("p_under") is None:
                continue
            line = rung["line"]
            if (doc["record"]["scout"].get("chance_withheld") or
                    (line not in g["free"] and (line in g["hidden"] or (sport == "nfl" and g["role"])))):
                why.append("ladder_leak")
                break
        g["why"] = why
        for reason in why:
            out[reason] += 1
            if len(out["examples"]) < 30:
                out["examples"].append({"key": list(key), "reason": reason})
        return None

    # Give each target one attempt before retries. No unbounded reads on a long alternate ladder.
    pending, borrowed = [], []
    out["line_read_checked"] = 0
    for g in targets:
        options = [key for rank, key, absent in sorted(g["options"]) if not absent and (not g["hot"] or not rank[0])]
        if not options:
            if g["hot"]:
                hot = [key for rank, key, _ in g["options"] if not rank[0]]
                if hot and any(index.get(key, {}).get("lf") for key in hot):
                    borrowed.append((g, hot))
                    continue
                out["failed"] += 1
                out["misses"]["hot_no_forecast"] = out["misses"].get("hot_no_forecast", 0) + 1
            else:
                out["no_ladder"] += 1
                g["nothing"] = True
            continue
        pending.append((g, options))
    # Native checks and retries keep their full priority. Never add to the
    # existing card/time budgets, or count a partly checked group as read.
    class NoBudget(Exception):
        pass

    def read_link(key):
        if out["attempts"] >= limit or time.monotonic() >= deadline or not enabled():
            raise NoBudget
        out["attempts"] += 1
        try:
            return reader(*key, snap=snap)
        finally:
            if PAUSE_S:
                time.sleep(0.1)

    phases = [(False, pending, borrowed)]
    if track is not None:                              # what this round has read comes after everything it has not, second tries included
        phases = [(old, *([x for x in group if x[0]["due"] is not old] for group in (pending, borrowed))) for old in (False, True)]
    for old, pending, borrowed in phases:
        tries = [(n, *x) for n in range(3) for x in pending]
        if old:                                        # read before in this round: a miss gets its other tries before the next card
            tries = [(n, *x) for x in pending for n in range(3)]
        for attempt, g, options in tries:
            if attempt >= len(options) or g.get("done"):
                continue
            if time.monotonic() >= deadline or not enabled() or out["attempts"] >= limit:
                break
            out["attempts"] += 1
            try:
                miss = inspect_card(options[attempt], g)
            except Exception:
                miss = "read_error"
            g["missed"] = bool(miss)
            if miss:
                out["misses"][miss] = out["misses"].get(miss, 0) + 1
                if not attempt:
                    out["failed"] += 1
            else:
                g["done"] = True
                out["read"] += 1
                if attempt:
                    out["recovered"] += 1
                    out["failed"] -= 1
            if PAUSE_S:
                time.sleep(0.1)
        for g, hot in borrowed:
            leaked = out["ladder_leak"], out["outside_validated_population"]
            try:
                if out["attempts"] + min(3, len(hot) + 1) > limit:
                    raise NoBudget
                miss = _line_read_check(g, hot, snap, read_link, out)
                if time.monotonic() >= deadline or not enabled():
                    raise NoBudget
            except NoBudget:
                miss = "line_read_budget"
            except Exception:
                miss = "line_read_error"
            g["why"] = [k for k, n in zip(LEAKS, leaked) if out[k] > n]
            if miss:
                out["misses"][miss] = out["misses"].get(miss, 0) + 1
                if miss != "line_read_budget":
                    out["failed"] += 1
                    g["missed"] = True
            else:
                g["done"] = True
                out["read"] += 1
                out["line_read_checked"] += 1
    out["unread"] = len(targets) - out["read"] - out["no_ladder"]
    out["skipped"] = out["unread"] - out["failed"]
    if track is not None:
        _keep_round(targets, track, done, leaks, out, now)
    return out


def health_checks(ops, capture, memory, now):
    """Only return identifiers and counts. Never include raw worker errors or request data."""
    issues = []
    if scheduler_state(ops)[0] == "unknown":
        issues.append("sports_ops_unread")
    else:
        if ops.get("scheduler_alive") is False:
            issues.append("sports_scheduler_stopped")
        if ops.get("draining"):
            issues.append("sports_draining")
        for name, job in ops["scheduler"]["jobs"].items():
            if isinstance(job, dict) and job.get("enabled") is not False and job.get("failures_in_a_row"):
                issues.append("sports_job_failed:" + str(name)[:80])
        for a in ops.get("alerts") or []:
            if isinstance(a, dict) and a.get("level") == "page":
                issues.append("sports_page:" + str(a.get("code"))[:80])
    if capture is None:
        issues.append("capture_unread")
    else:
        st = capture.get("status") or {}
        if not (capture.get("supervisor") or {}).get("running"):
            issues.append("capture_supervisor_not_running")
        if (st.get("capture") or {}).get("last_error"):
            issues.append("capture_last_error")
        try:
            age = now - _t(st["last_pass"]["finished_at"]).timestamp()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            age = None
        if age is None or not -300 <= age <= 5400:
            issues.append("capture_stale")
    kills = (memory.get("container_events") or {}).get("oom_kill")
    if kills is None:
        issues.append("container_oom_unread")
    elif kills:
        issues.append("container_oom_kills:" + str(kills))
    return sorted(set(issues))


def service_checks(ops, now):
    try:
        import dota_forecast_worker
        capture = dota_forecast_worker.admin_status()
    except Exception:
        capture = None
    try:
        import membudget
        return health_checks(ops, capture, membudget.process_memory(), now)
    except Exception:
        return ["health_check_failed"]


def empty_board_reason(sport, snap, now):
    """Never infer market availability from the index alone. An empty board never releases a prior hold."""
    if not snap:
        return "no_snapshot"
    raw = snap.get("body")
    if not isinstance(raw, bytes) or len(raw) > 128 * 1024:
        return "unverified_body"
    try:
        doc = json.loads(raw)
        if doc.get("sport") != sport or doc.get("records") != [] or (doc.get("coverage") or {}).get("current_offers"):
            return "index_mismatch"
        feeds = doc.get("feeds")
        if not isinstance(feeds, dict) or not feeds or not all(
                f.get("state") == "ok" and -300 <= now - _t(f["at"]).timestamp() <= DOTA_FEED_MAX_S
                for f in feeds.values()):
            return "feeds_unverified"
    except (ValueError, TypeError, KeyError, OSError, OverflowError, AttributeError):
        return "unverified_body"
    return "empty_board_fresh_feeds"


def run_once(srv, now=None, snapshots=None, *, ops=None):
    """One audit of every sport. snapshots: {sport: snapshot or None} for tests (else read live). -> the run's record."""
    if not enabled():
        return None
    _load()
    now = now or time.time()
    with _LOCK:
        if _STATE["running"]:
            return None
        _STATE["running"] = True
    t0 = time.monotonic()
    per, unread, changed, new_keys = {}, [], False, []
    health = service_checks(ops, now) if snapshots is None else []
    cards = {}
    try:
        if not rounds_on():
            _STATE["rounds"] = {}
        for sport in SPORTS:
            try:
                if snapshots is not None:
                    snap, off = snapshots.get(sport), None if sport in snapshots else "off"
                else:
                    snap, off = snapshot_of(srv, sport)
                if off:
                    per[sport] = {"state": "off"}
                    _STATE["rounds"].pop(sport, None)
                    continue
                if not snap or not snap.get("index"):
                    reason = empty_board_reason(sport, snap, now)
                    empty = reason == "empty_board_fresh_feeds"
                    if not empty:
                        unread.append(sport)
                    else:
                        _STATE["rounds"].pop(sport, None)   # no line, no card to read
                    per[sport] = {"state": "empty" if empty else "unread", "reason": reason,
                                  "kept_holds": len(holds_of(sport))}
                    continue
                board_at = snap.get("as_of") or snap.get("board_at") or _body_board_at(snap.get("body"))
                res = audit_records(sport, records_of(sport, snap), board_at if isinstance(board_at, str) else None,
                                    kept=holds_of(sport))
                if sport in CW_LEAGUES and snapshots is None:
                    track = None
                    if rounds_on():
                        track = _STATE["rounds"].setdefault(sport, {"runs": 0, "read": {}, "leaks": {}})
                        track["runs"] += 1
                    try:
                        from functools import partial
                        import workspace_sports
                        cards[sport] = card_checks(sport, snap, records_of(sport, snap),
                                                   partial(workspace_sports.line_doc, srv, sport), track=track, now=now)
                    except Exception:
                        health.append(sport + "_cards_unread")
                if sport == "dota":
                    res["counts"]["dota_fail"] = len(dota_failures(snap.get("feeds"), res["dota_health"], now))
                    res["report"]["dota_fail"] = dota_failures(snap.get("feeds"), res["dota_health"], now)
            except Exception as e:                     # noqa: BLE001 - one sport's failure keeps that sport's holds
                unread.append(sport)
                per[sport] = {"state": "error", "error": f"{type(e).__name__}: {str(e)[:160]}",
                              "kept_holds": len(holds_of(sport))}
                continue
            old = holds_of(sport)
            stamp = _iso(now)
            nh = {}
            for k, info in res["holds"].items():
                nh[k] = dict(info, since=(old.get(k) or {}).get("since") or stamp, seen=stamp)
                if k not in old:
                    new_keys.append([sport, *k])
            present = {(str(a), str(b)) for a, b in (snap.get("index") or {})}
            absent = 0
            for k, info in old.items():
                if k in nh or k in present:
                    continue                           # read on this board: released only because it read clean
                try:
                    seen = _t(info.get("seen") or info.get("since")).timestamp()
                except Exception:                      # noqa: BLE001
                    seen = now
                if now - seen < ABSENT_KEEP_S:
                    nh[k] = info                       # not on this read: kept (a line that comes back is still held)
                    absent += 1
            released = [list(k) for k in old if k not in nh]
            with _LOCK:
                if set(nh) != set(old) or any(nh[k].get("hide_as") != old[k].get("hide_as") for k in nh if k in old):
                    changed = True
                if nh:
                    _STATE["holds"][sport] = nh
                else:
                    _STATE["holds"].pop(sport, None)
            per[sport] = {"state": "read", "rows": res["rows"], "held": len(nh), "kept_absent": absent, "new": sum(1 for k in nh if k not in old),
                          "released": released[:60], "counts": res["counts"], "report": res["report"]}
    finally:
        with _LOCK:
            _STATE["running"] = False
    with _LOCK:
        if changed:
            _STATE["gen"] += 1
            _CACHE.clear()
        entry = {"at": _iso(now), "version": VERSION, "seconds": round(time.monotonic() - t0, 1), "unread": unread,
                 "held": sum(len(v) for v in _STATE["holds"].values()), "new_holds": new_keys[:60],
                 "clean": not unread and not health and not any(_STATE["holds"].values())
                          and not any(c.get("left", c["unread"]) or c["failed"] or c["ladder_leak"] or c["outside_validated_population"] for c in cards.values())
                          and not per.get("dota", {}).get("counts", {}).get("dota_fail"),
                 "health": health, "cards": cards,
                 "not_checked": ["NBA / NFL period-listing rows", "external outages and Render restart history"],
                 "guard": _STATE.get("guard"), "sports": per}
        _STATE["last"] = entry
        _STATE["last_run_at"] = now
        _STATE["history"] = (_STATE["history"] + [{k: entry[k] for k in ("at", "held", "unread", "clean", "seconds")}
                                                  | {"new": len(new_keys)}])[-HISTORY_KEEP:]
    _save()
    _append_log({k: v for k, v in entry.items() if k != "sports"} | {"sports": {sp: {k: v for k, v in d.items() if k != "report"}
                                                                                for sp, d in per.items()}})
    return entry


def due(now, last_run_at, started_at):
    """The next wall-clock time an audit is due: FIRST_S after the start when none ran yet (or the saved one is older than a
    period), else the saved last run + EVERY_S."""
    first = started_at + first_s()
    if not isinstance(last_run_at, (int, float)):
        return first
    return max(first if last_run_at + every_s() <= started_at else 0.0, last_run_at + every_s())


def tick(srv, now=None, ops_reader=read_ops):
    """One scheduler step -> "off" | "wait" | "busy" | "unknown" | "ran". Never runs while grades-daily / model-forward run."""
    if not enabled():
        return "off"
    _load()
    now = now or time.time()
    nxt = _STATE.get("next_at")
    if nxt is None:
        nxt = _STATE["next_at"] = due(now, _STATE["last_run_at"], _STATE.get("started_at") or now)
    if now < nxt:
        return "wait"
    ops = ops_reader(srv)
    state, why = scheduler_state(ops)
    if state == "busy" or (state == "unknown" and _STATE["deferred"] < UNKNOWN_MAX_DEFERS):
        _STATE["deferred"] += 1
        _STATE["guard"] = {"state": state, "why": why, "at": _iso(now), "deferred": _STATE["deferred"]}
        _STATE["next_at"] = now + DEFER_S
        return state
    _STATE["guard"] = {"state": state, "why": why or "clear", "deferred": _STATE["deferred"],
                       **({"note": "ran with the sports scheduler state unreadable"} if state == "unknown" else {})}
    _STATE["deferred"] = 0
    try:
        run_once(srv, now, ops=ops)
    finally:
        _STATE["next_at"] = (_STATE["last_run_at"] or now) + every_s()
    return "ran"


def forever(srv, ready=lambda: True, sleep=time.sleep):
    while not ready():
        sleep(10)
    _STATE.setdefault("started_at", time.time())
    while enabled():
        try:
            tick(srv)
        except Exception:                              # noqa: BLE001 - the thread never dies; the next tick tries again
            import traceback
            traceback.print_exc()
        sleep(30)


def start(srv, ready=lambda: True):
    """Start the audit thread (SCOUT_SELF_AUDIT=0: nothing starts, nothing is read or written)."""
    if not enabled():
        return None
    with _LOCK:
        t = _STATE.get("thread")
        if t is not None and t.is_alive():
            return t
        _STATE["started_at"] = time.time()
        t = _STATE["thread"] = threading.Thread(target=forever, args=(srv, ready), daemon=True, name="self-audit")
    t.start()
    return t


def status():
    """The owner record (admin only): the switch, schedule, guard, holds and the last run's report."""
    if not enabled():
        return {"enabled": False, "switch": "SCOUT_SELF_AUDIT=0"}
    _load()
    with _LOCK:
        return {"enabled": True, "version": VERSION, "every_s": every_s(),
                "last_run_at": _iso(_STATE["last_run_at"]) if isinstance(_STATE["last_run_at"], (int, float)) else None,
                "next_at": _iso(_STATE["next_at"]) if isinstance(_STATE.get("next_at"), (int, float)) else None,
                "running": _STATE["running"], "guard": _STATE.get("guard"),
                "overdue": time.time() - (_STATE["last_run_at"] if isinstance(_STATE["last_run_at"], (int, float))
                                          else _STATE.get("started_at") or time.time()) > 2 * every_s(),
                "holds": {sp: sorted(v.values(), key=lambda r: (r.get("player") or "", str(r.get("stat"))))
                          for sp, v in _STATE["holds"].items()},
                "held": sum(len(v) for v in _STATE["holds"].values()), "last": _STATE["last"], "history": _STATE["history"],
                "rounds": {sp: r["runs"] for sp, r in dict(_STATE["rounds"]).items()} if rounds_on() else {}, "round_runs": ROUND_RUNS}
