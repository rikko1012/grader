"""A dated Dota forecast can arrive before its line's own match history."""


def missing(rec):
    """Compact reads can omit windows. A supplied L10 must reconcile."""
    if not isinstance(rec, dict) or rec.get("sport") != "dota":
        return False
    sc = rec.get("scout") or {}
    if not sc.get("forecast_at") or not sc.get("model_version"):
        return False
    from member_coverage import _history, _number
    history = rec.get("history", {})
    return (not _number(sc.get("projection")) or not isinstance(history, dict)
            or ("l10" in history and _history(rec) != "history_ready"))


def held(rec):
    """Remove the allocation on a copy, retaining the dated prediction."""
    sc = dict(rec["scout"])
    fact = sc.get("offer_fact") or {}
    if fact.get("actionable") is False or fact.get("stake"):
        # Preserve the offer's own explanation and its no-pick display.
        sc.update(units=None if sc.get("units") is None else 0., units_model=0.)
    elif sc.get("ga") == "ga-1" and not sc.get("ap"):
        sc.update(units=0., units_model=0., no_stake="model_zero", stake_reason="No stake on this grade.")
    else:
        sc.update(units=0., units_model=0., no_stake="missing_history",
                  stake_reason="No verified recent sample or player projection for this market. Stake 0U.")
    for key in ("featured", "stake_basis", "stake_until"):
        sc.pop(key, None)
    out = dict(rec, scout=sc, research_only=True, slip_ok=False)
    if "sizes_pct" in (rec.get("parity") or {}):
        out["parity"] = {k: v for k, v in rec["parity"].items() if k != "sizes_pct"}
    return out
