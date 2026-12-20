"""os-3 (owner 2026-12-01, item 4): unavailable sides and one-sided offers. DISPLAY / SERVING LAYER ONLY.

Owner's words: "Do not force units onto unavailable sides. An unavailable side must not appear actionable or enter generated
slips. For one-sided low-probability offers, don't invent units or use an arbitrary 50% threshold: eligibility depends on the
actual payout, settlement rules and validated staking policy. Review the 'Lean Over at 11.8%' presentation so a model estimate
cannot be mistaken for a recommendation."

Every board record (CS2 workspace_api.record_of, NBA / NFL workspace_sports.record_of, soccer / tennis workspace_expansion._record)
passes through apply() inside its cached build. The record's own grader values - scout.side, p_side / p_over / p_under, grade,
read_rev, projection, offer.revision - are NEVER changed (the pick log, saved slips, My Picks receipts and the audits key on
them). apply() only adds scout.offer_fact and withdraws a stake that has no pick behind it:

  side_not_offered        Grader's side is not offered on this line (CS2 / LoL / NBA / NFL: scout.side is the MODEL's side,
                          which the app may not list). Not actionable: no units, "Under not offered".
  model_side_not_offered  A one-sided line whose graded side is the offered one while the model's own chances favour the side the
                          app does not list (soccer / tennis: sports/expansion_forecasts grades the best OFFERED side, so an
                          Over-only line reads side 'over' at 11.8%). Not actionable: no units; members read the model's real
                          estimate, "Model: Under 88.2% · only Over offered", never "Lean Over". The test is the model's own two
                          chances (p_under > p_over), not a stake threshold. The same fact marks a one-sided sportsbook /
                          exchange line with NO Grader side (NBA / NFL research rows) whose model chances favour the missing side.
  one_sided               A one-sided line on the model's own side. Actionable as today (slip rules unchanged: soccer / tennis
                          one-sided lines are never slip legs, slip_quality / check_leg). Its stake follows payout_cover()
                          (default ON since 2026-12-20; rollback SCOUT_ONESIDED_STAKE_RULE=0).

Rollback: SCOUT_SIDE_FACTS=0 (read per build; joins units_all.key(), so every cached body that carries stakes rebuilds).
Root module: sports/ never imports it.
"""
import math
import os

VERSION = "os-3"
SIDES = ("over", "under")
WORD = {"over": "Over", "under": "Under"}
PICKEM = ("prizepicks", "underdog")
EXCHANGES = ("polymarket", "kalshi")
_OFF = ("0", "false", "off", "no")


def enabled():
    """Default ON: an unavailable side is never actionable (adds a fact and removes a stake that had no pick behind it)."""
    return os.environ.get("SCOUT_SIDE_FACTS", "1").strip().lower() not in _OFF


def stake_rule_on():
    """Default ON since 2026-12-20 (owner Dec 1: one-sided eligibility follows the actual payout; owner Dec 20: "No more shadow
    tests"): a one-sided stake follows payout_cover(). Rollback SCOUT_ONESIDED_STAKE_RULE=0 (or false / off / no)."""
    return os.environ.get("SCOUT_ONESIDED_STAKE_RULE", "1").strip().lower() not in _OFF


def key():
    """This layer's part of a cache key: empty at the defaults (so units_all.key() reads as before), else the flags."""
    on, rule = enabled(), stake_rule_on()
    return () if (on and rule) else (("sf", on), ("osr", rule))


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _offered(rec, side):
    return bool(((rec.get("offer") or {}).get(side) or {}).get("offered"))


def _shown(sc):
    """pb-2 (workspace_sports scout.shown): the chances an "excl_push" record PRINTS (excluding pushes), else None."""
    sh = sc.get("shown")
    return sh if isinstance(sh, dict) and sh.get("basis") == "excl_push" else None


def model_side(sc):
    """(side, chance) the model itself favours: the larger of its two chances when both are known (a tie = no side), else the
    record's own side and chance (CS2 / LoL rows carry the chance of their side only, and that side IS the model's). The
    chance is the one the record PRINTS (pb-2: excluding pushes on an NBA whole line; the same side either way)."""
    sh = _shown(sc)
    po, pu = (sh.get("p_over"), sh.get("p_under")) if sh else (sc.get("p_over"), sc.get("p_under"))
    if _num(po) and _num(pu):
        if po > pu:
            return "over", po
        if pu > po:
            return "under", pu
        return None, None
    s = sc.get("side")
    return (s, sc.get("p_side")) if s in SIDES and _num(sc.get("p_side")) else (None, None)


def pct(p):
    return f"{p * 100:.1f}%" if _num(p) else "—"


def _break_even(rec, side):
    """(break-even, payout words) of one side of this line from its ACTUAL payout, or (None, why) when no payout the
    staking policy is built on applies. Pick'em: the verified entry tables (gradecore/pickem_payouts.json, 2-pick: PrizePicks
    Power 3x, Underdog Standard 3.5x) are published for ordinary picks at a 1.0x pick payout; a one-direction PrizePicks line,
    a goblin / demon, and an Underdog pick at a modified payout (how modifiers combine is an assumption, payouts.MODIFIER_RULE)
    are not covered. Books: the decimal price itself; exchanges: the ask."""
    from gradecore import payouts
    o = (rec.get("offer") or {}).get(side) or {}
    book = (rec.get("offer") or {}).get("platform")
    lt = str((rec.get("market") or {}).get("line_type") or "standard").lower()
    if book == "prizepicks":
        if lt in ("goblin", "demon"):
            return None, f"PrizePicks does not publish the payout of a {lt} pick"
        return None, f"PrizePicks does not publish the payout of an {WORD[side]}-only line"
    if book == "underdog":
        m = o.get("payout")
        if not _num(m):
            return None, "Underdog did not confirm the multiplier for this side"
        if abs(m - 1.0) > 1e-9:
            return None, f"{m:g}x payout line"
        if lt not in ("standard", "over only", "under only"):
            return None, f"{lt} line payout is not published"
        return payouts.break_even("underdog"), "Underdog standard payout"
    if book in EXCHANGES:
        a = o.get("ask")
        return (a, f"{book.title()} ask {a:g}") if _num(a) and 0 < a < 1 else (None, "No current ask")
    d = o.get("price") if _num(o.get("price")) else o.get("payout")
    return (1.0 / d, f"price {d:g}") if _num(d) and d > 1 else (None, "No current price")


def payout_cover(rec):
    """(covered, member fact) for a one-sided line on the model's side. Covered = the actual payout is one the staking policy
    prices (gradecore.policy: a letter / stake only when the chance beats the payout's break-even), the line settles the way
    Grader reviews it, and the chance beats that break-even. No other threshold."""
    sc = rec.get("scout") or {}
    side = sc.get("side")
    if rec.get("slip_ok") is False:
        return False, "No stake: Grader does not settle this line"
    be, words = _break_even(rec, side)
    if be is None:
        return False, f"No stake: {words}"
    p = sc.get("p_side")                                 # the RAW chance: a push is not a win (platform push rule)
    if not _num(p):                                      # a held / withheld chance: never print a dash as if it were one
        return False, "No stake: Grader shows no chance on this line"
    if p <= be:
        if _shown(sc) and _num(p):                       # pb-2: never print the raw chance beside the printed one
            return False, f"No stake: counting a push as no win, the chance is under the {pct(be)} break-even of the {words}"
        return False, f"No stake: {pct(p)} is under the {pct(be)} break-even of the {words}"
    return True, None


def classify(rec):
    """The fact for one record, or None when its line offers both sides with Grader's side among them (nothing to add)."""
    sc = (rec or {}).get("scout") or {}
    side = sc.get("side")
    if rec.get("extra"):
        return None
    ov, un = _offered(rec, "over"), _offered(rec, "under")
    if side not in SIDES:
        # a line with no Grader side (NBA / NFL research rows: "No edge over books", "Priced far from even") that a sportsbook or
        # exchange prices on one side only, while the model's own two chances favour the side it leaves out: members read the
        # model's real estimate, never the offered side's low chance as if it were the read
        if ov == un or not (_num(sc.get("p_over")) and _num(sc.get("p_under"))):
            return None
        ms, mp = model_side(sc)
        off = "over" if ov else "under"
        if not ms or ms == off:
            return None
        return {"kind": "model_side_not_offered", "actionable": False, "text": f"Only {WORD[off]} offered",
                "model_side": ms, "model_p": mp, "label": f"Model: {WORD[ms]} {pct(mp)} · only {WORD[off]} offered"}
    if not _offered(rec, side):
        ps = (_shown(sc) or sc).get("p_side")             # pb-2: the printed chance
        return {"kind": "side_not_offered", "actionable": False, "text": f"{WORD[side]} not offered",
                "model_side": side, "model_p": ps if _num(ps) else None}
    if ov == un:
        return None
    ms, mp = model_side(sc)
    if ms and ms != side and not _offered(rec, ms):
        return {"kind": "model_side_not_offered", "actionable": False, "text": f"Only {WORD[side]} offered",
                "model_side": ms, "model_p": mp, "label": f"Model: {WORD[ms]} {pct(mp)} · only {WORD[side]} offered"}
    return {"kind": "one_sided", "actionable": True, "text": f"Only {WORD[side]} offered"}


def apply(rec):
    """In place, inside the cached builds. Returns rec."""
    if not enabled() or not isinstance(rec, dict):
        return rec
    c = classify(rec)
    if not c:
        return rec
    sc = rec["scout"]
    if not c["actionable"]:
        # no pick to stake: no units, no stake words (a '0U' beside it would read as a stake); the model's own number, when the
        # stake layer kept one, says 0 so no selection path (Auto-build, posts, exposure, 'Bets only') can count it
        sc.update(units=None, stake_reason=None)
        if "units_model" in sc:
            sc["units_model"] = 0.0
        if isinstance(sc.get("validation"), dict) and c["kind"] == "model_side_not_offered":
            sc["validation"] = dict(sc["validation"], detail=c["label"] + ". " + str(sc["validation"].get("detail") or "").strip())
    elif stake_rule_on():
        ok, why = payout_cover(rec)
        if not ok:
            c["stake"] = why
            sc.update(units=None, stake_reason=why)
            if "units_model" in sc:
                sc["units_model"] = 0.0
    sc["offer_fact"] = c
    return rec


def apply_all(recs):
    for r in recs or []:
        apply(r)
    return recs
