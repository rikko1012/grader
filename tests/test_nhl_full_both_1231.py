"""Two-sided, exact full-game PP research during a short gap between worker publications."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

import workspace_ladders
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire, nhl_full as full
from sports.new_sports import member, nhl_full
from sports.tests.test_pp_nhl_period_research_1226 import NOW, offer
from tests.test_nhl_blink_1230 import C, ENV, at, periods, site
from tests.test_nhl_full_1230 import block, card, feed, worker


def both(site, mixed=False):
    site.offers[-1]["sides"]["under"] = {"multiplier": None}
    if mixed:  # Exercise priority with the ordinary over-only row LAST on the wire.
        site.offers.append(offer("assists", scope="full_game", label="Assists", offer_id="8001"))


def test_verified_pair_survives_without_a_forecast_or_a_clock_extension(site):
    both(site, mixed=True)
    sealed = worker(site)
    notes = sealed[nhl_full.PASS][1]
    assert "8001" in notes and set(notes[full.BOTH_FIELD]) == {"8000"}
    status, body = member.board(site.path, "nhl", {**ENV, member.switch_name("nhl"): "1"}, now=NOW)
    assert status == 200 and nhl_full.PASS not in json.loads(body)
    feed(site, 76)
    site.underdog(163)
    assert full.BOTH_FIELD not in block(site.read(180))
    live = site.read(248)
    plain = deepcopy(live)
    del block(plain)[full.BOTH_FIELD]
    before = site.shown(plain, 248)
    assert not before["8000"] and before["8001"] and periods(before) == 4
    rec = deepcopy(card()[2]["rec"])
    assert site.shown(live, 248) == dict(before, **{"8000": True})
    after = deepcopy(card()[2]["rec"])
    assert after.pop("history_until") == C + 300
    assert after.pop("history")["l10"]["n"] == 1 and not rec.pop("history")["l10"]
    assert after == rec and after["view_only"] and after["research_only"] and not after["slip_ok"]
    assert after["scout"]["units"] == 0 and after["scout"]["projection"] is None
    assert site.board(299.999)["8000"]
    assert not site.board(300)["8000"]


@pytest.mark.parametrize("change", [
    {"change": {"sides": {"over": {"multiplier": None}}}}, {"change": {"line": 1}},
    {"change": {"player_id": "nhl:prizepicks:453"}}, {"change": {"revision": "c" * 64}},
    {"change": {"event_id": "nhl:prizepicks:888"}}, {"other": 2.5}, {"witnessed": False}, {"gone": True},
])
def test_a_changed_term_withdrawal_or_gap_cannot_restore(site, change):
    both(site)
    worker(site)
    feed(site, 76, **change)
    assert not site.board(248).get("8000")
    feed(site, 249)  # Relisting cannot jump over a missing or changed capture.
    assert not site.board(251)["8000"]


@pytest.mark.parametrize("which", ["source", "roster", "event"])
def test_original_evidence_still_expires_first(site, which):
    both(site)
    worker(site, **{which: -21380})
    feed(site, 76)
    assert site.board(219.99)["8000"]
    assert not site.board(220)["8000"]


def test_no_cross_version_or_mutated_history(site):
    both(site, mixed=True)
    worker(site)
    feed(site, 76)
    live = site.read(248)
    copied = deepcopy(live)
    v2 = block(copied).pop(full.BOTH_FIELD)
    block(copied)[full.FIELD][2].update(v2[2])
    assert not site.shown(copied, 248)["8000"]
    forged = deepcopy(live)
    receipt, _, entries = block(forged)[full.BOTH_FIELD]
    ev, _, games = entries["8000"]
    compact, prices, _ = next(x for x in block(forged)["other"] if x[0][wire.OFFER.index("offer_id")] == "8000")
    entries["8000"][1] = full.seal(receipt, compact, prices[1], ev, games)
    assert not site.shown(forged, 248)["8000"]
    bad = deepcopy(live)
    block(bad)[full.BOTH_FIELD][2]["8000"][2]["games"][0][-1] += 1
    assert not site.shown(bad, 248)["8000"]


def test_v2_rollback_keeps_all_ordinary_research_and_prices(site):
    both(site, mixed=True)
    worker(site)
    feed(site, 76)
    live = site.read(248)
    assert site.shown(live, 248)["8000"]
    flags = web._price_flags("nhl")
    site.mp.setenv(full.BOTH_SWITCH, "0")
    assert web._price_flags("nhl") != flags
    legacy = deepcopy(live)
    del block(legacy)[full.BOTH_FIELD]
    assert site.read(248) == legacy
    shown = site.shown(live, 248)
    assert not shown["8000"] and shown["8001"] and periods(shown) == 4


@pytest.mark.parametrize("two,linked", [(True, False), (False, True)])
def test_linked_game_switch_is_independent(site, two, linked):
    import workspace_nhl_games
    both(site)
    worker(site)
    feed(site, 76)
    live = site.read(248)
    calls = []
    site.mp.setenv(full.BOTH_SWITCH, str(int(two)))
    site.mp.setenv(workspace_nhl_games.SWITCH, str(int(linked)))
    site.mp.setattr(web, "_nhl_linked_games", lambda *args: calls.append(True))
    assert site.shown(live, 248)["8000"] is two
    assert bool(calls) is linked


def test_web_and_wire_limits_favor_all_prior_rows(site):
    both(site, mixed=True)
    old = worker(site)
    raw = feed(site, 76)["research_prices"]
    legacy = deepcopy(site.read(248))
    del block(legacy)[full.BOTH_FIELD]
    before = site.shown(legacy, 248)
    used = sum(member._size(x["rec"]) + 1 for x in web._SNAP["nhl"]["index"].values() if x["row"].get("price_ladder_only"))
    site.mp.setattr(workspace_ladders, "MAX_BOARD", used)
    assert site.board(248) == before and before["8001"] and not before["8000"]
    blank = deepcopy(legacy)
    del block(blank)[full.FIELD]
    site.mp.setattr(wire, "MAX_WIRE", member._size(legacy["research_prices"]) + 16)
    nhl_full.renew(blank, old, raw, C + 248, member.MAX_BYTES)
    assert blank == legacy


def test_no_spare_time_keeps_the_one_sided_pass(site):
    both(site, mixed=True)
    original = nhl_full.issue
    def delayed(*args, **kw):
        result = original(*args, **kw)
        site.mp.setattr(nhl_full, "time", SimpleNamespace(perf_counter=lambda: float("inf")))
        return result
    site.mp.setattr(nhl_full, "issue", delayed)
    doc = worker(site)
    assert set(doc[nhl_full.PASS][1]) == {"8001"}
    feed(site, 76)
    got = site.board(248)
    assert got["8001"] and not got["8000"] and periods(got) == 4
