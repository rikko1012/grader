"""Owner order Dec 25, 2026, fault 1: no win rate under a pick, in an answer or in a slip's words. The public record page and the
admin's slip audit keep theirs; the order of the picks does not move."""
import re
from pathlib import Path

import autobuild_log
import slip_audit
import slip_quality as sq
import workspace_api
import workspace_rules

ROOT = Path(__file__).resolve().parents[1]
RATE = re.compile(r"\bwon\b|settled picks|\d of \d+ settled|win rate|hit rate", re.I)


def leg(i, p, band):
    return {"key": f"prizepicks|{i}", "book": "prizepicks", "row_id": str(i), "sport": "nfl", "event": f"e{i}", "start": "2026-12-25T18:00:00Z",
            "player": f"P{i}", "player_key": f"p{i}", "team": f"T{i}", "headshot": None, "stat": "receptions", "stat_label": "Receptions",
            "period": "full", "period_label": "Full game", "line": 4.5, "line_type": "standard", "side": "over", "p": p, "grade": "B",
            "grade_label": "B Over", "revision": 1, "model_version": "m1", "rank": i, "rank_p": p, "band": band, "multiplier": None, "research": True}


BAND = {"sport_band": True, "band": "55-60%", "stat": None, "side": None, "n": 861, "matches": 300, "printed": .575, "observed": .516}


def test_a_generated_slip_carries_no_win_rate():
    slip = {"platform": "prizepicks", "entry_type": "power", "legs": [leg(1, .57, BAND), leg(2, .61, None)], "all_hit": None,
            "payout": None, "why": sq.why_line([leg(1, .57, BAND), leg(2, .61, BAND)], 12, True, False), "same_match": False}
    out = workspace_api._wire_slip(slip, None, __import__("datetime").datetime(2026, 12, 25, tzinfo=__import__("datetime").timezone.utc))
    assert not RATE.search(str(out)), out
    assert [bool(l.get("no_record")) for l in out["legs"]] == [False, True]        # the page's one note still knows which leg has none


def test_the_slip_advice_and_its_replacement_carry_no_win_rate():
    assert "band" not in sq._brief(leg(1, .57, BAND)) and not RATE.search(str(sq._brief(leg(1, .57, BAND))))


def test_an_ev_refusal_names_no_win_rate():
    gate = {"at_ts": 1000.0, "cells": {"t|kills|12": {"matches": 90, "bands": [
        {"lo": .57, "hi": .60, "label": "57-60%", "picks": 400, "earlier": 0, "printed": .585, "observed": .49, "ci": [.45, .53]}]}}}
    legs = [{"sport": "cs2", "match": f"m{i}", "line": 29.5, "line_type": "standard", "multiplier": None, "p": .585, "p_push": 0, "on_side": True,
             "tag": "t", "prop": "kills", "scope": "12"} for i in (1, 2)]
    out = workspace_rules.ev_status("underdog", "standard", legs, lambda: gate, 1000.0)
    assert out["available"] is False and not RATE.search(out["reason"]) and "49" not in out["reason"], out


def test_the_page_prints_no_saved_rate_either():
    """A batch saved before this release still holds the old sentence."""
    hub, up = (ROOT / "web" / n for n in ("upgrade-hub.js", "upgrade.js"))
    hub, up = hub.read_text(encoding="utf-8"), up.read_text(encoding="utf-8")
    assert "esc(l.gen.record)" not in hub and "h-batch-record" not in hub
    assert "adv.band" not in up and "record: l.record" not in up


def test_the_admin_audit_still_says_what_the_band_has_won():
    row = autobuild_log._leg(leg(1, .57, BAND))
    assert row["band"] == BAND and "band" not in autobuild_log._leg(leg(2, .61, None))
    assert slip_audit._record(row) == {"record": "NFL picks stated 55-60%: won 51.6% of 861 settled"}
    assert slip_audit._record({"sport": "nfl"}) == {}
    a, b = ({"platform": "prizepicks", "entry_type": "power", "legs": [autobuild_log._leg(leg(1, .57, x))]} for x in (BAND, None))
    assert autobuild_log._line_sig(a) == autobuild_log._line_sig(b)                # a slip is still written once
