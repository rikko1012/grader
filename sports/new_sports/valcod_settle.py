"""valcod-settle-1220: settlement rules for Valorant / CoD pick'em lines that ns-settle-1 holds as 'rule_unverified'.

Why (measured 2026-12-20): the live model side record (ops model_side_record, 30 days) had Valorant 242 of 318 and CoD 227 of
241 selected two-sided lines stuck at pending 'rule_unverified', so no Valorant / CoD cohort can ever reach NS-REL-3's 300 settled
offers, and the lines that DID settle are a biased subset. On the VLR history (Dec 2025 - Dec 2026, 32,918 Maps 1-2 player-series)
a Maps 1-2 line settles today only when no map 3 was played and neither map went to overtime: 46.7% of series, mean 27.6 kills
against 29.2 for all series - the scored sample leans to Unders by construction. CoD (Bo5): 96% of Maps 1-2 series play a map 3.

What this adds (rules only; the settlement code itself, sports/new_sports/settle.py, is NOT edited: its source is hashed into
private trial versions - counts-1, deployment-2 - and its VERSION into NS-REL-3):

  SCOUT_VALCOD_UD_RULES (default "1"; "0" = ns-settle-1 exactly)  Underdog, official page on file
      valorant_overtime -> grade. Underdog esports scoring (help 10905524, text saved in
      research/cs2_accuracy_2y/PLATFORM_RULES.md, read 2026-10-23): "For CS and Valorant, overtime stats in the maps for the
      player's projections DO count toward a player's projection." settle.py recorded this rule as unknown with the note
      "covers LoL/Dota/CoD only"; the same page states the Valorant clause.
  SCOUT_VALCOD_PP_RULES (default "1"; "0" = ns-settle-1 exactly)  PrizePicks, registered assumption (basis recorded)
      maps_beyond_scope_played -> grade, valorant_overtime -> grade. PrizePicks publishes no esports page (dota_settlement.py,
      checked 2026-12-03). The same registered assumption A1 already settles PrizePicks Dota ("a scoped prop counts its named
      maps only", gradecore/dota_settlement.RULES['prizepicks']['maps_outside_scope']), and the CS2 board has always settled
      PrizePicks Maps 1-2 kills from maps 1-2 with overtime included (HLTV totals). Every receipt names the rule and its basis
      'registered_assumption', so an assumption-backed result is always countable separately.

Applied by settle_from_history() below, the ONE call the shadow settlement runner makes per offered side (shadow.py, tagged
valcod-1220).

Stamp + rollback (review 2026-12-20):
  * A receipt that an overlay rule actually decided carries settle_overlay = OVERLAY_ID (tag + sha of the rule table). A
    receipt the overlay did not change stays byte-identical to ns-settle-1 (no stamp).
  * Private trials whose versions hash settle.py only (counts-1, deployment-2, opponent / workload trials, the residual
    challenger, workload recovery) skip stamped receipts (shadow.settle_one, workload_recovery._reconcile, tagged
    valcod-1220), so they see exactly what they saw before this overlay.
  * withdrawn(): with a platform's switch at "0", its stamped receipts read as rule_unverified in the release evaluator and
    are left off member Track (member.settle_answers). The receipts themselves stay (append-only); setting the switch back
    to "1" counts them again. The switch must be set on BOTH the worker (settlement, evaluator) and the web process (Track). Rules are overlaid on settle.RULES only for the duration of one Valorant / CoD call, under a lock; every other
sport, and both platforms with the switches off, run settle.py unchanged. The runner is single threaded; the lock also keeps
a concurrent reader of settle.RULES from seeing the overlay outside a Valorant / CoD call made through this module.
Pending receipts retry at most every 72 h (shadow RETRY_PENDING_S), so the existing backlog settles without any backfill.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from contextlib import contextmanager

from . import settle

TAG = "valcod-settle-1220"
SPORTS = ("valorant", "cod")
UD_SWITCH = "SCOUT_VALCOD_UD_RULES"
PP_SWITCH = "SCOUT_VALCOD_PP_RULES"
ASSUMED = "registered_assumption"

_UD_OT = ("underdog 10905524 pick-em-scoring-esports: 'For CS and Valorant, overtime stats in the maps for the player's "
          "projections DO count toward a player's projection.' (page text: research/cs2_accuracy_2y/PLATFORM_RULES.md U1)")
_PP_A1 = ("registered assumption A1 (no PrizePicks esports page; gradecore/dota_settlement.RULES['prizepicks']"
          "['maps_outside_scope']): a scoped prop ('MAPS 1-2 Kills') counts its named maps only")
_PP_OT = ("registered assumption (no PrizePicks esports page): overtime rounds count in the map's box total, as on the CS2 "
          "board and Underdog's official Valorant rule")

OVERLAY = {
    "underdog": {"valorant_overtime": settle._r(settle.GRADE, settle.OFFICIAL, _UD_OT)},
    "prizepicks": {"maps_beyond_scope_played": settle._r(settle.GRADE, ASSUMED, _PP_A1),
                   "valorant_overtime": settle._r(settle.GRADE, ASSUMED, _PP_OT)},
}
SWITCH = {"underdog": UD_SWITCH, "prizepicks": PP_SWITCH}
OVERLAY_ID = TAG + ":" + hashlib.sha256(json.dumps(OVERLAY, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]
_LOCK = threading.RLock()


def on(platform, env=None):
    env = os.environ if env is None else env
    name = SWITCH.get(platform)
    return bool(name) and str(env.get(name, "1")).strip() == "1"


def overlay_for(offer, env=None):
    """-> the rule entries this offer's settlement adds ({} = settle.py unchanged)."""
    if not isinstance(offer, dict) or offer.get("sport") not in SPORTS:
        return {}
    platform = offer.get("platform")
    if platform not in OVERLAY or not on(platform, env):
        return {}
    rules = dict(OVERLAY[platform])
    if offer.get("sport") != "valorant":
        rules.pop("valorant_overtime", None)
    return rules


@contextmanager
def _rules(platform, extra):
    with _LOCK:
        table = settle.RULES[platform]
        saved = {k: table[k] for k in extra if k in table}
        table.update(extra)
        try:
            yield
        finally:
            for k in extra:
                if k in saved:
                    table[k] = saved[k]
                else:
                    table.pop(k, None)


def _stamp(receipt, extra):
    """Mark a receipt that an overlay rule decided (named in rules_applied); anything else is left exactly as settle.py made it."""
    used = {x.get("rule") for x in (receipt.get("rules_applied") or []) if isinstance(x, dict)}
    if used & set(extra):
        receipt["settle_overlay"] = OVERLAY_ID
    return receipt


def withdrawn(receipt, env=None):
    """True for a receipt decided by an overlay rule whose platform switch is now "0" (rollback): callers treat it as
    rule_unverified (release evaluator) or leave it off member Track."""
    return (isinstance(receipt, dict) and "settle_overlay" in receipt
            and (receipt["settle_overlay"] != OVERLAY_ID or not on(receipt.get("platform"), env)))


def settle_from_history(root, offer, identity, side, *, env=None, **kw):
    """settle.settle_from_history with this module's rules for Valorant / CoD; identical call for everything else."""
    extra = overlay_for(offer, env)
    if not extra:
        return settle.settle_from_history(root, offer, identity, side, **kw)
    with _rules(offer["platform"], extra):
        return _stamp(settle.settle_from_history(root, offer, identity, side, **kw), extra)


def settle_rows(offer, identity, side, rows, *, env=None, **kw):
    """settle.settle (pure, rows supplied) with the same overlay - for tests and replays."""
    extra = overlay_for(offer, env)
    if not extra:
        return settle.settle(offer, identity, side, rows, **kw)
    with _rules(offer["platform"], extra):
        return _stamp(settle.settle(offer, identity, side, rows, **kw), extra)
