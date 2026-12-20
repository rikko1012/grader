"""pm-1: each board line's payout modifier and each side's own break-even (display only, flag SCOUT_PAYOUT_MODIFIERS)."""
import payout_modifiers as pm
from gradecore import payouts


def rec(platform, line_type="standard", over=None, under=None, side="over", p=0.6):
    return {"offer": {"platform": platform, "over": over or {"offered": True}, "under": under or {"offered": True}},
            "market": {"line_type": line_type}, "scout": {"side": side, "p_side": p}}


def test_prizepicks_standard_uses_the_published_power_table():
    b = pm.classify(rec("prizepicks"))
    assert b["modifier"] == "standard" and abs(b["break_even"]["over"] - 3 ** -0.5) < 1e-4
    assert b["break_even"]["under"] == b["break_even"]["over"] and not b["assumed"]


def test_goblin_and_demon_have_no_invented_break_even():
    for lt in ("goblin", "demon"):
        b = pm.classify(rec("prizepicks", lt))
        assert b["modifier"] == lt and b["label"] == lt.title()
        assert b["break_even"] == {"over": None, "under": None} and "does not publish" in b["reason"]
        assert pm.side_edge(rec("prizepicks", lt), b) is None


def test_underdog_multiplier_break_even_is_labelled_assumed():
    r = rec("underdog", over={"offered": True, "payout": 0.86}, under={"offered": True, "payout": 1.06})
    b = pm.classify(r)
    assert b["modifier"] == "multiplier" and b["assumed"] is True and "0.86x" in b["label"]
    assert abs(b["break_even"]["over"] - payouts.modifier_break_even(2, 0.86)) < 1e-4
    assert b["break_even"]["over"] > 3.5 ** -0.5 > b["break_even"]["under"]
    std = pm.classify(rec("underdog", over={"offered": True, "payout": 1.0}, under={"offered": True, "payout": 1.0}))
    assert std["modifier"] == "standard" and abs(std["break_even"]["over"] - 3.5 ** -0.5) < 1e-4 and not std["assumed"]


def test_a_side_not_offered_gets_no_break_even():
    b = pm.classify(rec("underdog", over={"offered": True, "payout": 1.0}, under={"offered": False}))
    assert b["break_even"]["under"] is None and b["break_even"]["over"] is not None


def test_fixed_payout_apps_and_books():
    s = pm.classify(rec("sleeper", over={"offered": True, "payout": 1.8}, under={"offered": True, "payout": 1.9}))
    assert s["modifier"] == "fixed" and abs(s["break_even"]["over"] - 1 / 1.8) < 1e-4
    d = pm.classify(rec("dabble", over={"offered": True, "price": 1.85}, under={"offered": True, "price": 1.95}))
    assert abs(d["break_even"]["under"] - 1 / 1.95) < 1e-4
    t = pm.classify(rec("thunderpick", over={"offered": True, "price": 1.85}, under={"offered": True, "price": 1.95}))
    assert t["modifier"] == "price" and abs(t["break_even"]["over"] - 1 / 1.85) < 1e-4


def test_attach_adds_edge_vs_own_break_even_and_flag_zero_removes_it(monkeypatch):
    r = pm.attach(rec("prizepicks", p=0.62))
    assert abs(r["payout"]["edge_vs_own_break_even"] - (0.62 - 3 ** -0.5)) < 1e-3
    monkeypatch.setenv("SCOUT_PAYOUT_MODIFIERS", "0")
    assert "payout" not in pm.attach(rec("prizepicks"))


def test_attach_never_changes_the_grade():
    r = rec("underdog", over={"offered": True, "payout": 0.8}, under={"offered": True, "payout": 1.1}, p=0.58)
    r["scout"].update(grade="B", units=1.0)
    before = dict(r["scout"])
    pm.attach(r)
    assert r["scout"] == before


def test_attached_block_is_compact():
    g = pm.attach(rec("prizepicks", "goblin"))["payout"]
    assert "break_even" not in g and "platform" not in g and g["reason"] and g["modifier"] == "goblin"
    s = pm.attach(rec("prizepicks"))["payout"]
    assert "multiplier" not in s and "assumed" not in s and set(s["break_even"]) == {"over", "under"}


def test_pp_unknown_line_type_gets_no_standard_break_even():
    b = pm.classify(rec("prizepicks", "unknown"))
    assert b["break_even"] == {"over": None, "under": None} and b["reason"]


def test_basis_is_a_legend_code_and_block_is_small():
    import json
    s = pm.attach(rec("prizepicks"))["payout"]
    assert s["basis"] in pm.LEGEND and len(json.dumps(s, separators=(",", ":"))) < 125
