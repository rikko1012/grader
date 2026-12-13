"""dfs-1 (owner 2026-12-09, "I need more DFS boards"): Sleeper and Dabble lines graded as their own pick'em platform rows.

One flag per platform: SCOUT_DFS_SLEEPER, SCOUT_DFS_DABBLE - ON in the running server (server.DEFAULT_ON), "0" on Render turns
that platform back to main's view-only rows; off unless set anywhere else (tests, imports). The provider's own poller flag,
SCOUT_BOOK_SLEEPER / SCOUT_BOOK_DABBLE, must be on too: no poller, no lines. Off, nothing here runs: workspace_books.derive
never calls grade(), so the book board and its card are byte-identical to main.

On, the platform's rows on its board tab (the hub's SL / DB button beside PP / UD, workspace_books.build) carry a grade made by
the SAME live model and letter / stake rules as the PrizePicks / Underdog row of that player, stat and maps - nothing new:

  same line     share the model read only. Another app needs its own allocation and verified entry terms.
  other line    CS2 only: the chance at THIS line from the same saved distribution (line_chance.cs2_at, the kills cap and push
                rule included), the letter from the live CS2 scale on that chance (grader.grade_from_p, gd-1: B- 55% ...
                A+ 80%, under 55% a Lean), the stake from ua-1's letter table cut by the board row's own stake cap
                (units_all.shown - the same rule the CS2 board uses for every row whose model stake is not above 0). The model's
                own stake at this line is not computed (units_model 0.0), so no selection path counts it.
                A chance outside 0.1% - 99.9% is not graded (the row stays as on main).
                LoL / NBA / NFL: no chance at another line is computed on this server, so the row stays as it was (no letter).
  offered side  os-3 (offer_sides.classify), the PrizePicks / Underdog rule: Grader's side not offered on THIS platform's line =
                no letter, no stake, the fact "Over not offered" (never a letter on a side the app does not list).
  price hold    cap-3, the sportsbook rule (owner rule 2026-12-09): Grader's side whose OWN per-side number implies more than 65%
                (1 / Sleeper's payout multiplier, 1 / Dabble's price) gets no side, letter or stake - workspace_books.hold_row,
                the sportsbook path's held row ("Priced far from even"). At or under 65% the letter stays exactly as above.

gradecore.policy.grade_offer is NOT used for the letter: nothing live grades PrizePicks / Underdog lines with it (its cuts differ
from the live CS2 / NBA / NFL scales, and gradecore.payouts has no Sleeper or Dabble table, so it returns no letter). Using it
would grade these rows by a different policy than the PrizePicks / Underdog rows next to them.

Slips: these rows stay off every slip, Auto-build and Studio (offer.slip False, extra kept): gradecore/payouts.py has no Sleeper
or Dabble payout table (Dabble's All In / Hedge tables are only in book_providers.json). No per-platform same-match exposure cap is
applied (the CS2 board applies it within PrizePicks / Underdog rows): a same-line row carries that row's capped stake.
Root module; display only: nothing here is logged, settled or written.

dfs-2 (Splash, EPICK; book_providers.json "implied_chance"): each side carries the platform's own implied chance (Splash: its
published probability; EPICK: 1 / its exchange decimal price after ProphetX's fee). A graded row whose Grader side is priced past cap-3's line (implied
chance above workspace_books.CAP_MAX_SIDE_MARKET, 65%) gets cap-3's hold: no side, letter or stake - the same price hold as
Sleeper / Dabble (price_held, own_implied reads the config's "implied_chance" for a platform not in PRICE_FIELD)."""
import copy
import os

VERSION = "dfs-1"
PLATFORMS = ("sleeper", "dabble", "splash", "epick", "hotstreak")
# dfs-2 (owner 2026-12-09, "I need more DFS boards"): Splash and EPICK boards. Their SCOUT_DFS_<KEY> is also the provider's
# board_flag (book_providers.enabled): off, the platform does not exist on this server. The running server turns both of each
# platform's flags on (server.DEFAULT_ON); Render "0" is the rollback. Graded by the same rules as Sleeper / Dabble below, plus
# the same 65% price hold (price_held).
FLAG = {"sleeper": "SCOUT_DFS_SLEEPER", "dabble": "SCOUT_DFS_DABBLE", "splash": "SCOUT_DFS_SPLASH", "epick": "SCOUT_DFS_EPICK",
        # hs-1 (owner 2026-12-09 "Turn on all these"): HotStreak, the same two-flag rule as Splash / EPICK
        "hotstreak": "SCOUT_DFS_HOTSTREAK"}
_ON = ("1", "true", "on", "yes")
P_MIN, P_MAX = 0.001, 0.999          # chances are shown 0.1% - 99.9%: a read outside that range is never graded
HOLD_VERSION = "dfs-1-price"
PRICE_FIELD = {"sleeper": "payout", "dabble": "price",   # the per-side number book_providers reads for each platform
               "hotstreak": "payout"}                    # hs-1: HotStreak's multiplier 1 / p (own_implied = p, its published probability)


def flag_on(pid):
    """This platform's grading flag alone (default OFF: only an explicit 1 / true / on / yes)."""
    f = FLAG.get(pid)
    return bool(f) and os.environ.get(f, "").strip().lower() in _ON


def on(pid):
    """Graded rows for this platform: its DFS flag AND its poller (book_providers) on."""
    if not flag_on(pid):
        return False
    import book_providers as bp
    return bp.enabled(pid)


def key(pid):
    """This layer's part of a cache key: () while off, so every key reads exactly as on main."""
    return (VERSION,) if flag_on(pid) else ()


def any_on():
    return any(flag_on(p) for p in PLATFORMS)


def _letter_cs2(p):
    """The live CS2 letter of a chance (grade_display gd-1: grader.grade_from_p on the chance; under 55% = no letter, a Lean)."""
    import grade_display
    from grader import grade_from_p
    g = grade_from_p(p)
    return g if g in grade_display.LETTERS else None


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def grade(r, base, same, sport, board_row=None):
    """In place on one derived extra-book record r (workspace_books.derive, before its lc-1 and cap-3 steps). base = the board
    record it was read from, same = same exact line. board_row = the CS2 board's saved grade of base (srv.BOARD), for its stake
    cap. Returns r."""
    import units_all
    s, bs = r["scout"], base.get("scout") or {}
    if same:
        # the identical pick: the board row's own stake, words and validation, as that row shows them
        s["units"] = bs.get("units")
        if "units_model" in bs:
            s["units_model"] = bs["units_model"]
        else:
            s.pop("units_model", None)
        s["stake_reason"] = bs.get("stake_reason")
        if "validation" in bs:
            s["validation"] = copy.deepcopy(bs["validation"])
    elif sport == "cs2" and s.get("line_chance") and s.get("side") and _num(s.get("p_side")) and P_MIN <= s["p_side"] <= P_MAX:
        letter = _letter_cs2(s["p_side"])
        cap = (board_row or {}).get("ua_cap")
        cap = cap if _num(cap) else None
        s["grade"] = letter
        s.pop("line_chance", None)                         # graded now: the row reads as a grade, not "chance at this line"
        if units_all.enabled():
            s["units_model"] = 0.0                         # the model's own stake at this line was not computed
            s["units"] = units_all.shown(0.0, letter, units_all.ESPORTS, cap)
        else:
            s["units"] = 0.0
        s["stake_reason"] = None
        s["validation"] = {"kind": "live"}
    else:
        return r                                           # nothing to grade at this line: the row stays as it was
    if not units_all.enabled():
        # No allocation on this platform. Its terms are never implied by matching another app's line.
        if s.get("side"):
            s.update(units=0.0, stake_reason="0U. No allocation for this entry.")
        if "units_model" in s:
            s["units_model"] = 0.0
    _offered_side(r)
    return r


def _offered_side(r):
    """os-3 on this platform's own offer (offer_sides.classify skips extra-book rows, so it is read here on a copy without the
    extra block). Grader's side not offered = no letter and no stake: never a pick on a side the app does not list."""
    import offer_sides
    s = r["scout"]
    s.pop("offer_fact", None)                             # a copied fact is about the PrizePicks / Underdog offer, not this one
    if not offer_sides.enabled():
        return
    c = offer_sides.classify({k: v for k, v in r.items() if k != "extra"})
    if not c:
        return
    if not c["actionable"]:
        s.update(grade=None, units=None, stake_reason=None)
        if "units_model" in s:
            s["units_model"] = 0.0
    s["offer_fact"] = c


def own_implied(pid, r, side):
    """The chance this platform's own per-side number implies for `side`: 1 / Sleeper's payout multiplier, 1 / Dabble's price
    (its pairs sum to about 1.0 in 1/price, book_providers.json rules.pick_price); Splash's published probability; 1 / EPICK's
    exchange price after its fee. None when the side has no number."""
    o = ((r.get("offer") or {}).get(side) or {}) if side in ("over", "under") else {}
    if pid not in PRICE_FIELD:
        # dfs-2: book_providers.json "implied_chance" - "price" = the side's price IS the chance (Splash publishes a probability),
        # "inverse_price" = 1 / its decimal price (EPICK's ProphetX price after the fee). No key or no number: None (price_held
        # then keeps the letter, except an EPICK side listed with no after-fee price).
        import book_providers as bp
        how = (bp.providers().get(pid) or {}).get("implied_chance")
        x = o.get("price") if o.get("offered") else None
        if not _num(x):
            return None
        if how == "price":
            return float(x) if 0.0 < x < 1.0 else None
        if how == "inverse_price":
            return 1.0 / x if x > 1.0 else None
        return None
    x = o.get(PRICE_FIELD.get(pid)) if o.get("offered") else None
    return 1.0 / x if _num(x) and x > 0 else None


def price_held(pid, r):
    """cap-3's rule on this platform's own price (owner rule, 2026-12-09): Grader's side whose own payout implies more than 65%
    (workspace_books.CAP_MAX_SIDE_MARKET) gets no letter and no stake, shown as the sportsbook path's held row
    (workspace_books.hold_row: "Priced far from even"). At or under 65%, or no number for the side: the letter stays as graded -
    except an EPICK side listed with no after-fee price, which is held (its payout after the fee is unknown)."""
    import workspace_books
    side = (r.get("scout") or {}).get("side")
    m = own_implied(pid, r, side)
    if m is None and side in ("over", "under") and pid not in PRICE_FIELD:
        # dfs-2 EPICK: a side the exchange lists with no price after its fee (book_providers._after_fee) cannot be shown to pay at
        # or under 65% (its pre-fee price is only a lower bound), so it is held - never "no number, the letter stays".
        import book_providers as bp
        o = (r.get("offer") or {}).get(side) or {}
        if (bp.providers().get(pid) or {}).get("implied_chance") == "inverse_price" and o.get("offered"):
            return True
    return m is not None and m > workspace_books.CAP_MAX_SIDE_MARKET + 1e-12


def mark(r, pid):
    """The record's extra block says it is a graded platform row (the hub shows its letter and stake; it stays off slips)."""
    x = r.setdefault("extra", {})
    x["graded"] = VERSION
    return r
