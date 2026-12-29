"""A half-time research log belongs on both surfaces, never in a forecast."""
import copy
import json
from datetime import datetime, timezone

import pytest

from tests.test_soccer_first_half_card_1226 import facts  # noqa: F401
import workspace_expansion as view


def checked(facts):
    o, log, proof, doc, now = facts
    row = json.loads(view._build(None, "soccer")[1])["records"][0]
    # The forecasted board encodes "no observed first halves" with n=0.
    zero = {"n": 0, "over": 0, "under": 0, "push": 0}
    row["history"].update({k: dict(zero) for k in ("l5", "l10", "l20")})
    row["scout"].update(side="under", grade="A", projection=.31, p_side=.68)
    row["event"].update(lock_utc=o["start"])
    k = ("underdog", row["offer"]["offer_id"])
    item = dict(offer=o, research=log, first_half_log=proof, rec=row,
                forecast=dict(side="under", p_side=.68, sample=3, component_model="first_half_goals"))
    return row, item, k, doc["sources"], now


@pytest.mark.parametrize("mode", ["forecast", "point", "empty", "nulled"])
def test_empty_count_does_not_mask_verified_starts_on_a_forecast(facts, mode):
    row, item, key, feeds, now = checked(facts)
    if mode in ("point", "empty"):
        item["forecast"] = None
    if mode in ("point", "nulled"):
        row["history"].update(l5=None, l10=None, l20=None)
    original = copy.deepcopy(item)
    rows, due = view._board_samples([row], {key:item}, feeds, now)
    assert "research_sample" in rows[0]
    proof = rows[0].pop("research_sample")
    assert proof["kind"] == "first_half_starts"
    assert proof["l10"] == dict(n=2, over=1, under=1, push=0)
    assert proof["avg10"] == .5 and proof["line"] == .5
    assert due == pytest.approx(now+295, abs=.01, rel=0)
    assert rows[0] == row and item == original
    assert not row["history"]["l10"] or row["history"]["l10"]["n"] == 0


@pytest.mark.parametrize("bad", [
    "live", "league", "player", "changed_line", "revision", "foreign", "fallback", "moved",
    "has_results", "conflict", "false_n", "switch", "stale", "lock", "started", "unknown_lock",
    "bad_stat", "rolled", "empty_proof", "alt", "suspended", "future"
])
def test_only_current_starter_receipts_can_supplement_the_row(facts, monkeypatch, bad):
    row, item, key, feeds, now = checked(facts)
    def iso(seconds):
        return datetime.fromtimestamp(now+seconds,timezone.utc).isoformat()
    if bad == "live": row["event"]["status"] = "started"
    if bad == "league": row["sport"] = "tennis"
    if bad == "player": item["first_half_log"]["identity"]["player_id"] += "9"
    if bad == "changed_line": row["offer"]["line"] = 1.5
    if bad == "revision": item["offer"]["revision"] = "changed"
    if bad == "foreign": item["first_half_log"]["rows"][0][0] = "soccer:espn:ita.1:1:1"
    if bad == "fallback": feeds["underdog"]["carried"] = True
    if bad == "moved": item["offer"]["team"] += " B"
    if bad == "has_results": row["history"]["l10"].update(n=2, over=2)
    if bad == "conflict": row["history"]["l5"]["over"] = 3
    if bad == "false_n": row["history"]["l10"]["n"] = False
    if bad == "switch": monkeypatch.setenv("SCOUT_SOCCER_FIRST_HALF_LOG", "0")
    if bad == "stale": item["offer"]["observed_at"] = iso(-300)
    if bad == "lock": row["event"]["lock_utc"] = iso(0)
    if bad == "started": row["event"]["started"] = True
    if bad == "unknown_lock": row["event"]["lock_utc"] = "invalid"
    if bad == "bad_stat": row["market"]["stat"] = "shots"
    if bad == "rolled": row["market"]["period"] = "regulation"
    if bad == "empty_proof": item["first_half_log"] = {}
    if bad == "alt": row["price_ladder_only"] = True
    if bad == "suspended": row["event"]["locked"] = True
    if bad == "future": item["offer"]["observed_at"] = iso(1)
    rows = [row]
    assert view._board_samples(rows, {key:item}, feeds, now, {key:item}) == (rows, float("inf"))


def test_sample_clock_never_passes_early_lock(facts):
    row, item, k, feeds, now = checked(facts)
    row["event"]["lock_utc"] = datetime.fromtimestamp(now+10, timezone.utc).isoformat()
    shown, due = view._board_samples([row], {k:item}, feeds, now)
    assert due == now + 10
    assert shown[0]["research_sample"]["until"] == int(due * 1000)
    assert "research_sample" not in view._board_samples([row], {k:item}, feeds, due)[0][0]
