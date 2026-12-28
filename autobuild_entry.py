"""A rejection screen for assembled drafts. No quote, stake or member EV.

The offer check is independent of the requested entry. Here the complete set
also has to clear its own published base tiers using conservative win masses.
Never infer a joint probability, a modifier rule or a push reversion rate.
"""
import math

import offer_sizing
import workspace_rules as rules
from gradecore import payouts


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def tiers(book, kind, size):
    """Gross multiple by losses, cross-checked against the member rules."""
    try:
        if not payouts.in_app(book, kind, size):
            return None
        table = payouts.tiers(book, kind, size)
        if not table:
            return None
        rates = {size - hits: v for hits, v in table.items()}
        if book == "prizepicks":
            pp = rules.pp_payout(kind, size)
            check = pp and pp.get("flex", {0: pp["multiple"]})
        elif book == "underdog" and kind == "flex":
            # The four-pick app rules conflict with the help article.
            # The lower help-center table can screen a draft, never quote it.
            check = rules.UD_FLEX.get(size)
        elif book == "underdog" and kind == "standard":
            check = {0: rules.payout_multiple(kind, size)}
        else:
            return None
        if (rates != check or not rates.get(0) or set(rates) != set(range(len(rates)))
                or any(not _number(v) or v < 0 for v in rates.values())
                or any(rates[i] > rates[i - 1] for i in range(1, len(rates)))):
            return None
        return rates
    except (AttributeError, KeyError, OSError, TypeError, ValueError, OverflowError):
        return None


def _mass(leg, book):
    """Unconditional win and probability of a decided result, before sort penalties."""
    mult = leg.get("multiplier")
    if (leg.get("book") != book or leg.get("line_type") != "standard"
            or not leg.get("event") or not leg.get("row_id") or leg.get("event") == "None"
            or not _number(leg.get("line")) or leg.get("unpriced")
            or (mult is None and book != "prizepicks")
            or (mult is not None and (not _number(mult) or mult != 1))):
        return None
    push = leg.get("p_push")
    if not _number(push) or not 0 <= push < 1:
        return None
    decided = 1 - push
    p = leg.get("rank_p")
    score = leg.get("selection_score", p)
    if not _number(p) or not _number(score):
        return None
    if leg.get("market_decided"):
        # The exact-book copy replaced the normal rank with a no-push price.
        p = score = p * decided
    if not (decided * .5 < min(p, score) <= max(p, score) <= decided + 1e-6):
        return None
    return min(p, score, decided), decided


def decided_return(masses, rates):
    """Contribution from fully decided outcomes alone, assuming separate games.

    Push paths have unknown nonnegative payouts. Even without assigning them
    a return, the known paths can suffice to cover the entry. Flex includes
    partial wins only on those same fully decided paths.
    """
    if len(rates) == 1:
        return rates[0] * math.prod(win for win, _ in masses)
    return math.prod(d for _, d in masses) * rules.flex_return([w / d for w, d in masses], rates)


def screen(book, kind, size, legs):
    if not offer_sizing.selection_enabled():
        return None
    return Screen(book, kind or ("power" if book == "prizepicks" else "standard"), size, legs)


class Screen:
    """One per build, including retries. Keep the cached input legs immutable."""
    def __init__(self, book, kind, size, legs):
        self.rates = tiers(book, kind, size)
        self.conflict = book == "underdog" and kind == "flex" and size not in rules.UD_FLEX_LISTED
        self.by_id = {id(l): _mass(l, book) for l in legs}
        self.rejected = False

    def candidates(self, legs):
        """Remove unusable prices before applying the search cap or preferred scope."""
        valid = [l for l in legs if self.by_id[id(l)]]
        if len(valid) < len(legs):
            self.rejected = True
        return valid

    def accepts(self, chosen):
        masses = [self.by_id[id(l)] for l in chosen]
        identities = {(l["sport"], l["row_id"]) for l in chosen}
        if self.rates and all(masses) and len(identities) == len(chosen):
            if len({(l["sport"], l["event"]) for l in chosen}) < len(chosen):
                # Only explicitly requested stacks can reach here. The shared
                # game stays a research draft, with no payout or all-hit claim.
                return True
            if decided_return(masses, self.rates) > 1 + 1e-9:
                return True
        self.rejected = True
        return False

    def bound(self, legs, size):
        """Best remaining win masses ignoring conflicts and push risk.

        The verified tiers are monotone with hits. This upper bound can stop
        an unprofitable dense slate before enumerating thousands of slips.
        """
        suffix = [()] * (len(legs) + 1)
        for i in range(len(legs) - 1, -1, -1):
            mass = self.by_id[id(legs[i])]
            if mass:
                suffix[i] = tuple(sorted((*suffix[i + 1], (mass[0], 1.)), reverse=True)[:size])
            else:
                suffix[i] = suffix[i + 1]

        def possible(chosen, i, need):
            prefix = [self.by_id[id(l)] for l in chosen]
            if (self.rates and all(prefix) and len(suffix[i]) >= need
                    and decided_return(prefix + list(suffix[i][:need]), self.rates) > 1 + 1e-9):
                return True
            self.rejected = True
            return False
        return possible

    def shortage(self, original, filled):
        if not self.rates:
            return "The payout table for this entry is unavailable. Try another entry type or size."
        if self.rejected:
            subject = "No other combination" if filled else "No combination"
            return f"{subject} met both the lineup rules and the base payout check. Try another entry type or size."
        return original

    def note(self, legs):
        if len({(l["sport"], l["event"]) for l in legs}) < len(legs):
            return " Research only. The app can change the payout for picks from one game."
        if self.conflict:
            return " Published payouts differ. Checked against the lower table. Confirm the payout in the app."
        if any(l.get("p_push") or float(l["line"]).is_integer() for l in legs):
            return " The base payout check gives no credit for pushes. Confirm the payout in the app."
        return " Checked against the base payout. Confirm the final terms in the app."
