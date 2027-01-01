"""Final sizing for member offers, after the shared line chance has been chosen.

The statistical letter is a property of the line. Its cost belongs to this
particular offer. A second book at the same number can have a different
decision. A board reference is never used to advertise EV for an entire slip.
"""
import os
import re

from gradecore import parity
from history_point import derived_forecast

VERSION = "value-1"
SOURCE_ONLY = ("usual", "payout", "share")
PICKEM = ("prizepicks", "underdog")
COMPARABLE = ("form", "books", "model+books", "model")
NO_FORECAST = ("Stat not graded", "No forecast", "Research")


def quote_window(sport, book_is_exchange=False):
    return 300 if book_is_exchange or sport in ("soccer", "tennis") else 1800


def quote_deadline(row, seen, window):
    """Absolute last use. A provider age at receipt is never refreshed on read.

    Treat an explicit age as time already spent when the feed was received.
    Without a receipt clock an age alone cannot date the price. Legacy rows
    with neither field are handled separately by callers.
    """
    age = row.get("age_s", 0)
    if (not seen or type(age) not in (int, float) or not 0 <= age < window):
        return 0.
    return seen + (window - age)


def enabled():
    # Optional display-sizing policy. Do not change a published board, card
    # or manual tracking receipt when only the automatic selection gate is on.
    return os.environ.get("SCOUT_PRICE_GUARD", "").strip().lower() in ("1", "true", "yes", "on")


def selection_enabled():
    return enabled() or os.environ.get("SCOUT_SELECTION_PRICE", "").strip().lower() in ("1", "true", "yes", "on")


def value_enabled():
    return os.environ.get("SCOUT_GRADE_VALUE", "").strip().lower() in ("1", "true", "yes", "on")


def for_selection(rec, original=None):
    """Apply the offered-price check only to a private selection copy."""
    return _apply(rec, original, strict=value_enabled()) if selection_enabled() and isinstance(rec, dict) else rec


def _number(x):
    return type(x) in (int, float) and -1e300 < x < 1e300


def _d(x):
    return x if isinstance(x, dict) else {}


def reference(rec, side):
    """Cost for this side only. An adjusted entry needs its actual payout."""
    if side not in ("over", "under"):
        return None
    o, m = _d(rec.get("offer")), _d(rec.get("market"))
    book, leg = o.get("platform"), _d(o.get(side))
    if not isinstance(book, str) or not book or leg.get("offered") is not True:
        return None
    if book in PICKEM:
        if not all(_d(o.get(k)).get("offered") is True for k in ("under", "over")):
            return None
        mult = leg.get("payout")
        if mult is not None and (not _number(mult) or abs(mult - 1) > 1e-9):
            return None
        if book == "underdog" and mult is None:
            return None
        ref = parity.leg_be(book, m.get("line_type"), mult)
        return (ref["be"], ref["entry"]) if ref else None
    # Never promote a bid/ask, an entry factor or a reference price to
    # tradable decimal odds. A sportsbook's price must agree with its own
    # break-even record, down to its stated precision.
    payout = _d(rec.get("payout"))
    if (payout.get("basis") != "price" or leg.get("ask") is not None or o.get("price_side_known") is False
            or book.split(":", 1)[0] in ("kalshi", "polymarket", "novig", *PICKEM)):
        return None
    d, be = leg.get("price"), _d(payout.get("break_even")).get(side)
    if _number(d) and d > 1 and _number(be) and 0 < be < 1 and abs(1 / d - be) <= .00006:
        return 1 / d, "Listed price"
    return None


def own_chance(sc, *, sport=None):
    """Use the decided-result basis only when the stored probabilities prove it.

    Some feeds already condition on a decision. They must not have their
    push probability subtracted a second time.
    """
    side, p = sc.get("side"), sc.get("p_side")
    if not _number(p) or not 0 <= p <= 1 or side not in ("over", "under"):
        return None
    push = sc.get("p_push")
    if push is None or (type(push) in (int, float) and push == 0):
        a, b = sc.get("p_over"), sc.get("p_under")
        if a is None or b is None:
            # CS2 may publish only the probability of the selected side.
            chosen, other = (a,b) if side == "over" else (b,a)
            if chosen is None:
                return p if other is None else None
            return p if _number(chosen) and abs(chosen - p) < .00011 else None
        if not all(_number(x) and 0 <= x <= 1 for x in (a, b)) or abs(a + b - 1) > .00011:
            return None
        return p if abs(p - sc["p_" + side]) < .00011 else None
    if not _number(push) or not 0 < push < 1:
        return None
    a, b = sc.get("p_over"), sc.get("p_under")
    if sport == "cs2" and (a is None or b is None):
        # CS2's live card can publish only the chosen conditional chance
        # alongside a nonzero push. Its sibling is intentionally absent.
        from slip_quality import cs2_decided
        chosen = sc.get("p_" + side)
        if (_number(chosen) and 0 <= chosen <= 1 and abs(chosen - p) < .00011
                and isinstance(sc.get("validation") or {}, dict)
                and cs2_decided({"sport": sport, "scout": sc})):
            return p
        return None
    if not all(_number(x) and 0 <= x <= 1 for x in (a, b)) or a + b <= 0:
        return None
    if abs(a + b - 1) <= 1e-6:
        return p if abs(p - sc["p_" + side]) < .00011 else None
    if abs(a + b + push - 1) > .00011:
        return None
    raw = sc["p_" + side]
    q = raw / (a + b)
    return q if min(abs(p - q), abs(p - raw)) < .00011 else None


def _manual_box(rec, side):
    """Allow manual recording only when the receipt has an exact result source."""
    if rec.get("sport") not in ("nba", "nfl") or rec.get("view_only") or rec.get("extra"):
        return False
    o = _d(rec.get("offer"))
    if not (o.get("platform") in PICKEM and _d(rec.get("market")).get("line_type") == "standard"
            and o.get("offer_id") and o.get("revision") and _number(o.get("line"))
            and all(_d(o.get(k)).get("offered") is True for k in ("over", "under"))
            and _d(rec.get("history")).get("l10") and _d(rec.get("event")).get("id")
            and _d(rec.get("player")).get("id")):
        return False
    import every_track
    try:
        source = every_track.settle_of(rec, {"x": None, "listing": True}, side)
        return source.get("kind") == every_track.BOX and every_track.scored(rec, source)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def apply(rec, original=None):
    """Lower a displayed size when warranted. Never raise one or alter a forecast."""
    if not enabled() or not isinstance(rec, dict):
        return rec
    return _apply(rec, original)


def funded(rec, original, *, board=False):
    """A displayed allocation needs both risk authority and this offer's price.

    The caller alone can attest to a fresh independent board allocation. A
    cached stake_basis label is not evidence. Never upgrade a zero or change
    a forecast, even if another app has a cheaper number.
    """
    if not isinstance(rec, dict):
        return rec
    s = _d(rec.get("scout"))
    if not _number(s.get("units")) or s["units"] <= 0 or not value_enabled():
        return rec
    return _apply(rec, original, strict=True, board=board)


def _verified_reference(rec, side):
    ref = reference(rec, side)
    o, payout = _d(rec.get("offer")), _d(rec.get("payout"))
    if (not ref or payout.get("assumed") or o.get("price_side_known") is False or
            o.get("promotional") or _d(rec.get("market")).get("promo")):
        return None
    book = o.get("platform")
    if book in PICKEM:
        expected = "pp_power2" if book == "prizepicks" else "ud_std2"
        if payout.get("basis") not in (None, expected) or payout.get("modifier") not in (None, "standard"):
            return None
        be = _d(payout.get("break_even")).get(side)
        if be is not None and (not _number(be) or abs(be - ref[0]) > .00006):
            return None
        if (_d(o.get("over")).get("payout") is None) != (_d(o.get("under")).get("payout") is None):
            return None
        # The native esports connector can send a second decimal quote
        # beside a fully priced pick'em pair. It is not the entry payout.
        paired_price = (book == "underdog" and payout.get("basis") == expected
                        and payout.get("modifier") == "standard" and be is not None
                        and all(_number(_d(payout.get("multiplier")).get(k))
                                and payout["multiplier"][k] == 1 for k in ("over", "under")))
        for k in ("over", "under"):
            leg = _d(o.get(k))
            mult = leg.get("payout")
            stated = _d(payout.get("multiplier")).get(k)
            if (leg.get("ask") is not None or (leg.get("price") is not None and not paired_price)
                    or (stated is not None and (not _number(stated) or stated != 1))
                    or (mult is None and book == "underdog")
                    or (mult is not None and (not _number(mult) or abs(mult - 1) > 1e-9))):
                return None
    return ref


def grade_reference(rec):
    """Explain the gap to the offer on the expanded card, never in slip EV.

    Omit comparison estimates, guesses about adjusted payouts and withheld
    decisions. The priced side of a whole-number market uses wins divided by
    wins plus losses, independently of how the source stores a push.
    """
    s, o = _d(rec.get("scout")), _d(rec.get("offer"))
    side = s.get("side")
    if (not s.get("grade") or not o.get("revision") or not o.get("offer_id")
            or not _number(o.get("line")) or side not in ("over", "under")
            or any(s.get(k) for k in ("hold", "std", "ap", "letter_held", "source_hold", "uncalibrated",
                                       "chance_withheld", "unavailable", "side_unavailable", "shadow"))
            or rec.get("view_only") or rec.get("extra") or _d(rec.get("state")).get("kind") != "ok"):
        return None
    q = own_chance(s, sport=rec.get("sport"))
    ref = _verified_reference(rec, side)
    if not ref or q is None or _d(s.get("offer_fact")).get("actionable") is False:
        return None
    return dict(side=side, be=round(ref[0], 8), basis=ref[1], decided=round(q, 8),
                reference=o["platform"] in PICKEM, push=bool(s.get("p_push")),
                revision=o["revision"], offer_id=o["offer_id"], line=o["line"],
                platform=o["platform"], p_side=s["p_side"])


PRICE_PENDING = "Check the exact entry payout before sizing this pick."
COMPARISON = "Research estimate. The sport model has no stake for this line."
ALLOCATED_ZERO = "The model allocated 0U to this line."      # slip_quality.price_zero reads these very words
_NAMES_A_STAKE = re.compile(r"(?<![\d.])(?!0(?:\.0+)?U)\d+(?:\.\d+)?U\b|smallest stake", re.I)


def _entry_text(q, ref, strict):
    if strict:
        label = "Listed odds" if ref[1] == "Listed price" else ref[1] + " reference"
        return f"{label} needs {ref[0]:.2%}. The estimate is {q:.2%} excluding pushes."
    return f"{ref[1]} needs {ref[0]:.1%} per pick. This estimate does not clear it."


def _blocked_text(raw, s, why, q, ref, strict):
    """Why this line has no stake, in the words of the rule that decided it. Only a line with a hold says it has one. A sentence about
    a price is made from this offer's own price, never kept from an earlier one. Words only: the stake is 0 either way."""
    if s.get("hold"):
        return "The model has a hold on this offer."
    if why == "entry_price" and ref and q is not None and q <= ref[0] + 5e-7:
        return _entry_text(q, ref, strict)
    if why == "price_pending" and ref is None:
        return PRICE_PENDING
    if why == "comparison":
        return COMPARISON
    for x in (raw, s) if why not in ("entry_price", "price_pending") else ():
        own = x.get("stake_reason")
        if x.get("no_stake") == why and isinstance(own, str) and "has a hold" not in own and "%" not in own:
            own = own.removesuffix("Stake 0U.").strip()
            if own and "Stake " not in own and not _NAMES_A_STAKE.search(own):          # "A Lean carries 0.5U." is no reason for 0U
                return own if own.endswith(".") else own + "."
    return "Research only."


def _apply(rec, original, *, strict=False, board=False):
    s = _d(rec.get("scout"))
    side = s.get("side")
    if not strict and (side not in ("under", "over") or s.get("std")):
        return rec
    raw = _d((original or rec).get("scout"))
    if s.get("units") is None and not s.get("grade"):
        return rec
    q = own_chance(s, sport=rec.get("sport"))
    ref = _verified_reference(rec, side) if strict else reference(rec, side)
    native = own_chance(raw, sport=rec.get("sport")) if strict and raw.get("side") == side else None
    board = (board and s.get("stake_basis") == "board" and not s.get("ap")
             and raw.get("no_stake") in (None, "grade_only") and raw.get("ga") == "ga-1")
    why = ""
    prior = _d(s.get("sizing"))
    if (prior.get("version") == VERSION and s.get("units") == 0 and s.get("no_stake")
            and prior.get("reason") == s.get("no_stake")):
        # Several read paths revisit a priced member copy. Its decision is a
        # ceiling, but its explanation must never quote a different offer.
        same_terms = ((ref is None and "be" not in prior and "basis" not in prior)
                      or (ref and prior.get("be") == round(ref[0], 6) and prior.get("basis") == ref[1]))
        same_side = prior.get("side") == side
        still_manual = not prior.get("manual") or _manual_box(rec, side)
        same_row = (original is None or original is rec or original.get("scout") == s)
        if (same_terms and same_side and same_row and still_manual
                and not s.get("hold") and not s.get("chance_withheld")
                and (s.get("no_stake") != "entry_price" or (ref and q is not None and q <= ref[0] + 5e-7))):
            return rec
    ap = s.get("ap")
    # A supplementary history estimate can replace a missing stat model for
    # comparison. It never clears a role, calibration, availability or price veto.
    missing = ap in COMPARABLE and _d(raw.get("hold")).get("short") in NO_FORECAST
    # A listed history can still settle by exact game and player IDs even
    # though the model never sized it. Eligibility here is personal only.
    inventory = (rec.get("inventory_only") is True and rec.get("research_only") is True
                 and rec.get("slip_ok") is False and not rec.get("price_ladder_only")
                 and s.get("read_rev") == "line-only" and not s.get("forecast_at")
                 and s.get("units") == 0 and s.get("no_stake") == "unmatched_forecast"
                 and raw.get("no_stake") in (None, "unmatched_forecast"))
    blocked = (s.get("hold") or (raw.get("hold") and not missing)
               or (((raw.get("no_stake") and not board) or s.get("no_stake")) and not inventory)
               or (strict and any(a.get("std") or a.get("pe") is False or a.get("pb") for a in (s, raw)))
               or any(a.get(k) for a in (raw, s) for k in ("uncalibrated", "chance_withheld", "source_hold", "reliability",
                                                            "letter_held", "unavailable", "side_unavailable", "shadow", "hltv_retry"))
               or any(_d(a.get("offer_fact")).get("actionable") is False for a in (s,raw))
               or rec.get("view_only") or (rec.get("inventory_only") and ap not in COMPARABLE)
               or _d(rec.get("state")).get("kind") not in (None, "fresh", "ok", "ready", "live"))
    if blocked:
        why = raw.get("no_stake") or s.get("no_stake") or "model_hold"
        detail = _blocked_text(raw, s, why, q, ref, strict)
    elif inventory:
        why, detail = "unmatched_forecast", "Research only. No sport model forecast matches this offer."
        if raw.get("period_forecast") or s.get("period_forecast"):                     # the sentence of grade_every._supported_stake, without its stake
            detail = derived_forecast.research(raw.get("period_forecast") or s.get("period_forecast"))
    elif ap in SOURCE_ONLY or q is None:
        why, detail = "source_only", "This estimate lacks a priced forecast."
    elif ref is None:
        why, detail = "price_pending", PRICE_PENDING
    elif q <= ref[0] + 5e-7:
        why, detail = "entry_price", _entry_text(q, ref, strict)
    elif raw.get("side") and raw.get("side") != side:
        why, detail = "model_hold", "The original forecast favors the other side."
    elif strict and raw.get("side") == side and native is None:
        why, detail = "source_only", "The original probability cannot be verified for this line."
    elif native is not None and native <= ref[0] + 5e-7:
        why, detail = "entry_price", f"The original estimate of {native:.2%} does not clear {ref[0]:.2%} on this offer."
    elif ap in COMPARABLE:
        why, detail = "comparison", COMPARISON
    elif board:
        return rec
    elif (rec.get("sport") in ("nba", "nfl") and _d(raw.get("validation")).get("kind") == "research"
          and raw.get("grade") and raw.get("units_model", raw.get("units")) == 0 and not ap and not raw.get("ga")):
        # These two feeds never allocate units. An explicitly requested
        # research pool can rank the sport's own predictions. This is not
        # an allocation, including when the displayed letter is strong.
        why, detail = "research", "The probability clears the reference. The model assigned no stake." if strict else "Research grade."
    elif any(not _number(v) or v <= 0 for x in (raw, s) for v in (x.get("units"), x.get("units_model", x.get("units")))):
        # The sport can publish a research-only prediction or withhold an
        # allocation. Neither a fresh letter nor a second book creates one.
        why, detail = "model_hold", ALLOCATED_ZERO
    if not why:
        cap = min(v for x in (raw, s) for v in (x["units"], x.get("units_model", x["units"])))
        if s["units"] > cap:
            return dict(rec, scout=dict(s, units=cap, stake_reason=f"The model limits this line to {cap:g}U."))
        return rec
    record = {"version": VERSION, "reason": why, "side": side}
    if not blocked and ap in COMPARABLE and s.get("ga") and (why in ("entry_price", "comparison", "price_pending") or inventory) and _manual_box(rec, side):
        record["manual"] = True
    if ref:
        record.update(be=round(ref[0], 6), basis=ref[1])
    size = dict(s, units=0., sizing=record, stake_reason=detail + " Stake 0U.")
    if why != "research":
        size["no_stake"] = why
    size.pop("featured", None)
    size.pop("stake_basis", None)
    size.pop("stake_until", None)
    out = dict(rec, scout=size)
    if _d(rec.get("parity")).get("sizes_pct") is not None:
        out["parity"] = {k: v for k, v in rec["parity"].items() if k != "sizes_pct"}
    return out
