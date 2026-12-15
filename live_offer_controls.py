"""Render startup defaults for verified offer handling, independent of model releases."""

from __future__ import annotations

import os

# Keep the operational controls separate from promotion, fit, grade or stake flags.
# Each can be disabled in its own service without modifying a stored forecast.
WEB = {
    "dota_platform_freshness": "SCOUT_AUDIT1215_DOTAPLAT",
    "lol_offer_confirmation": "SCOUT_AUDIT1215_LOLCONFIRM",
    "extended_match_reserve": "SCOUT_AUDIT1215_POOLMATCH",
}


def start_render(env=None):
    """Apply before starting any workers. Explicit operator settings always win."""
    env = os.environ if env is None else env
    if env.get("RENDER", "").strip().lower() == "true":
        for switch in WEB.values():
            env.setdefault(switch, "1")


def status(env=None):
    """Only allowlisted booleans. A flag indicates configuration, not a fresh feed."""
    env = os.environ if env is None else env
    return {
        key: (
            env.get(flag) == "1"
            if key == "extended_match_reserve"
            else env.get(flag, "").strip().lower() in ("1", "yes", "true", "on")
        )
        for key, flag in WEB.items()
    }
