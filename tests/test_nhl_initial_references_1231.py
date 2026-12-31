"""Use the original NHL publication clock only for proofs evaluated on that pass."""
from copy import deepcopy

import pytest

import grade_every as ge
import workspace_newsports as web
from offer_contracts import new_sports_prices as wire
from tests.test_nhl_linked_games_1229 import NOW, PP, UD, at, pack, slate  # noqa: F401


@pytest.mark.parametrize("market_id", range(3))
def test_initial_same_pass_matches_an_explicit_clock_without_changing_grades(slate, monkeypatch, market_id):
    doc, clock, market, snapshot, key = slate
    peer, log = market(market_id)
    renewed = snapshot()
    assert doc.pop("analysis_at") == doc["built_at"]
    original = deepcopy(doc)
    with monkeypatch.context() as mp:
        mp.setenv("SCOUT_NHL_LINKED_GAMES_1229", "0")
        baseline = snapshot()
    initial = snapshot()
    assert original == doc and initial["index"].keys() == baseline["index"].keys()
    item = initial["index"][key]
    before, rec = baseline["index"][key]["rec"], item["rec"]
    assert not before["history"]["l10"]
    assert rec["history"]["nhl_linked_games"] and rec["history"]["l10"] == dict(n=5, over=2, under=3, push=0)
    assert rec == renewed["index"][key]["rec"]
    assert item["row"]["_peer_stamp"] == renewed["index"][key]["row"]["_peer_stamp"]
    assert {k: v for k, v in rec.items() if k not in ("history", "history_until")} == {
        k: v for k, v in before.items() if k != "history"}
    assert initial["index"][PP, wire.rid(peer)]["rec"] == baseline["index"][PP, wire.rid(peer)]["rec"]
    status, card = web.line_doc(None, "nhl", *key, initial)
    assert status == 200 and card["forecast"] is None
    assert [g["value"] for g in card["history"]["series"]] == [g[3] for g in log["games"]]
    old, new = [ge.view(r, now=clock[0]) for r in (before, rec)]
    assert new["research_only"] and not new["slip_ok"]
    for field in ("projection", "grade", "units", "side", "p_over", "p_under", "p_side", "donor_until"):
        assert old["scout"].get(field) == new["scout"].get(field)
    assert rec["history_until"] == NOW.timestamp() + wire.ANALYSIS_LIFE
    clock[0] = rec["history_until"]
    assert not web.line_doc(None, "nhl", *key, initial)[1]["history"]["series"]


@pytest.mark.parametrize("fault", [
    "null", "empty", "delayed_target", "early_witness", "late_confirmation", "other_pass", "later_pp",
    "no_witness", "source_lock", "price_changed", "bad_seal", "conflicting_player", "feed_hold", "stale",
])
def test_absent_clock_never_licenses_incomplete_or_mixed_proofs(slate, fault):
    doc, clock, market, snapshot, key = slate
    peer, log = market()
    checked = doc.pop("analysis_at")
    target, witness = doc["rows"]
    block = doc["research_prices"][PP]
    if fault == "null":
        doc["analysis_at"] = None
    if fault == "empty":
        doc["analysis_at"] = ""
    if fault == "delayed_target":
        target["quote"]["evaluated_at"] = at(1)
    if fault == "early_witness":
        witness["join"]["evaluated_at"] = at(-1)
    if fault == "late_confirmation":
        witness["join"]["forecast_confirmed_at"] = at(1)
    if fault == "other_pass":
        block["other"] = [pack(peer, at(-1), log)]
    if fault == "later_pp":
        peer["observed_at"] = block["seen"] = doc["feeds"][PP]["at"] = at(1)
        block["other"] = [pack(peer, checked, log)]
    if fault == "no_witness":
        doc["rows"].pop()
    if fault == "source_lock":
        witness["source_lock"] = at(30)
    if fault == "price_changed":
        witness["join"]["offer_revision"] = "0" * 64
    if fault == "bad_seal":
        block["other"][0][2][0] = "0" * 32
    if fault == "conflicting_player":
        log["player_id"] = "nhl:nhl:98765"
        block["other"] = [pack(peer, checked, log)]
    if fault == "feed_hold":
        doc["feeds"][UD]["state"] = "failed"
    if fault == "stale":
        clock[0] = NOW.timestamp() + wire.ANALYSIS_LIFE
    item = snapshot()["index"][key]
    assert not item["rec"]["history"]["l10"] and "_nhl_reference" not in item["row"]
