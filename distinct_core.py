"""distinct-1220 (owner Dec 20, "do what they did better while also have our own distinct features available"; WAVE_B_SPEC.md
section 4, D-N1 / D-N5 / D-N6 / D-N7 / D-N9 / D-N15): the Prop Grader-only features that live in Slip, My picks and the Genie.

Pure functions only: no I/O, no grader, no sport package, no lol import. distinct_api.py feeds them the shared board records
(workspace_books.records: the same parsed copy the board serves) and the member's own receipts, and caches what they return.
Nothing here changes a grade, a chance, a side, a projection, a stake or a receipt: every number is read from a saved board record
or a saved receipt and printed as it is (chances to 0.1%).

Board record shape read here (workspace_api.record_of and the sports adapters, the board's own JSON): sport, event {id, label,
start_utc, lock_utc}, player {name, key, team, role}, market {stat, stat_label, period, period_label, line_type}, offer {platform,
platform_label, offer_id, line, revision}, scout {side, grade, p_over, p_under, shown?, chance_withheld?, hold?, letter_held?}.

Member copy rules (tests/test_distinct_1220.py greps every string this module can print): count facts, no warning words, no
outcome or money totals, "Lean Over/Under" below a letter, no hedge or status labels, no gendered pronouns."""
import hashlib
import json
import math
import re
from datetime import datetime, timezone

VERSION = "distinct-1220"
SIDE = {"over": "Over", "under": "Under"}
SIDES_PLURAL = {"over": "Overs", "under": "Unders"}
PLATFORM_LABEL = {"prizepicks": "PrizePicks", "underdog": "Underdog"}


# ---------------------------------------------------------------------------------------------------------------- helpers

def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def pct1(p):
    """A chance to 0.1%; None stays None (a missing chance is never 0)."""
    return f"{p * 100:.1f}%" if num(p) else None


def line_txt(v):
    if not num(v):
        return "—"
    r = round(float(v), 2)
    return str(int(r)) if r == int(r) else ("%.2f" % r).rstrip("0").rstrip(".")


def norm(s):
    return " ".join(str(s or "").lower().split())


def ts(s):
    if num(s):
        return float(s)
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def _lt(m):
    lt = (m or {}).get("line_type")
    return lt if lt in ("goblin", "demon") else "standard"


def lock_of(rec):
    ev = rec.get("event") or {}
    return ts(ev.get("lock_utc") or ev.get("start_utc"))


def ident(rec):
    """One offered market, whatever its offer id or line: sport, app, event, player, stat, period, line type."""
    m, ev, pl, of = rec.get("market") or {}, rec.get("event") or {}, rec.get("player") or {}, rec.get("offer") or {}
    return (rec.get("sport"), of.get("platform"), str(ev.get("id")), norm(pl.get("key") or pl.get("name")), norm(m.get("stat")),
            norm(m.get("period")), _lt(m))


def label_ident(sport, platform, player, stat_label, period_label, matchup, line_type):
    """The same market named by the labels a receipt saved (payload player / stat_label / period_label / matchup)."""
    return (sport, platform, norm(player), norm(stat_label), norm(period_label), norm(matchup),
            line_type if line_type in ("goblin", "demon") else "standard")


def rec_label_ident(rec):
    m, ev, pl, of = rec.get("market") or {}, rec.get("event") or {}, rec.get("player") or {}, rec.get("offer") or {}
    return label_ident(rec.get("sport"), of.get("platform"), pl.get("name"), m.get("stat_label"), m.get("period_label"),
                       ev.get("label"), _lt(m))


class Board:
    """One sport's board records indexed for exact lookups (built once per board body by the caller and kept)."""

    def __init__(self, records):
        self.by_offer, self.by_ident, self.by_label, self.events = {}, {}, {}, {}
        for r in records or ():
            of = r.get("offer") or {}
            if not of.get("platform") or of.get("offer_id") is None:
                continue
            self.by_offer[(of["platform"], str(of["offer_id"]))] = r
            self.by_ident.setdefault(ident(r), []).append(r)
            self.by_label.setdefault(rec_label_ident(r), []).append(r)
            ev = r.get("event") or {}
            self.events.setdefault((of["platform"], norm(ev.get("label"))), 0)
            self.events[(of["platform"], norm(ev.get("label")))] += 1

    @staticmethod
    def _one(rows, line=None):
        """The one row of a market: the row at `line` when there is one, else the only row; several lines and none at `line` = None
        (an alternate ladder never guesses which line the member meant)."""
        if not rows:
            return None
        if line is not None:
            at = [r for r in rows if num((r.get("offer") or {}).get("line")) and float(r["offer"]["line"]) == float(line)]
            if len(at) == 1:
                return at[0]
        return rows[0] if len(rows) == 1 else None


def scout_side(rec):
    s = (rec or {}).get("scout") or {}
    return s.get("side") if s.get("side") in SIDE else None


def printed_chance(rec, side):
    """The chance the board prints for `side`: the excl_push basis when the record carries one, else the raw saved chance.
    None when the board withholds the chance (a held line prints no %)."""
    s = (rec or {}).get("scout") or {}
    if s.get("chance_withheld") or side not in SIDE:
        return None
    d = s.get("shown")
    if isinstance(d, dict) and d.get("basis") == "excl_push":
        v = d.get("p_over" if side == "over" else "p_under")
    else:
        v = s.get("p_over" if side == "over" else "p_under")
    return v if num(v) and 0 <= v <= 1 else None


def letter(rec):
    """The letter the board shows on Grader's side, or None (Lean, held or contained)."""
    s = (rec or {}).get("scout") or {}
    if s.get("letter_held") or s.get("hold") or s.get("chance_withheld"):
        return None
    g = s.get("grade")
    return g if isinstance(g, str) and re.match(r"^[A-F][+-]?$", g) else None


def std_note(rec):
    """std-1: "Graded at 6.5 \u00b7 C" on another line than the prop's standard one, which has no letter and no Lean of its own; else None."""
    s = (rec or {}).get("scout") or {}
    return (s.get("hold") or {}).get("short") if s.get("std") else None


def read_text(rec):
    """Grader's read in member words: "B+ Under · 66.1%", "Lean Over · 54.2%", "Under" (no chance printed when withheld)."""
    side = scout_side(rec)
    if not side:
        return None
    g, p = letter(rec), printed_chance(rec, side)
    head = f"{g} {SIDE[side]}" if g else f"Lean {SIDE[side]}"
    if (rec.get("scout") or {}).get("chance_withheld") or std_note(rec):
        head = SIDE[side]
    return head + (f" · {pct1(p)}" if p is not None else "")


# ---------------------------------------------------------------------------------------------------------------- D-N5 slip check

LINE_TYPES = ("standard", "goblin", "demon")


def resolve_leg(leg, board, now, feeds_ok=None):
    """A slip leg against its sport's board. -> (record now or None, state). state: "same" (the line the member added), "moved"
    (same market, another line or offer now), "gone" (the app no longer lists the market), "started", "unknown" (nothing definite:
    no board, an alternate ladder with no row at the member's line, or a missing row while that app's feed is not fresh and ok).
    review-1220: a leg without its line type is looked up across every line type (a goblin / demon leg never resolves to the
    standard row); "gone" needs feeds_ok(sport, book) True (the watch_events rule) and no row of that market in any line type."""
    if board is None:
        return None, "unknown"
    rec = board.by_offer.get((leg.get("book"), str(leg.get("row_id"))))
    rows = []
    if rec is None and leg.get("event_id") and leg.get("player_key") and leg.get("stat"):
        lt = leg.get("line_type")
        types = (lt if lt in ("goblin", "demon") else "standard",) if lt in LINE_TYPES else LINE_TYPES
        head = (leg.get("sport"), leg.get("book"), str(leg["event_id"]), norm(leg["player_key"]), norm(leg["stat"]), norm(leg.get("period")))
        by_type = [board.by_ident.get(head + (t,)) or [] for t in types]
        with_rows = [r for r in by_type if r]
        rows = [r for rs in with_rows for r in rs]
        if len(with_rows) == 1:
            rec = Board._one(with_rows[0], leg.get("line"))
        elif with_rows:                             # several line types and no line type sent: only an exact row at the member's line
            at = [r for r in rows if num((r.get("offer") or {}).get("line")) and num(leg.get("line")) and float(r["offer"]["line"]) == float(leg["line"])]
            rec = at[0] if len(at) == 1 else None
    if rec is None:
        if hasattr(board, "unread") and board.unread((leg.get("book"), str(leg.get("row_id")))):
            return None, "unknown"
        if rows:                                    # the market is listed, which line is the member's is not definite
            return None, "unknown"
        ok = feeds_ok is not None and feeds_ok(leg.get("sport"), leg.get("book"))
        return None, ("gone" if ok else "unknown")
    if hasattr(board, "seen"):                      # et-1: Grader's side, grade and chance as the board shows them
        rec = board.seen(rec)
    lk = lock_of(rec)
    if lk is not None and lk <= now:
        return rec, "started"
    ln = (rec.get("offer") or {}).get("line")
    if num(ln) and num(leg.get("line")) and float(ln) != float(leg["line"]):
        return rec, "moved"
    return rec, "same"


def _pair_leg(rec, side):
    """The slip_modes pair-table leg of a board record (role and team from the board, never guessed)."""
    import slip_quality as sq
    m, pl = rec.get("market") or {}, rec.get("player") or {}
    return {"sport": rec.get("sport"), "event": str((rec.get("event") or {}).get("id")), "period": m.get("period"), "stat": m.get("stat"),
            "stat_label": m.get("stat_label") or m.get("stat"), "team": sq.slip_team(rec), "role": pl.get("role") or "", "side": side,
            "player": pl.get("name") or ""}


def slip_facts(legs, boards, table, now=None, feeds_ok=None):
    """The slip check + "Explain this slip" for one slip. legs: [{sport, book, row_id, side, line, event_id?, player_key?, stat?,
    period?, line_type?, player?}] in the member's order. boards: {sport: Board or None}. table: the slip_modes pair table or None.
    feeds_ok(sport, book): True only when that app's feed is fresh and answering (a missing line is "gone" only then).
    -> {"legs": [...], "balance": [...], "pairs": [...], "rechecks": [...], "summary": [...], "strongest": {...}|None,
    "unresolved": n, "notes": {"pairs": text|None, "rechecks": text|None}}. Count facts only: no number here is new; each chance
    is the board's printed chance at the line on the board. review-1220: the "nothing to report" sentences come from here (notes),
    only when they are true for every leg: a leg with state "unknown" is never described as unchanged or unpaired."""
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    out_legs, pair_legs = [], []
    for i, l in enumerate(legs):
        rec, state = resolve_leg(l, boards.get(l.get("sport")), now, feeds_ok)
        side = l.get("side")
        g_side = scout_side(rec) if rec else None
        m, pl, ev, of = ((rec or {}).get(k) or {} for k in ("market", "player", "event", "offer"))
        f = {"i": i, "sport": l.get("sport"), "player": pl.get("name") or l.get("player") or "", "side": side, "line": l.get("line"),
             "stat_label": m.get("stat_label") or l.get("stat_label") or "", "period_label": m.get("period_label") or "",
             "platform_label": of.get("platform_label") or PLATFORM_LABEL.get(l.get("book"), l.get("book")), "event_label": ev.get("label") or "",
             "team": pl.get("team") or l.get("team") or "", "state": state, "line_now": of.get("line") if rec else None,
             "grader_side": g_side, "on_side": bool(g_side) and g_side == side, "letter": letter(rec) if rec else None,
             **({"std": std_note(rec)} if std_note(rec) else {}),
             "chance": printed_chance(rec, g_side) if rec and g_side else None, "read": read_text(rec) if rec else None,
             "event": str(ev.get("id")) if rec else (str(l.get("event_id")) if l.get("event_id") else None)}
        out_legs.append(f)
        pair_legs.append(_pair_leg(rec, side) if rec else None)
    n = len(out_legs)
    balance = []
    by_side = {s: [f for f in out_legs if f["side"] == s] for s in SIDE}
    # same side in one match
    matches = {}
    for f in out_legs:
        if f["event"]:
            matches.setdefault((f["sport"], f["event"]), []).append(f)
    for (sport, ev), fs in matches.items():
        for s in SIDE:
            same = [f for f in fs if f["side"] == s]
            if len(same) >= 2:
                where = same[0]["event_label"]
                balance.append({"code": "same_match_side", "legs": [f["i"] for f in same],
                                "text": f"{len(same)} {SIDES_PLURAL[s]} in one match" + (f" ({where})" if where else "") + "."})
    n_matches = len({(f["sport"], f["event"]) for f in out_legs if f["event"]})
    for s in SIDE:
        k = len(by_side[s])
        if n >= 3 and k >= n - 1 and k >= 3:
            across = f" across {n_matches} {'match' if n_matches == 1 else 'matches'}" if n_matches else ""
            balance.append({"code": "one_side", "legs": [f["i"] for f in by_side[s]],
                            "text": (f"All {n} legs are {SIDES_PLURAL[s]}" if k == n else f"{k} of {n} legs are {SIDES_PLURAL[s]}") + across + "."})
    teams = {}
    for f in out_legs:
        if f["team"]:
            teams.setdefault((f["sport"], norm(f["team"])), []).append(f)
    for (_, _t), fs in teams.items():
        if len(fs) >= 2:
            balance.append({"code": "same_team", "legs": [f["i"] for f in fs], "text": f"{len(fs)} legs from one team ({fs[0]['team']})."})
    players = {}
    for f in out_legs:
        if f["player"]:
            players.setdefault((f["sport"], norm(f["player"])), []).append(f)
    for (_, _p), fs in players.items():
        if len(fs) >= 2:
            balance.append({"code": "same_player", "legs": [f["i"] for f in fs], "text": f"{fs[0]['player']} is on this slip {len(fs)} times."})
    against = [f for f in out_legs if f["grader_side"] and not f["on_side"]]
    if against:
        balance.append({"code": "against", "legs": [f["i"] for f in against],
                        "text": f"{len(against)} of {n} legs {'is' if len(against) == 1 else 'are'} against Grader's side."})
    # pairs (same game only), from the measured pair table
    pairs = []
    for i in range(n):
        for j in range(i + 1, n):
            a, b = pair_legs[i], pair_legs[j]
            if not a or not b or a["sport"] != b["sport"] or a["event"] != b["event"]:
                continue
            kind, row = (table.relation(a, b) if table is not None else (None, None))
            if kind == "for":
                import slip_modes as sm
                pairs.append({"kind": "for", "legs": [i, j], "text": sm.pair_text(a, b)})
            elif kind == "against":
                pairs.append({"kind": "against", "legs": [i, j],
                              "text": f"{a['player']} {SIDE[a['side']]} and {b['player']} {SIDE[b['side']]} are measured as pulling against each other."})
            elif a["side"] != b["side"]:
                pairs.append({"kind": "none", "legs": [i, j],
                              "text": f"{a['player']} {SIDE[a['side']]} and {b['player']} {SIDE[b['side']]} share a match on opposite sides, with no measured pair."})
            else:
                pairs.append({"kind": "none", "legs": [i, j],
                              "text": f"{a['player']} and {b['player']} share a match: their results can move together."})
    rechecks = []
    for f in out_legs:
        who = f"{f['player']} {SIDE.get(f['side'], '')} {line_txt(f['line'])}".strip()
        if f["state"] == "same":
            continue
        if f["state"] == "moved":
            t = f"{who}: line now {line_txt(f['line_now'])}" + (f" · Grader {f['read']}" if f["read"] else "") + "."
        elif f["state"] == "gone":
            t = f"{who}: {f['platform_label']} no longer lists this line."
        elif f["state"] == "started":
            t = f"{who}: the match has started."
        else:                                       # no board read for this sport right now: nothing is said (Track rechecks it)
            continue
        rechecks.append({"leg": f["i"], "state": f["state"], "text": t})
    same = sum(1 for f in out_legs if f["state"] == "same")
    on = sum(1 for f in out_legs if f["on_side"])
    graded = sum(1 for f in out_legs if f["grader_side"])
    summary = [f"{n} {'leg' if n == 1 else 'legs'} across {n_matches} {'match' if n_matches == 1 else 'matches'}"
               + (f" · Grader's side on {on} of {graded}" if graded else "") + "."]
    if same == n and n:
        summary.append(f"All {n} lines are as you added them." if n > 1 else "The line is as you added it.")
    best = max((f for f in out_legs if f["on_side"] and f["chance"] is not None and f["state"] in ("same", "moved")),
               key=lambda f: f["chance"], default=None)
    strongest = None
    # review-1220: "strongest leg here" only when every leg was read (an unread leg could be the strongest)
    if best is not None and n > 1 and not any(f["state"] == "unknown" for f in out_legs):
        strongest = {"leg": best["i"], "text": f"Grader's strongest leg here: {best['player']} {SIDE[best['side']]} {line_txt(best['line_now'] if best['state'] == 'moved' else best['line'])}"
                     f" {best['stat_label']} · {best['read']}."}
    unresolved = sum(1 for p in pair_legs if p is None)          # no board row now (gone or unknown): its pairs are not known
    unknown = sum(1 for f in out_legs if f["state"] == "unknown")
    notes = {"pairs": None if pairs else ("No two legs here share a match: each leg stands on its own read." if not unresolved
                                           else "No measured pair among these legs."),
             "rechecks": None if rechecks or unknown else (summary[1] if len(summary) > 1 else None)}
    return {"version": VERSION, "legs": out_legs, "balance": balance, "pairs": pairs, "rechecks": rechecks, "summary": summary,
            "strongest": strongest, "unresolved": unknown, "notes": notes}


# ---------------------------------------------------------------------------------------------------------------- Genie (slip)

GENIE_TOPICS = (                                  # a word counts from its start: "changes" is change, "remove" is not move, "close" is not lose
    ("same_match", ("same game", "same match", "same event", "share a game", "share a match", "one game", "one match")),
    ("pairs", ("together", "pair", "correl", "why these", "link")),
    ("risk", ("risk", "sink", "wrong", "worry", "lose", "exposure", "balance", "danger", "same team", "one team", "same player")),
    ("weakest", ("weakest", "weak", "worst", "drop", "cut", "swap", "replace", "remove", "lowest", "riskiest")),
    ("changed", ("change", "changed", "moved", "move", "still", "recheck", "since", "line now")),
    ("strongest", ("strongest", "best", "like most", "favorite", "favourite", "top leg", "confident", "safest")),
    ("overview", ("overview", "summary", "breakdown", "overall", "check this slip", "grade this slip", "how does this slip", "rate this slip")),
)
_TOPIC_RE = {name: re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + ")") for name, words in GENIE_TOPICS}
GENIE_ABOUT = {                                   # one line per topic for genie_ai.pick: our own text, never the slip
    "same_match": "whether any of the picks are in the same game or match",
    "pairs": "whether the picks fit together, help or work against each other",
    "risk": "what could go wrong, how one-sided or exposed the slip is",
    "weakest": "the worst pick, the one to drop, swap or replace",
    "changed": "whether a line moved, was pulled or started since the picks were added",
    "strongest": "the best pick, the one Grader likes most",
    "overview": "the slip as a whole: a summary, whether it is any good, a grade for it",
}
GENIE_SUGGESTIONS = ("Why do these legs go together?", "What could sink this slip?", "Which leg is weakest?",
                     "Which leg does Grader like most?")
GENIE_HELP = ("I answer about this slip from Grader's saved board data only: how the legs go together, where the slip leans, "
              "what changed since you added them, and Grader's strongest or weakest leg.")
GENIE_PERSONA_HELP = "🧞 That wish is outside my lamp. " + GENIE_HELP
GENIE_OPEN = {"same_match": "🧞 Who shares a match here.", "pairs": "🧞 How these legs go together.", "risk": "🧞 Where this slip leans.", "weakest": "🧞 The lowest-chance leg on this slip.",
              "changed": "🧞 What the board says now.", "strongest": "🧞 Grader's favourite leg on this slip.",
              "overview": "🧞 The full read on this slip."}


def weakest_leg(facts):
    """The live leg Grader is most against, else the one with the lowest chance; only when every leg was read. A leg without a printed chance is never it."""
    legs = facts.get("legs") or []
    if len(legs) < 2 or facts.get("unresolved"):
        return None
    off = [f for f in legs if f.get("grader_side") and not f.get("on_side") and f.get("state") in ("same", "moved")]
    live = [f for f in legs if f.get("chance") is not None and f.get("state") in ("same", "moved")]
    off = [f for f in off if f.get("chance") is not None]
    ranked = off or live
    if not ranked:
        return None
    w = max(ranked, key=lambda f: f["chance"]) if off else min(ranked, key=lambda f: f["chance"])      # the chance is Grader's side's: against it, the most is worst
    ln = line_txt(w["line_now"] if w.get("state") == "moved" else w.get("line"))
    return {"leg": w["i"], "text": f"Lowest-chance leg here: {w['player']} {SIDE.get(w.get('side'), '')} {ln} {w['stat_label']} · {w['read']}."}


def genie_topics(question):
    q = " ".join(str(question or "").lower().replace("?", " ").split())
    return [name for name, _ in GENIE_TOPICS if _TOPIC_RE[name].search(q)][:2]


def same_match(facts):
    """Which picks share a match, one sentence a match. "No two" only when the match of every pick is known."""
    by, legs = {}, facts.get("legs") or []
    for f in legs:
        if f.get("event"):
            by.setdefault((f.get("sport"), f["event"]), []).append(f)
    out = []
    for fs in by.values():
        names = list(dict.fromkeys(f["player"] for f in fs if f["player"]))
        where = next((f"the same match ({f['event_label']})" for f in fs if f.get("event_label")), "the same match")
        if len(fs) >= 2 and len(names) >= 2:
            out.append(f"{', '.join(names[:-1])} and {names[-1]} are in {where}.")
        elif len(fs) >= 2 and names:
            out.append(f"{names[0]} is on this slip more than once, in {where}.")
    known = not facts.get("unresolved") and all(f.get("event") for f in legs)
    return out or (["No two picks on this slip are in the same match."] if known and len(legs) > 1 else [])


def genie_slip(facts, question, persona=False, topics=None):
    """{"sentences", "topics", "matched", "removed_numbers"[, "intro"]}: composed from slip_facts only and number-checked against
    them (workspace_genie.verify, the line Genie's own check). topics: the names already chosen for this question, else its own words'."""
    import workspace_genie as genie
    topics = genie_topics(question) if topics is None else [t for t in topics if t in GENIE_ABOUT][:2]
    help_text = GENIE_PERSONA_HELP if persona else GENIE_HELP
    if not topics:
        return {"sentences": [help_text], "topics": [], "matched": False, "removed_numbers": 0, "suggestions": list(GENIE_SUGGESTIONS)}
    # review-1220: a leg whose board row could not be read ("unknown") makes every "nothing to report" sentence unsafe (unchanged,
    # unpaired, no strongest leg): with one on the slip the Genie says only definite facts, and with none left it answers the help
    # text unmatched, so nothing is charged
    sure = not facts.get("unresolved")
    said = []
    for t in topics:
        if t == "same_match":
            said += same_match(facts)
        elif t == "pairs":
            fors = [p["text"] for p in facts["pairs"] if p["kind"] == "for"]
            others = [p["text"] for p in facts["pairs"] if p["kind"] != "for"]
            measured = fors or [p for p in facts["pairs"] if p["kind"] == "against"]
            said += fors or (["No measured pair among these legs."] if sure and not measured else [])
            said += others[:3]
        elif t == "risk":
            said += [b["text"] for b in facts["balance"]] or (["No two legs share a side in one match, a team or a player."] if sure else [])
            said += [p["text"] for p in facts["pairs"] if p["kind"] == "against"]
        elif t == "weakest":
            w = weakest_leg(facts)
            if w:
                said.append(w["text"])
            elif sure:
                said.append("No graded leg on this slip has a printed chance to rank as lowest.")
        elif t == "changed":
            said += [r["text"] for r in facts["rechecks"]] or ([s for s in facts["summary"][1:]] if sure else [])
        elif t == "strongest":
            said += [facts["strongest"]["text"]] if facts.get("strongest") else (["No leg on this slip is on Grader's side with a printed chance."] if sure else [])
        elif t == "overview":
            said += list(facts.get("summary") or [])[:2]
            if facts.get("strongest"):
                said.append(facts["strongest"]["text"])
            w = weakest_leg(facts)
            if w and (not facts.get("strongest") or w["leg"] != facts["strongest"]["leg"]):
                said.append(w["text"])
            said += [b["text"] for b in (facts.get("balance") or [])[:1]]
    allowed = genie.allowed_numbers(facts)
    kept, removed = genie.verify(said, allowed)
    if not kept:
        return {"sentences": [help_text], "topics": topics, "matched": False, "removed_numbers": removed, "suggestions": list(GENIE_SUGGESTIONS)}
    out = {"sentences": kept, "topics": topics, "matched": True, "removed_numbers": removed}
    if persona:
        out["intro"] = GENIE_OPEN.get(topics[0])
    return out


# ---------------------------------------------------------------------------------------------------------------- D-N1 tracked-pick watch

EVENT_KINDS = ("line_moved", "side_flipped", "pulled")


def event_id(receipt_id, kind, value):
    return "pe-" + hashlib.blake2b(f"{receipt_id}|{kind}|{value}".encode(), digest_size=10).hexdigest()


def watch_events(receipts, boards, now=None, feeds_ok=None):
    """Definite changes on a member's tracked, not yet started picks. receipts: [{receipt_id, sport, platform, row_id, side, line,
    line_type, start_utc, tracked_at, scout_side, player, stat_label, period_label, matchup}]. boards: {sport: Board or None}
    (None = the sport's board was not read: nothing is said). feeds_ok(sport, platform) -> True only when that app's feed is fresh
    and answering: a missing line is called pulled only then, and only when the app still lists other lines of that match.
    -> events newest market state first, one per (receipt, kind, new value): {id, kind, receipt_id, sport, at, text, ...}."""
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    out = []
    for r in receipts:
        st = ts(r.get("start_utc"))
        if st is not None and st <= now:
            continue
        board = boards.get(r.get("sport"))
        if board is None:
            continue
        rec = board.by_offer.get((r.get("platform"), str(r.get("row_id"))))
        if rec is None:
            rec = Board._one(board.by_label.get(label_ident(r.get("sport"), r.get("platform"), r.get("player"), r.get("stat_label"),
                                                            r.get("period_label"), r.get("matchup"), r.get("line_type"))), r.get("line"))
        side, line = r.get("side"), r.get("line")
        who = f"Your {SIDE.get(side, '')} {line_txt(line)}".strip()
        what = f"{r.get('player') or ''} {r.get('stat_label') or ''}".strip()
        base = {"receipt_id": r["receipt_id"], "sport": r.get("sport"), "platform": r.get("platform"), "player": r.get("player"),
                "stat_label": r.get("stat_label"), "period_label": r.get("period_label"), "side": side, "line_seen": line,
                "tracked_at": r.get("tracked_at"), "start_utc": r.get("start_utc")}
        if rec is None and hasattr(board, "unread") and board.unread((r.get("platform"), str(r.get("row_id")))):
            continue
        if rec is not None and hasattr(board, "seen"):
            rec = board.seen(rec)
        if rec is None:
            if feeds_ok is not None and feeds_ok(r.get("sport"), r.get("platform")) and \
                    board.events.get((r.get("platform"), norm(r.get("matchup")))):
                lab = PLATFORM_LABEL.get(r.get("platform"), r.get("platform"))
                out.append(dict(base, id=event_id(r["receipt_id"], "pulled", ""), kind="pulled", line_now=None, grader_side=None,
                                chance=None, letter=None, text=f"{who} {what}: {lab} no longer lists this line."))
            continue
        lk = lock_of(rec)
        if lk is not None and lk <= now:
            continue
        ln = (rec.get("offer") or {}).get("line")
        g = scout_side(rec)
        held = bool((rec.get("scout") or {}).get("chance_withheld"))
        read = read_text(rec)
        tail = f" · Grader {read}" if read else ""
        cur = {"line_now": ln, "grader_side": g, "chance": printed_chance(rec, g) if g else None, "letter": letter(rec),
               "row_id": str((rec.get("offer") or {}).get("offer_id"))}
        if num(ln) and num(line) and float(ln) != float(line):
            out.append(dict(base, **cur, id=event_id(r["receipt_id"], "line_moved", line_txt(ln)), kind="line_moved",
                            text=f"{who} {what}: line now {line_txt(ln)}{tail}."))
        was = r.get("scout_side")
        if g and was in SIDE and g != was and not held:
            out.append(dict(base, **cur, id=event_id(r["receipt_id"], "side_flipped", f"{g}|{line_txt(ln)}"), kind="side_flipped",
                            text=f"{who} {what}: Grader's side is now {SIDE[g]} at {line_txt(ln)}{tail}."))
    return out


# ---------------------------------------------------------------------------------------------------------------- D-N6 / D-N7 / D-N15 My picks

def close_rel(side, seen, close):
    """"better" / "same" / "worse": the line the member tracked against the closing line, from the member's side (an Over is better
    at a lower line, an Under at a higher one). None when either line is missing."""
    if side not in SIDE or not num(seen) or not num(close):
        return None
    if float(seen) == float(close):
        return "same"
    better = float(seen) < float(close) if side == "over" else float(seen) > float(close)
    return "better" if better else "worse"


def close_summary(rows):
    """rows: [{rel}] -> the D-N6 count line, or None with no saved close."""
    have = [r for r in rows if r.get("rel")]
    if not have:
        return None
    c = {k: sum(1 for r in have if r["rel"] == k) for k in ("better", "same", "worse")}
    n = len(have)
    return dict(c, n=n, text=f"Of {n} tracked {'leg' if n == 1 else 'legs'} with a saved closing line: {c['better']} at a better line than the close, "
                f"{c['same']} the same, {c['worse']} worse.")


def tendencies(rows):
    """D-N15, the member's own mix. rows: [{sport, side, scout_side, stat_label, period_label}] newest first. Shares of the member's
    own tracked picks are counts (whole % allowed); no outcome is read or printed."""
    n = len(rows)
    if not n:
        return None
    lines = []
    ov = sum(1 for r in rows if r.get("side") == "over")
    un = sum(1 for r in rows if r.get("side") == "under")
    if ov + un:
        main, k = ("Overs", ov) if ov >= un else ("Unders", un)
        lines.append({"code": "side", "text": f"You track {main} {round(100 * k / (ov + un))}% of the time ({k} of {ov + un})."})
    for s, word, other in (("over", "Overs", "Under"), ("under", "Unders", "Over")):
        mine = [r for r in rows if r.get("side") == s and r.get("scout_side") in SIDE]
        diff = sum(1 for r in mine if r["scout_side"] != s)
        if mine and diff:
            lines.append({"code": "against_" + s, "text": f"Grader's side was {other} on {diff} of the {len(mine)} {word} you tracked."})
    with_side = [r for r in rows if r.get("scout_side") in SIDE]
    on = sum(1 for r in with_side if r["scout_side"] == r.get("side"))
    if with_side:
        lines.append({"code": "on_side", "text": f"You tracked Grader's side on {on} of {len(with_side)} picks."})
    sports = {}
    for r in rows:
        sports[r.get("sport")] = sports.get(r.get("sport"), 0) + 1
    import workspace_store as ws
    by_sport = [{"sport": s, "name": ws.SPORT_LABEL.get(s, s), "picks": k} for s, k in sorted(sports.items(), key=lambda kv: (-kv[1], kv[0]))]
    markets = {}
    for r in rows:
        k = (r.get("sport"), r.get("stat_label") or "", r.get("period_label") or "")
        markets[k] = markets.get(k, 0) + 1
    top = sorted(markets.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    most = [{"text": " ".join(x for x in (ws.SPORT_LABEL.get(s, s), st, pe) if x), "picks": k} for (s, st, pe), k in top]
    if most:
        lines.append({"code": "market", "text": f"Most tracked: {most[0]['text']} ({most[0]['picks']} {'pick' if most[0]['picks'] == 1 else 'picks'})."})
    return {"picks": n, "overs": ov, "unders": un, "lines": lines, "by_sport": by_sport, "markets": most}


# ---------------------------------------------------------------------------------------------------------------- copy gate

BANNED = re.compile(r"hit rate|win rate|winrate|\bprofit|\broi\b|guarantee|lock of|sure thing|wins? more|beat the books|"
                    r"unconfirmed|not confirmed|provisional|\bbeta\b|research only|coming soon|updating|may vary|\bshadow\b|"
                    r"pickfinder|no bet|\bfade\b|\bsharp\b|\b(?:he|she|his|her|him|hers)\b", re.I)


def copy_problems(doc):
    """Every member string in a doc that breaks the copy rules ([] = clean)."""
    bad, stack = [], [doc]
    while stack:
        x = stack.pop()
        if isinstance(x, dict):
            stack.extend(x.values())
        elif isinstance(x, (list, tuple)):
            stack.extend(x)
        elif isinstance(x, str) and BANNED.search(x):
            bad.append(x)
    return bad


def dumps(doc):
    return json.dumps(doc, default=str, separators=(",", ":"), ensure_ascii=False).encode()
