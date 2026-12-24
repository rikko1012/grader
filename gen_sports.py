"""gen-1: every sport of the member's board in the slip generator (owner, Dec 23 2026: "And add every sport to slip generator").

The generator picked from CS2, LoL, NBA, NFL, soccer, tennis and Dota 2. The sports that joined the board later (slip_quality.NEWER_SPORTS)
are read here, each while its own member switch is on. Their picks come from the rows AS MEMBERS SEE THEM: the grade, chance and stake of
grade_every, the standard line only (standard_line.py), both sides offered, B or better with the payout counted, and only where Grader
can read the result afterwards (every_track.scored).

A pool is made once per board and shared (workspace_api._slip_pool_of: one lock per sport). It keeps the legs alone, never a row.

THE RESERVE. A batch that comes out short is filled up in steps: a C, then the Leans over their break-even, then the Leans nearest to it.
A step stays only when it makes more slips, and the batch says so in one sentence (note_of).

Only standard lines are picked, for every sport: the goblin rule of a request is read as "standard".

Off switch: SCOUT_GEN_ALL_SPORTS=0 (the seven sports and the member's goblin rule, as before)."""
import every_track
import grade_every
import slip_quality as sq

LINES = "standard"
MAX_AGE_S = 120                           # both checks (every_track.check, workspace_newsports.check_leg) refuse an older board


def on():
    return sq.gen_all_on()


def is_newer(sport):
    return sport in sq.NEWER_SPORTS and on()


def lines_of(asked):
    """The line rule of a request. An older page still sends the member's saved goblin choice: it is read as standard lines only."""
    return LINES if on() and asked in sq.LINE_RULES else asked


# ------------------------------------------------------------------------------------------------------------------- the rows
def board_mark(srv, sport, snap):
    """The board's grades, made from this very board (shared with its readers) -> the number they carry, None with the layer off."""
    import workspace_api as wa
    grade_every.board_body(sport, wa._held_body(sport, snap["body"], snap), wait=True)
    return grade_every.mark(sport)


def row_of(sport, x):
    """One index row as members read it, with the two facts slip_quality.exclusion asks for: pick_ok (its model's own slip letter, or a
    line the board graded and staked) and result_ok (Grader can read how it ends)."""
    raw = x["rec"]
    o = raw.get("offer") or {}
    if not ((o.get("over") or {}).get("offered") and (o.get("under") or {}).get("offered")):
        return raw                                          # a one-sided line is never on a slip: nothing more to work out
    rec = grade_every.member_row(sport, raw)
    sc = rec.get("scout") or {}
    if sc.get("ga"):
        ok = sc["ga"] == grade_every.MARK and (sc.get("units") or 0) > 0 and every_track.on()
    else:
        ok = raw.get("slip_ok") is True
    side = sc.get("side")
    done = ok and side in ("over", "under") and every_track.scored(rec, every_track.settle_of(rec, {"x": x, "listing": False}, side))
    return dict(rec, pick_ok=ok, result_ok=bool(done))


# ------------------------------------------------------------------------------------------------------------------- a short batch
def steps(spare):
    """The reserve in the order it may be used: [(step, its legs)], the empty ones left out."""
    by = {t: [l for l in spare if l["fill"] == t] for t in sq.FILL_TIERS}
    by["near"].sort(key=lambda l: (-(l["margin"] if l["margin"] is not None else -1.0), l["key"]))
    return [(t, by[t]) for t in sq.FILL_TIERS if by[t]]


def _and(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def note_of(slips):
    """The one sentence of a batch that holds reserve picks, or None."""
    got = [l for s in slips for l in s["legs"] if l.get("fill")]
    if not got:
        return None
    what = _and([w for w, there in (("C grades", any(l["fill"] == "c" for l in got)), ("Leans", any(l["fill"] != "c" for l in got))) if there])
    under = ", some of them below break-even" if any(l["fill"] == "near" for l in got) else ""
    names = _and(sorted({sq.SPORT_LABEL[l["sport"]] for l in got}))
    return f"Too few {names} picks have a B or better right now, so these slips also use {what}{under}."


def nothing_of(sport, platform, label, books, got, spare=False):
    """Why a ticked sport is on none of the slips, in one sentence. books: its counts per app; got: whether its board was read; spare: it
    has reserve picks, which the other ticked sports made unnecessary."""
    name = sq.SPORT_LABEL.get(sport, sport)
    if spare:
        return f"{name} has no pick with a B or better on {label} right now, so these slips come from your other sports."
    if not got:
        return f"Grader could not read the {name} board just now."
    b = (books or {}).get(platform) or {}
    if not b.get("source"):
        return f"{label} has no {name} lines right now."
    why = {k: v for k, v in (b.get("why") or {}).items() if v}
    if set(why) == {"side"}:
        return f"{label} offers one side only on every {name} line right now, so none of them can go on a slip."
    return f"No {name} line on {label} can go on a slip right now."
