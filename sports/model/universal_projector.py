"""Private Phase 4 review of existing pregame receipts.

The offer line is a threshold only. No pregame forecast means no result.
Never replace the native model, lift a hold, recommend a side or fund a slip.
"""
from __future__ import annotations

import os

from . import correlation, edge_signals, prop_unlock

PROJECTOR_VERSION = "uproj-2"
_ON = ("1", "true", "yes", "on")


def enabled():
    return os.getenv("SPORTS_UNIVERSAL_PROJECTOR", "").strip().lower() in _ON


def project_prop(sport, stat, line, base_mean=None, component_means=None, context=None, validated_keys=None):
    """Legacy arguments grant no authority. Return an audit record, including on abstention.

    A valid target, its exact sm-1 forecast and two later two-sided book
    snapshots permit a comparison. All new forecast fields stay empty.
    """
    cap = prop_unlock.classify_prop(sport, stat)
    sp, st = cap["league"], cap["stat"]
    valid_line = edge_signals._number(line)
    if not enabled():
        result = edge_signals._empty("projector_disabled")
    elif cap["status"] == "unsupported":
        result = edge_signals._empty(cap["reason"])
    elif not valid_line:
        result = edge_signals._empty("invalid_line")
    elif (sp, st) in correlation.COMBO_COMPONENTS:
        result = edge_signals._empty("no_validated_combo_forecast")
    elif component_means is not None:
        result = edge_signals._empty("unexpected_components")
    elif cap["status"] != "supported":
        result = edge_signals._empty("native_market_required")
    else:
        result = edge_signals.evaluate_edge(sp, st, line, base_mean=base_mean, context=context)

    return dict(result, sport=sp, stat=st, line=line if valid_line else None,
                capability_status=cap["status"], projector_version=PROJECTOR_VERSION,
                projected=False, projection_mean=None, distribution=None,
                calibration_version=None, p_over=None, p_under=None, p_push=None,
                best_side=None, best_chance=None)
