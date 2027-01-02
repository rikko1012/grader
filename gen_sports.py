"""gen-1: every sport of the member's board in the slip generator (owner, Dec 23 2026: "And add every sport to slip generator").

The generator picked from CS2, LoL, NBA, NFL, soccer, tennis and Dota 2. The sports that joined the board later (slip_quality.NEWER_SPORTS)
are read here, each while its own member switch is on. Their picks come from the rows AS MEMBERS SEE THEM: the grade, chance and stake of
grade_every, the standard line only (standard_line.py), both sides offered, B or better with the payout counted, and only where Grader
can read the result afterwards (every_track.scored).

A pool is made once per board and shared (workspace_api._slip_pool_of: one lock per sport). It keeps the legs alone, never a row.

THE RESERVE. A batch that comes out short is filled up in steps: a C, then the Leans over their break-even, then the Leans nearest to it.
A step stays only when it makes more slips, and the batch says so in one sentence (note_of).

Only standard lines are picked, for every sport: the goblin rule of a request is read as "standard".

THE RELEASED SPORTS (gen-2, Dec 24 2026). NBA, NFL, CS2, LoL, Dota 2, soccer and tennis read their picks from the sport's own live letters. A line
the board graded over a closed letter ("every single player prop available with a model grade and stake") was left out, so the board showed
an A with 1U and the generator said there was none. Such a line now goes on a slip too: standard line, both sides offered, B or better and a
stake as the board shows them, a result Grader can read. board_row is the one place that says so; the pool, the final check and the shared
slip all ask it. Order: the sport's own live letters, these, then the reserve. Every other reason to leave a line out stays as it is.
NBA and NFL members also read lines that only the apps' newest lists have (workspace_listings, offer ids "i-"): the same rule, their result
from the box score (listed). A short NBA / NFL batch is filled up from the reserve by the steps above.

Off switches: SCOUT_GEN_ALL_SPORTS=0 (the seven sports and the member's goblin rule, as before), SCOUT_GEN_BOARD_LETTERS=0 (gen-2: the released
sports with their own live letters only, as before)."""
import json
import os

import every_track
import grade_every
import slip_quality as sq

LINES = "standard"
LISTED = ("nba", "nfl")                   # members read the apps' newest lists over these boards
MAX_AGE_S = 120                           # both checks (every_track.check, workspace_newsports.check_leg) refuse an older board


def on():
    return sq.gen_all_on()


def is_newer(sport):
    return sport in sq.NEWER_SPORTS and on()


def lines_of(asked):
    """The line rule of a request. An older page still sends the member's saved goblin choice: it is read as standard lines only."""
    return LINES if on() and asked in sq.LINE_RULES else asked


# ------------------------------------------------------------------------------------------------------------------- the rows
def laid_over(srv, sport, snap):
    """The apps' newest lists laid over the NBA / NFL board, as its members read it (one shared copy), or None."""
    if sport not in LISTED or srv is None:
        return None
    import workspace_listings
    return workspace_listings.view(srv, sport, snap)


def board_mark(srv, sport, snap, laid=None, still_current=None):
    """The board's grades, made from this very board (shared with its readers) -> the number they carry, None with the layer off. laid:
    laid_over's answer when the caller has it already. still_current (one-0102): asked when this board's turn to be graded comes; wa.Replaced
    when a newer one was published meanwhile, or when the grades of this moment are not this board's: their number would name other rows."""
    import workspace_api as wa
    body = (laid or laid_over(srv, sport, snap) or snap)["body"]
    held = wa._held_body(sport, body, snap)
    if still_current is None:
        grade_every.board_body(sport, held, wait=True)
        return grade_every.mark(sport)
    out = grade_every.board_body(sport, held, wait=True, still_current=still_current)
    if out is None:
        raise wa.Replaced()
    kept, number = grade_every._OUT.get((sport, None)) or {}, grade_every.mark(sport)
    if number is not None and (kept.get("id") != number or kept.get("src") is not held):
        raise wa.Replaced()
    return number


def row_of(sport, x):
    """One index row as members read it, with the two facts slip_quality.exclusion asks for: pick_ok (its model's own slip letter, or a
    line the board graded and staked) and result_ok (Grader can read how it ends)."""
    raw = x["rec"]
    if sq.source_exclusion(raw, x, letters=True):
        return raw
    o = raw.get("offer") or {}
    if not ((o.get("over") or {}).get("offered") and (o.get("under") or {}).get("offered")):
        return raw                                          # a one-sided line is never on a slip: nothing more to work out
    rec = grade_every.member_row(sport, raw)
    if why := sq.source_exclusion(rec, letters=True):
        return dict(rec, gen_why=why, pick_ok=False, result_ok=False)
    sc = rec.get("scout") or {}
    if sc.get("ga"):
        ok = sc["ga"] == grade_every.MARK and ((sc.get("units") or 0) > 0 or sq.price_zero(sc)) and every_track.on()
    else:
        ok = raw.get("slip_ok") is True
    side = sc.get("side")
    done = ok and side in ("over", "under") and every_track.scored(rec, every_track.settle_of(rec, {"x": x, "listing": False}, side))
    return dict(rec, pick_ok=ok, result_ok=bool(done))


# ------------------------------------------------------------------------------------------------------------------- gen-2: the board's letters
# why the sport's own rules leave a line out for its letter or stake. Every other reason is a fact about the line itself and stays.
OWN = ("held", "no_stake", "settle", "grade", "stake", "side", "chance")


def board_on():
    """The released sports use the board's letters too."""
    return sq.board_letters_on() and grade_every.enabled() and every_track.on()


def raw_of(sport, x):
    """The record of one index row of a released sport, as its pickers read it."""
    import workspace_api as wa
    return wa.record_of(x) if sport == "cs2" else x if sport == "dota" else x["rec"] if isinstance(x["rec"], dict) else json.loads(x["rec"])


def checked_layer(rec, x=None, *, personal=False):
    """Reconcile the generic hidden-chance marker with the private native decision.

    Only an exact closed-letter revision can pass the automatic check. A personal
    re-open never changes the cached record or the separate generator decision.
    """
    s, o = rec.get("scout") or {}, rec.get("offer") or {}
    if (rec.get("sport") not in ("nba", "nfl") or s.get("source_hold") != "chance_withheld"
            or s.get("reliability") or s.get("ga") != grade_every.MARK or not s.get("ap")):
        return rec
    if not (personal or not sq.source_holds_on() or (
            x and x.get("gen_hold") == "gate" and x.get("gen_wh") == "cw-1204b"
            and x.get("rev") and x["rev"] == o.get("revision")
            and x.get("read_rev") and x["read_rev"] == s.get("read_rev"))):
        return rec
    return dict(rec, scout={k: v for k, v in s.items() if k != "source_hold"})


def letter_ok(rec, *, generated=True, letters=False):
    """The board shows B or better with a stake on this line, on a side the app offers. letters: Auto-build's own call (slip_quality.priced):
    with the letters rule on, a letter the price check alone put at 0U counts too. The board's own funding proof and community slips never pass it."""
    if rec.get("price_ladder_only"):
        return False
    sc, o = rec.get("scout") or {}, rec.get("offer") or {}
    units = sc.get("units")
    return (sc.get("grade") in sq.NEWER_GRADES and sq._num(units) and (units > 0 or (letters and sq.price_zero(sc))) and sc.get("side") in ("over", "under")
            and bool((o.get(sc["side"]) or {}).get("offered")) and (rec.get("state") or {}).get("kind") == "ok"
            and (not generated or (sc.get("no_stake") != "grade_only" and not sq.source_exclusion(rec, letters=letters))) and not any(sc.get(k) for k in ("hold", "std", "letter_held", "chance_withheld", "source_hold", "reliability")))


def readable(sport, x, raw, rec, snap=None):
    """Grader can say how a pick on this row ends, by the very source its receipt will name."""
    sc, layer = rec["scout"], bool(rec["scout"].get("ap"))
    if sport == "cs2":                                      # the pick log holds this very line; the final check reads it there
        import workspace_api as wa
        try:
            same = float(x["graded_line"]) == float(x["line"])
        except (KeyError, TypeError, ValueError):
            same = False
        return same and x.get("p") is not None and bool(x.get("graded_model")) and not x.get("hltv_retry") and not x.get("unavailable") and not wa._role_held(x)
    if sport == "lol":
        import esports_stale
        return bool(x.get("fid")) and esports_stale.lol_row_fresh(x.get("checked"), x.get("fresh_board"), esports_stale.clock())
    if sport == "dota":
        import dota_estimates
        import esports_stale
        import workspace_dota
        o, now = raw["offer"], esports_stale.clock()
        est = ((snap or {}).get("estimates") or {}).get((o["platform"], o["offer_id"])) or {}
        return (bool(est.get("forecast_id")) and workspace_dota.settleable(raw, est)
                and (not est.get("letter") or dota_estimates.forecasts_fresh(now) and dota_estimates.platform_fresh(o["platform"], now)))
    if sport in ("nba", "nfl") and not layer:                # the sport's own letter is checked, tracked and settled by the sport's own forecast
        return bool(x and x.get("fid") and x.get("g"))
    return every_track.scored(rec, every_track.settle_of(rec, {"x": x, "listing": x is None}, sc["side"]))


def one_proof(sport, work):
    """work(the board's number): one pass over a board's rows. That the board's grades still hold was worked out again for every row (4,600
    times for one NFL pool); now before the pass and after it. Should they have changed meanwhile, the pass is made again row by row, as
    before (work(None)). SCOUT_POOL_ONE_PROOF_0102=0: always row by row."""
    mark = grade_every.mark(sport) if os.environ.get("SCOUT_POOL_ONE_PROOF_0102", "1").strip().lower() not in ("0", "off", "no", "false") else None
    if mark is not None:
        got = work(mark)
        if grade_every.mark(sport) == mark:
            return got
    return work(None)


def board_row(sport, x, raw, snap=None, proven=None):
    """(the row as members see it, None) when its letter may go on a slip, else (None, why not). raw: raw_of(sport, x); x None: an NBA / NFL
    line only the apps' newest lists have. proven: one_proof's."""
    sc, o, m = raw.get("scout") or {}, raw.get("offer") or {}, raw.get("market") or {}
    if o.get("platform") not in sq.PLATFORMS or not all((o.get(s) or {}).get("offered") for s in ("over", "under")):
        return None, "side"
    if raw.get("extra") or (m.get("line_type") or "standard") != "standard" or proven is None and grade_every.mark(sport) is None:
        return None, None
    if (sc.get("offer_fact") or {}).get("actionable") is False:
        return None, "side"
    if why := sq.source_exclusion(raw, x, letters=True):
        return None, why
    rec = checked_layer(grade_every.member_row(sport, raw), x)
    # Preserve the board's existing exclusion counts for an unstaked letter.
    if (why := sq.source_exclusion(rec, letters=True)) and why != "no_stake":
        return None, why
    if why or not letter_ok(rec, letters=True):
        shown = rec.get("scout") or {}
        return None, "grade" if shown.get("grade") and not shown.get("std") and not shown.get("hold") else None
    # the sport's own chance and projection say "certain" or "about nothing": not a pick, whatever the board made of it
    p, proj, line = sc.get("p_side"), sc.get("projection"), o.get("line")
    if sq._num(p) and p >= sq.DEGENERATE_P or sq._num(proj) and sq._num(line) and line > 0 and proj < sq.NEAR_ZERO_PROJ * line:
        return None, "degenerate"
    if not readable(sport, x, raw, rec, snap):
        return None, "settle"
    return dict(rec, gen_board=True, pick_ok=True, result_ok=True), None


def with_board(sport, recs, rows, snap, now):
    """The pool's records (grade_every.for_slips) with the board's letters in the place of the rows the sport's own rules leave out for
    their letter or stake. rows: (index row, its record) in the same order. A row that stays out names what the board shows for it."""
    return one_proof(sport, lambda proven: _with_board(sport, recs, rows, snap, now, proven))


def _with_board(sport, recs, rows, snap, now, proven):
    out = []
    for rec, (x, raw) in zip(recs, rows):
        try:
            if why := sq.source_exclusion(raw, x, letters=True):
                out.append(dict(rec, gen_why=why))
                continue
            if sq.stake_denied(rec, letters=True):                       # the prepared copy may already have a newer veto
                out.append(rec)
                continue
            if not (rec.get("scout") or {}).get("std") and sq.exclusion(rec, now, None, True, letters=True) in OWN and sq.exclusion(rec, now, None, True, relaxed=True, letters=True) is not None:
                new, why = board_row(sport, x, raw, snap, proven)
                if new is not None:
                    rec = new if rec["event"] is raw["event"] else dict(new, event=rec["event"])
                elif why:
                    rec = dict(rec, gen_why=why)
        except (KeyError, TypeError, ValueError, AttributeError):       # one odd row stays as it was
            pass
        out.append(rec)
    return out


def listed(sport, laid, now):
    """(records, {app: {"source", "why"}}) of the NBA / NFL lines only the apps' newest lists have. records: the ones whose letter may go on
    a slip. Thousands of rows: what a row says about its sides and what the board graded it are read first, and only a B or better is
    unpacked."""
    return one_proof(sport, lambda proven: _listed(sport, laid, proven))


def _listed(sport, laid, proven):
    out, books = [], {}
    for (book, rid), entry in ((laid or {}).get("cards") or {}).items():
        if book not in sq.PLATFORMS:
            continue
        b = books.setdefault(book, {"source": 0, "why": {}})
        b["source"] += 1
        blob, why = entry[0], None
        seen = grade_every.shown_row(sport, book, rid, proven)
        if blob.count(b'"offered":true') < 2:
            why = "side"
        elif seen and seen[0] not in sq.NEWER_GRADES:
            why = "grade" if seen[0] else "held"
        else:
            try:
                raw = json.loads(blob)
                rec, why = board_row(sport, None, raw, None, proven)
                if rec is not None:
                    out.append(rec)
                    continue
                why = why or "held"
            except (KeyError, TypeError, ValueError, AttributeError):
                why = "invalid"
        b["why"][why] = b["why"].get(why, 0) + 1
    return out, books


def listed_row(sport, book, rid):
    """The record of such a line as the app lists it at this moment, or None."""
    if sport not in LISTED or not str(rid).startswith("i-") or not board_on():
        return None
    import workspace_listings
    return workspace_listings.now_row(sport, book, rid)


def needs_board(sport, raw, now):
    """This line is no pick by the sport's own live letter, now or as its reserve: only the board's letter can put it on a slip."""
    return sq.exclusion(raw, now, None, True, letters=True) in OWN and sq.exclusion(raw, now, None, True, relaxed=True, letters=True) is not None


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
    price = [l for l in got if l["fill"] == "c" and l.get("reserve") == "sharp_disagree"]          # gen-2, NBA / NFL: a letter the books' price is closer to
    what = _and([w for w, there in (("C grades", any(l["fill"] == "c" and l not in price for l in got)), ("Leans", any(l["fill"] != "c" for l in got)),
                                    ("picks with a closer sportsbook price", price)) if there])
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
