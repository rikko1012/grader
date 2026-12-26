"""An independent grade from a held projection has no native allocation."""
from copy import deepcopy
import json

import pytest

import grade_every as g
import member_coverage as watch
from tests.test_display_stake_history_1226 import EMPTY, on, shown  # noqa: F401
from tests.test_grade_every_1223 import body, read, row


def source(history=None, **extra):
    return row(sport="nfl", app="underdog", stat="rush_att", line=4.5, over=1.06, under=.9,
               history=deepcopy(EMPTY if history is None else history),
               scout=dict(hold=None, units=0., projection=3.914, model_version="sm-1",
                          forecast_at="2026-12-26T09:20:13Z", chance_withheld=True), **extra)


def matched_gate(r, monkeypatch):
    """The private closed-letter decision must match this exact offer and reading."""
    import workspace_sports
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    r["scout"]["read_rev"] = "reading"
    r["offer"]["revision"] = "offer"
    x = dict(gen_hold="gate", gen_wh="cw-1204b", read_rev="reading", rev="offer")
    monkeypatch.setitem(workspace_sports._SNAP, "nfl", {"index": {("underdog", "o1"): x}})
    return x


def findings(r):
    sig = watch._signature(r)
    return set(watch._findings(r["sport"], r, watch._key(r), sig, watch._ts(sig[5])))


def test_first_copy_and_card_agree_on_zero_even_with_a_dated_held_projection():
    raw = source()
    before = deepcopy(raw)
    first = shown(raw)
    tab = read(g.board_body("nfl", body(raw), book="underdog"))["o1"]
    card = json.loads(g.card_body("nfl", "underdog", "o1", json.dumps({"record":raw}).encode()))
    for r in (first, tab, card["record"], g.view(raw), g.member_row("nfl", raw), g.view(first),
              g.member_rows("nfl", [raw])[0], g.for_slips("nfl", [first])[0]):
        s = r["scout"]
        assert s["source_hold"] == "chance_withheld" and s["ga"] == "ga-1" and s["ap"] == "form"
        assert s["projection"] == 3.66 and s["side"] == "under" and s["grade"] == "Lean"
        assert s["p_side"] == first["scout"]["p_side"]
        assert s["units"] == s["units_model"] == 0 and s["no_stake"] == "missing_history"
        assert "0U" in s["stake_reason"] and not s.get("featured")
        assert r["research_only"] is True and r["slip_ok"] is False
        assert "units_without_evidence" not in findings(r)
    assert raw == before


def test_an_existing_bad_publication_reaches_the_owner_check_without_regrading():
    # Reproduce the first publication from before the fix independently of the flag.
    out = g._view(source())
    assert out["scout"]["units"] == .5 and out["scout"]["units_model"] == 0
    assert {"history_absent", "eligible_projected", "units_without_evidence",
            "unsupported_stakes"} <= findings(out)
    fixed = g.view(out)
    assert fixed["scout"]["units"] == 0 and "unsupported_stakes" not in findings(fixed)
    assert out["scout"]["units"] == .5


@pytest.mark.parametrize("history", [
    {}, {"l10":None}, dict(EMPTY, l20={"n":1,"over":1,"under":0}),
    dict(EMPTY, l5={"n":1,"over":0,"under":1}), dict(EMPTY, avg=0.),
    dict(EMPTY, recent=[0]), dict(EMPTY, l10={"n":10,"over":4,"under":6,"push":0}),
])
def test_omitted_windows_and_real_full_game_evidence_preserve_existing_policy(history, monkeypatch):
    r = source(history)
    # History by itself cannot turn an unverified source hold into a pick.
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    assert g.view(r)["scout"]["units"] == 0
    proof = matched_gate(r, monkeypatch)
    baseline = g.view(r)
    assert baseline["scout"]["units"] > 0
    assert "unsupported_stakes" not in findings(baseline)
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")
    assert g.view(r) == baseline
    proof["read_rev"] = "changed"
    assert g.view(r)["scout"]["units"] == 0
    proof.update(read_rev="reading", rev="changed")
    assert g.view(r)["scout"]["units"] == 0


def test_original_allocations_and_unheld_dated_form_do_not_change(monkeypatch):
    own = source()
    own["scout"].update(units=.5, units_model=.5)
    monkeypatch.setenv("SCOUT_GEN_SOURCE_HOLDS", "1")
    assert g.view(own)["scout"]["units"] == 0
    matched_gate(own, monkeypatch)
    independent = source()
    independent["scout"].pop("chance_withheld")
    for row_ in (own, independent):
        with monkeypatch.context() as m:
            m.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "0")
            before = g.view(row_)
        assert g.view(row_) == before
        assert before["scout"]["units"] > 0
    explicit = dict(g.view(own))
    explicit["scout"] = dict(explicit["scout"], units_model=.5)
    assert "unsupported_stakes" not in findings(explicit)
    assert "unsupported_stakes" not in findings(g.view(independent))


@pytest.mark.parametrize("method,letter", [("form", "B"), ("model", "A"), ("model", "Lean")])
def test_independently_supported_letters_and_other_model_readings_are_untouched(method, letter):
    raw = source()
    out = g._view(raw)
    out["scout"].update(ap=method, grade=letter)
    assert g._supported_stake(out, raw) is out
    assert "unsupported_stakes" not in findings(out)


def test_explicit_personal_opt_in_and_frozen_receipts_survive():
    raw = source(manual_track=True)
    out = shown(raw)
    assert out["manual_track"] is True and out["scout"]["units"] == 0
    assert "manual_track" not in g.view(source())
    zero = dict(on_side=True, scout_side="under", units=0., units_model=0., grade="Lean")
    positive = dict(zero, units=.5, stake_reason="Previously recorded")
    old = deepcopy(positive)
    assert g.receipt("nfl", zero, raw)["units"] == 0
    # receipt() prepares a new capture at track time. The old value passed to
    # it is untouched, but the new capture must reflect today's binding hold.
    current = g.receipt("nfl", positive, out)
    assert current["units"] == current["units_model"] == 0 and positive == old
    assert g.receipt("nfl", positive, None) is positive and positive == old
    assert g.receipt("nfl", dict(zero, on_side=False), out)["units"] == 0
