"""rf-1205 (owner 2026-12-05: "next1me is now rifler and leen is now awper"). HLTV's AWP share covers 90 days (next1me 32% /
leen 9% of kills to 2026-11-29) and Liquipedia still listed next1me 'awp' / leen 'rifle', so both sources kept the old roles.
A confirmed change in role_overrides.json is used first - on the listed team only, for 90 days from 'since'."""
import json
from datetime import date

import pytest

import role_display as rd
import roles
import server

LEO = "Leo"


def hrow(team, roles_, share, kills=1761):
    return dict(team=team, wiki="x", roles=list(roles_), igl=False, awper="awp" in roles_, team_match=True, updated="2026-12-05",
                kills=kills, awp_kills=int(share * kills), awp_share=share, end="2026-11-29")


@pytest.fixture
def state(monkeypatch):
    """roles.py's in-memory state as the live database had it on 2026-12-05 (old roles in both sources)"""
    monkeypatch.delenv("CS2_ROLE_LABELS", raising=False)
    monkeypatch.setitem(roles._HLTV, "rows", {"next1me": [hrow(LEO, ["awp"], 0.316)], "leen": [hrow(LEO, ["rifle"], 0.086, 1754)],
                                              "zywoo": [hrow("Vitality", ["awp"], 0.371, 967)]})
    monkeypatch.setitem(roles._STATE, "data", {"teams": {}, "players": {}})
    monkeypatch.setattr(roles, "refresh", lambda *a, **k: None)
    monkeypatch.setattr(roles, "refresh_hltv", lambda *a, **k: None)
    import cs2_roles
    monkeypatch.setattr(cs2_roles, "_STATE", {"art": None, "by_nick": {}, "at": 0.0, "tried": 0.0, "error": None, "loaded": True})
    monkeypatch.setattr(roles, "_FIX", {})
    return roles


def test_the_file_lists_the_owner_confirmed_swap():
    d = json.loads(roles.ROLE_FIXES.read_text(encoding="utf-8"))["players"]
    assert d["next1me"][0]["awper"] is False and d["leen"][0]["awper"] is True
    for nick, fixes in d.items():
        assert nick == roles._norm(nick)                     # keys are looked up normalized
        for f in fixes:
            assert f["teams"] and f["why"] and date.fromisoformat(f["since"]) and isinstance(f["awper"], bool)


def test_the_swap_beats_the_90_day_share_and_the_listing(state):
    awp, src = roles.awp_role("next1me", LEO)
    assert awp is False and src.startswith("Role change on Leo since 2026-11-15")
    awp, src = roles.awp_role("leen", "Leo Team")
    assert awp is True and "took over the AWP" in src
    assert roles.awp_role("ZywOo", "Vitality")[0] is True     # everyone else: unchanged (HLTV share)


def test_only_on_the_listed_team_and_never_teamless(state, monkeypatch):
    monkeypatch.setitem(roles._HLTV, "rows", {"next1me": [hrow("Other Org", ["awp"], 0.316)]})
    assert roles.role_fix("next1me", "Other Org") is None
    assert roles.awp_role("next1me", "Other Org")[0] is True   # a namesake / a later team: the sources decide
    assert roles.role_fix("next1me", "") is None and roles.role_fix("next1me", None) is None
    assert roles.role_fix("next1me", "ex-Leo") is None


def test_it_retires_after_90_days(state):
    assert roles.role_fix("leen", LEO, today=date(2026, 11, 14)) is None          # before the change
    assert roles.role_fix("leen", LEO, today=date(2026, 11, 15))[0] is True
    assert roles.role_fix("leen", LEO, today=date(2027, 2, 12))[0] is True
    assert roles.role_fix("leen", LEO, today=date(2027, 2, 13)) is None           # the 90-day window holds the new role only


def test_a_broken_file_changes_nothing(state, monkeypatch, tmp_path):
    bad = tmp_path / "role_overrides.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(roles, "ROLE_FIXES", bad)
    assert roles.role_fix("next1me", LEO) is None
    assert roles.awp_role("next1me", LEO)[0] is True


def test_role_tag_board_chip_and_card_note_agree(state):
    assert rd.cs2_label("next1me", LEO) == "Rifler"
    assert rd.cs2_label("leen", LEO) == "AWPer"
    assert rd.cs2_label("leen", "Leo Team") == "AWPer"
    awp, src = server.awp_role("leen", {}, 55.0, LEO)                              # the board chip / Auto-build role
    assert awp is True and src.startswith("Role change")
    awp, src = server.awp_role("next1me", {}, 30.0, LEO)
    assert awp is False


def test_igl_word_is_kept(state, monkeypatch):
    r = hrow(LEO, ["igl", "rifle"], 0.05)
    r["igl"] = True
    monkeypatch.setitem(roles._HLTV, "rows", {"leen": [r]})
    assert rd.cs2_label("leen", LEO) == "IGL · AWPer"


def test_with_awp_hs_1_live_the_role_moves_no_grade_or_stake(monkeypatch):
    """The role reaches grading only through Gate A (grader.py, d["sniping"]). With awp-hs-1 live (CS2_AWP_HS_LIFT default
    on) an AWPer and a rifler on the same headshot line get the same side, chance, letter, projection and units; only the
    hidden Gate A note differs."""
    import grader
    from tests.test_awp_hs_lift import _leg
    monkeypatch.delenv("CS2_AWP_HS_LIFT", raising=False)
    awper, rifler = grader.grade_leg(_leg(sniping=100)), grader.grade_leg(_leg(sniping=0))
    assert {k: v for k, v in awper.items() if k != "flags"} == {k: v for k, v in rifler.items() if k != "flags"}
    assert [f for f in awper["flags"] if f != grader.AWP_HS_1_NOTE] == rifler["flags"]
