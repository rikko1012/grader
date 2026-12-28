"""Check NFL line-read cards without mistaking a sibling's ladder for this offer."""
import copy
import json

import pytest

import self_audit as sa
from tests.test_self_audit_1221 import ISO, NOW, RATIO_UNDER, board, rec


def setup_pair():
    hot = rec("hot", sport="nfl", book="polymarket", stat="rec", **RATIO_UNDER)
    hot["scout"].update(units=0, read_rev="read", forecast_at=ISO, model_version="sm-1", p_push=0.)
    hot["offer"].update(revision="offer", revision_kind="exact")
    other = copy.deepcopy(hot)
    other["offer"].update(platform="underdog", offer_id="source", line=7.5)
    other["scout"].update(p_over=.4, p_under=.6, p_side=.6)
    snap = board(hot, other)
    keys = [sa.rkey(r) for r in (hot, other)]
    for r, key in zip([hot, other], keys):
        x = snap["index"][key]
        x.update(rid=key[1], p=key[0], rev="offer", read_rev="read", model="sm-1", at=ISO,
                 pid="p", e="e1", st="rec", scope="full_game", l=r["offer"]["line"],
                 po=r["scout"]["p_over"], pu=r["scout"]["p_under"], pp=0., fid=None)
    snap["index"][keys[0]]["lf"] = "fc-1"
    snap["index"][keys[1]]["fid"] = "fc-1"
    docs = {keys[0]: {"record": hot, "forecast": None, "sports_card": {"detail": None, "forecast": None}},
            keys[1]: {"record": other, "forecast": {"id": "fc-1", "model_version": "sm-1", "logged_at": ISO},
                      "sports_card": {"forecast": {"at": ISO, "model": "sm-1", "line": 7.5, "reasons": ["normal"]},
                                      "detail": {"ladder": [{"line": 7.5, "p_under": .6}]}}}}
    return snap, docs, keys


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setattr(sa, "PAUSE_S", 0)
    monkeypatch.setenv("SCOUT_SELF_AUDIT", "1")


def check(snap, docs, calls=None, **kw):
    expected = snap
    before = copy.deepcopy((snap, docs))
    def reader(book, rid, *, snap):
        assert snap is expected
        if calls is not None:
            calls.append(rid)
        return 200, docs[book, rid]
    inputs = [json.loads(x["rec"]) for x in snap["index"].values()]
    out = sa.card_checks("nfl", snap, inputs, reader, **kw)
    assert (snap, docs) == before
    return out


def test_verified_card_has_no_ladder_and_uses_only_its_exact_source_reasons():
    snap, docs, keys = setup_pair()
    calls = []
    out = check(snap, docs, calls)
    assert out["targets"] == out["read"] == out["line_read_checked"] == 1
    assert not out["misses"] and out["failed"] == out["unread"] == out["no_ladder"] == 0
    assert calls == ["hot", "source"] and out["attempts"] == 2
    assert out["ladder_leak"] == out["outside_validated_population"] == 0


@pytest.mark.parametrize("change", [
    "anchor", "revision", "line", "person", "event", "period", "model", "clock", "read_rev", "probability",
    "missing_reasons", "bad_reasons", "source_forecast", "source_revision", "target_forecast", "missing_ladder",
    "card_exception", "held", "expired", "missing_price_time", "quote_stale", "bad_card", "missing_line", "oversized",
])
def test_broken_link_or_failed_evidence_is_not_a_verified_card(change):
    snap, docs, (t, f) = setup_pair()
    x = snap["index"][f]
    sc = docs[f]["sports_card"]
    if change == "anchor": x["fid"] = "fc-other"
    if change == "revision": docs[t]["record"]["offer"]["revision"] = "newer"
    if change == "line": docs[t]["record"]["offer"]["line"] = 12.
    if change == "person": x["pid"] = "someone"
    if change == "event": x["e"] = "different"
    if change == "period": x["scope"] = "first_half"
    if change == "model": x["model"] = "sm-2"
    if change == "clock": x["at"] = "2026-12-21T17:59:59Z"
    if change == "read_rev": snap["index"][t]["read_rev"] = "changed"
    if change == "probability": snap["index"][t]["pu"] = .55
    if change == "missing_reasons": del sc["forecast"]["reasons"]
    if change == "bad_reasons": sc["forecast"]["reasons"] = [None]
    if change == "source_forecast": docs[f]["forecast"]["id"] = "wrong"
    if change == "source_revision": docs[f]["record"]["offer"]["revision"] = "newer"
    if change == "target_forecast": docs[t]["forecast"] = docs[f]["forecast"]
    if change == "missing_ladder": del sc["detail"]
    if change == "card_exception": del docs[f]
    if change == "held": snap["index"][t]["wh"] = 1
    if change == "expired": docs[t]["record"]["offer"]["expires_at"] = ISO
    if change == "missing_price_time": del docs[t]["record"]["offer"]["seen_at"]
    if change == "quote_stale": docs[t]["record"]["offer"]["seen_at"] = "2026-12-21T17:55:00Z"
    if change == "bad_card": docs[t]["sports_card"] = []
    if change == "missing_line": del sc["forecast"]["line"]
    if change == "oversized": sc["forecast"]["reasons"] = ["trimmed"] * 12
    out = check(snap, docs)
    assert out["failed"] == out["unread"] == 1 and out["read"] == 0
    assert len(out["misses"]) == 1 and next(iter(out["misses"])).startswith("line_read_")
    assert out["line_read_checked"] == 0


def test_source_population_flag_still_fires_on_the_correct_member_offer():
    snap, docs, (t, f) = setup_pair()
    docs[f]["sports_card"]["forecast"]["reasons"] = ["outside_validated_population"]
    out = check(snap, docs)
    assert out["outside_validated_population"] == out["read"] == 1
    assert out["examples"] == [{"key": list(t), "reason": "outside_validated_population"}]


def test_borrowed_card_unexpected_ladder_is_an_alarm_even_when_sibling_looks_clean():
    snap, docs, (t, f) = setup_pair()
    docs[t]["sports_card"]["detail"] = docs[f]["sports_card"]["detail"]
    out = check(snap, docs)
    assert out["ladder_leak"] == out["unread"] == 1 and not out["read"]


@pytest.mark.parametrize("limits", [{"limit": 1}, {"budget": 0}])
def test_never_spend_a_native_card_slot_or_claim_a_partial_check(limits):
    snap, docs, _ = setup_pair()
    calls = []
    out = check(snap, docs, calls, **limits)
    assert out["read"] == out["attempts"] == 0 and not calls
    assert out["unread"] == out["skipped"] == 1


def test_no_fid_and_no_line_read_is_still_a_failure():
    snap, docs, (t, _) = setup_pair()
    del snap["index"][t]["lf"]
    out = check(snap, docs)
    assert out["misses"] == {"hot_no_forecast": 1} and out["attempts"] == 0


def test_hot_native_forecast_still_has_priority():
    snap, docs, (_, f) = setup_pair()
    native = docs[f]["record"]
    native["scout"].update(p_over=.09, p_under=.91, p_side=.91)
    snap["index"][f]["rec"] = json.dumps(native).encode()
    calls = []
    out = check(snap, docs, calls)
    assert calls == ["source"] and out["read"] == 1
    assert not out["misses"]


@pytest.mark.parametrize("state", ["second_quote", "mixed_source", "lost_line"])
def test_multiple_hot_quotes_require_proof_for_both(state):
    snap, docs, (t, f) = setup_pair()
    k = t[0], "second"
    docs[k] = copy.deepcopy(docs[t])
    r = docs[k]["record"]
    r["offer"].update(offer_id=k[1], line=13.5)
    snap["index"][k] = dict(snap["index"][t], rid=k[1], l=13.5, rec=json.dumps(r).encode())
    if state == "mixed_source": snap["index"][k]["lf"] = "fc-other"
    if state == "lost_line": r["offer"]["line"] = 14.
    calls = []
    out = check(snap, docs, calls)
    assert out["targets"] == 1 and out["read"] == int(state == "second_quote")
    if state == "second_quote":
        assert calls == ["hot", "second", "source"] and out["attempts"] == 3
    else:
        assert out["unread"] == 1 and out["misses"]


def test_a_source_timeout_is_a_read_failure_not_quota():
    snap, docs, keys = setup_pair()
    def reader(book, rid, *, snap):
        if rid == "source": raise TimeoutError
        return 200, docs[book, rid]
    out = sa.card_checks("nfl", snap, [doc["record"] for doc in docs.values()], reader)
    assert out["misses"] == {"line_read_error": 1}
    assert out["failed"] == out["unread"] == 1 and out["skipped"] == 0
