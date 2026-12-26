"""pmod-1 (A3 coverage 2026-12-20, owner PDF "Payout modifiers: store each line's modifier and its own break-even; grade the
Goblin/Demon line against its real payout, not the standard one"): every board record carries `payout` - the line's modifier per
app and each side's OWN break-even, with the source of that number or the reason there is none.

Display / payload only: nothing here changes a side, chance, letter or stake (the walk-forward check of a grading rule on modified
payouts is cs2_scout_ops/logs/upgrade_1220/a3_modifiers/RESULT.md - see MODEL_VERSIONS.md for whether one shipped).

Per app (side = over / under):
  PrizePicks standard           2-pick Power 3x published table (payout_reference / gradecore pickem_payouts.json, owner-verified
                                2026-11-05): per-pick break-even 3 ** -1/2 = 57.7%
  PrizePicks goblin / demon /   None - PrizePicks publishes no goblin / demon payout and its feed carries none (prizepicks.directions
  promo                         writes 1.0 = "offered", not a payout); a promo line is "a standard Over / Under line with a boosted
                                payout" (prizepicks.py) whose boost is not published either. The break-even is never guessed
                                (grader.DEFAULTS pp_implied 0.65 / 0.35 has no source).
  Underdog                      the side's payout_multiplier m (documented per-pick modifier, help article 13780101): m = 1.0 ->
                                2-pick Standard 3.5x published, 3.5 ** -1/2 = 53.5%. A modified pick has no verified threshold.
                                The historical classifier's assumed estimate is never an edge or an NBA/NFL member price.
  Sleeper / HotStreak           1 / the side's payout multiplier (entry = product of pick multipliers; the 65% price hold's number)
  Dabble                        1 / the side's price (its own unit; pairs sum to ~1.0 in 1/price - book_providers.json)
  sportsbooks (decimal price)   1 / price
  Splash                        the published probability; EPICK 1 / after-fee price (dfs_platforms.own_implied)
Flag: SCOUT_PAYOUT_MODIFIERS (ON unless "0"; "0" = no `payout` key anywhere, bodies byte-identical to before)."""
import math
import os

VERSION = "pmod-1"                                 # not "pm-1": that tag is LOL_RECORD_PER_PROP (MODEL_VERSIONS.md)
DFS_PAYOUT = ("sleeper", "hotstreak")
DFS_PRICE = ("dabble",)
LABEL = {"goblin": "Goblin", "demon": "Demon", "promo": "Promo", "standard": "Standard"}
PP_UNPUBLISHED = {"goblin": "PrizePicks does not publish the payout of a goblin pick",
                  "demon": "PrizePicks does not publish the payout of a demon pick",
                  "promo": "PrizePicks does not publish the boosted payout of a promo pick"}
# `basis` on a record is a short code (an NBA board carries ~7,000 records); the text for each code:
LEGEND = {"pp_power2": "PrizePicks 2-pick Power 3x (published table, owner-verified 2026-11-05)",
          "ud_std2": "Underdog 2-pick Standard 3.5x (published)",
          "ud_mod2": "Underdog 2-pick Standard 3.5x x this pick's multiplier (assumed rule - Underdog does not publish how modifiers combine)",
          "dfs_fixed": "1 / the app's own per-side payout multiplier (entry = product of picks)",
          "dfs_price": "1 / the app's own per-side price (entry = product of picks)",
          "own_implied": "the app's own implied chance per side",
          "price": "1 / the decimal price (exchange: the ask)"}


def enabled():
    return os.environ.get("SCOUT_PAYOUT_MODIFIERS", "1").strip().lower() not in ("0", "false", "off", "no")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _r(x):
    return round(x, 4) if _num(x) else None


def _side(rec, side):
    o = (rec.get("offer") or {}).get(side)
    return o if isinstance(o, dict) and o.get("offered") is True else None


def _standard(plat):
    """Use the same verified two-pick table as the board. No fallback multiplier."""
    from gradecore import parity
    table = parity.break_even(plat)
    return _r(table["be"]) if table else None


def classify(rec):
    """-> the `payout` block for one board record (pure)."""
    from gradecore import payouts
    offer, market = rec.get("offer") or {}, rec.get("market") or {}
    plat = str(offer.get("platform") or "").split(":", 1)[0]
    lt = str(market.get("line_type") or "unknown").lower()
    out = {"version": VERSION, "platform": plat, "modifier": "standard", "label": "Standard",
           "break_even": {"over": None, "under": None}, "multiplier": {"over": None, "under": None}, "basis": None,
           "assumed": False, "reason": None}
    be, mult = out["break_even"], out["multiplier"]
    if plat == "prizepicks":
        if lt in PP_UNPUBLISHED:
            out.update(modifier=lt, label=LABEL[lt], reason=PP_UNPUBLISHED[lt])
            return out
        if lt != "standard" or payouts.unpriced_pp(offer):
            out.update(modifier=lt, label=lt.title(), reason="PrizePicks payout for this line type is not known")
            return out
        v = _standard(plat)
        marks = [offer[s].get("payout") for s in ("over", "under")]
        if not v or any(m is not None and not (_num(m) and m == 1) for m in marks):
            out.update(reason="No verified standard payout for this line")
            return out
        be.update(over=v, under=v)
        out["basis"] = "pp_power2"
        return out
    if plat == "underdog":
        mods, standard = [], _standard(plat)
        for s in ("over", "under"):
            o = _side(rec, s)
            m = (o or {}).get("payout")
            if o is None or not _num(m) or m <= 0:
                continue
            mult[s] = _r(m)
            if m == 1:
                if lt == "standard":
                    be[s] = standard
            else:
                be[s] = _r(payouts.modifier_break_even(2, float(m)))
                mods.append(m)
        if mods:
            out.update(modifier="multiplier", label=" / ".join(f"{m:g}x" for m in mods), assumed=True,
                       basis="ud_mod2")
        else:
            out["basis"] = "ud_std2"
        if mult["over"] is None and mult["under"] is None:
            out["reason"] = "Underdog did not confirm a multiplier for this line"
        return out
    if plat in DFS_PAYOUT or plat in DFS_PRICE:
        field = "payout" if plat in DFS_PAYOUT else "price"
        for s in ("over", "under"):
            m = (_side(rec, s) or {}).get(field)
            if _num(m) and m > 1:
                mult[s] = _r(m)
                be[s] = _r(1.0 / m)
        out.update(modifier="fixed" if plat in DFS_PAYOUT else "price", label="Fixed payout" if plat in DFS_PAYOUT else "Price",
                   basis="dfs_fixed" if plat in DFS_PAYOUT else "dfs_price")
        return out
    # books / exchanges / other DFS: the price itself
    try:
        import dfs_platforms
        if plat in ("splash", "epick"):
            for s in ("over", "under"):
                if _side(rec, s):
                    be[s] = _r(dfs_platforms.own_implied(plat, rec, s))
            out.update(modifier="price", label="Price", basis="own_implied")
            return out
    except Exception:                               # noqa: BLE001 - no table: the block says so below
        pass
    for s in ("over", "under"):
        o = _side(rec, s) or {}
        if _num(o.get("ask")) and 0 < o["ask"] < 1:
            be[s] = _r(o["ask"])
        elif _num(o.get("price")) and o["price"] > 1:
            be[s] = _r(1.0 / o["price"])
    out.update(modifier="price", label="Price", basis="price")
    if be["over"] is None and be["under"] is None:
        out["reason"] = "No current price"
    return out


def released_chance(rec):
    """Grader's published side, conditional on a decision for the two sports boards.

    Neither an old price nor another book's read may reveal a held forecast by subtraction.
    """
    s = rec.get("scout") or {}
    o, extra = rec.get("offer") or {}, rec.get("extra") or {}
    side, p = s.get("side"), s.get("p_side")
    if (side not in ("over", "under") or not _num(p) or not 0 <= p <= 1 or s.get("chance_withheld")
            or s.get("letter_held") or s.get("hold") or s.get("uncalibrated")
            or (s.get("offer_fact") or {}).get("actionable") is False or rec.get("inventory_only")
            or (rec.get("state") or {}).get("kind") not in (None, "ok", "fresh", "ready")
            or (rec.get("event") or {}).get("status") not in (None, "scheduled")
            or o.get("platform") and not _side(rec, side)):
        return None
    if rec.get("sport") not in ("nba", "nfl") and (rec.get("sport") or s.get("p_push") is None):
        return p
    if extra and (not extra.get("own_record") or extra.get("line_chance")):
        return None
    po, pu, push = s.get("p_over"), s.get("p_under"), s.get("p_push")
    if (not all(_num(x) and 0 <= x <= 1 for x in (po, pu, push)) or push >= 1
            or abs(po + pu + push - 1) > .0002 or abs(p - s["p_" + side]) > .0002):
        return None
    p = p / (1 - push)
    if not 0 <= p <= 1:
        return None
    shown = s.get("shown") or {}
    if shown.get("basis") == "excl_push":
        value = shown.get("p_side", shown.get("p_" + side))
        if (not _num(value) or not 0 <= value <= 1 or abs(value - p) > .0002
                or not _num(shown.get("p_push")) or abs(shown["p_push"] - push) > .0002):
            return None
        return value
    return p


def side_edge(rec, block=None):
    """Model minus own break-even as a fraction. An assumption is never a price."""
    block = block or rec.get("payout") or {}
    side = (rec.get("scout") or {}).get("side")
    b = (block.get("break_even") or {}).get(side)
    if block.get("assumed") or not _num(b) or not 0 < b < 1:
        return None
    p = released_chance(rec)
    if p is None:
        return None
    return round(p - b, 4)


def compact(blk):
    """The block as sent on a board record: empty values left out (an NBA board carries ~7,000 records - bounded payload). The
    platform is the record's own offer.platform, so it is not repeated."""
    out = {k: v for k, v in blk.items() if k not in ("platform", "version") and v is not None and v is not False}
    if out.get("label") == LABEL.get(out.get("modifier"), str(out.get("modifier")).title()):
        out.pop("label")                            # derivable from modifier; kept only where it carries numbers (UD "0.85x")
    for k in ("break_even", "multiplier"):
        d = {s: v for s, v in (blk.get(k) or {}).items() if v is not None}
        if d:
            out[k] = d
        else:
            out.pop(k, None)
    return out


def attach(rec):
    """In place: rec["payout"] (flag on). Never raises: a record it cannot read gets no block. Call it LAST, after every step
    that can change the record's side, chance or hold (workspace_books._quote_row re-attaches after bt-1210 / po-1204): the
    block is rebuilt from the record as it stands, and a block copied from another platform's record is dropped first."""
    if not isinstance(rec, dict):
        return rec
    rec.pop("payout", None)
    if not enabled():
        return rec
    try:
        blk = classify(rec)
        modified = blk.get("assumed")
        skip_assumption = rec.get("sport") in ("nba", "nfl")
        if modified and rec.get("sport") == "cs2":
            import underdog
            skip_assumption = underdog.balanced_on()
        if modified and skip_assumption:
            # Preserve the observed multipliers. Do not publish the hypothetical
            # threshold or an implied standard threshold on the other leg.
            blk.update(break_even={}, reason="Underdog does not publish how modified picks combine")
        e = side_edge(rec, blk)
        if e is not None:
            blk["edge_vs_own_break_even"] = e
        rec["payout"] = compact(blk)
    except Exception:                               # noqa: BLE001 - display layer only
        pass
    return rec


