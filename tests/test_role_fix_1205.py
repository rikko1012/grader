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
    assert (awp, src) == (False, "Role change on Leo: Rifler since 2026-11-15")
    awp, src = roles.awp_role("leen", "Leo Team")
    assert (awp, src) == (True, "Role change on Leo: AWPer since 2026-11-15")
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
    monkeypatch.setattr(roles, "ROLE_FIXES", tmp_path / "gone.json")
    assert roles.role_fix("leen", LEO) is None                  # read once: the failed read is kept, not retried per row
    assert roles._FIX == {"players": {}}


def test_switch_off_restores_the_sources(state, monkeypatch):
    monkeypatch.setenv("SCOUT_ROLE_FIX", "0")
    assert roles.awp_role("next1me", LEO)[0] is True and roles.awp_role("leen", LEO)[0] is False
    assert rd.cs2_label("next1me", LEO) == "AWPer"
    monkeypatch.setenv("SCOUT_ROLE_FIX", "1")
    assert roles.awp_role("next1me", LEO)[0] is False


def test_card_awp_line_prints_no_maintenance_text():
    """the card's "AWP use" row (web/index.html + web/upgrade-cards.js awpReading) prints the bracket text only when it
    names no role word - the role change source does, so the row stays empty and only the role tag shows"""
    import re
    note = "Rifler (" + "Role change on Leo: Rifler since 2026-11-15" + ")"
    inner = re.match(r"^(?:AWPer|Rifler)\s*\((.+)\)\s*$", note, re.I).group(1)
    assert re.search(r"\b(AWPer|Rifler)\b", inner, re.I)


def test_autobuild_leaves_out_his_headshot_lines_only():
    """his headshot projection still rests on games in his old role (next1me: Under 13.5 at 11.5 on 2026-12-05 while he went
    over 13.5 headshots in 6 of his last 7 Maps 1-2): never an Auto-build leg; his kills lines and everyone else unchanged"""
    import slip_quality as sq
    import workspace_api
    from tests.test_slip_quality import NOW, rec
    hs, kills = rec("next1me", "e1", 0.69, side="under", stat="hs", line=13.5), rec("next1me", "e1", 0.6, stat="kills", line=27.5)
    other = rec("ZywOo", "e2", 0.62, side="under", stat="hs", line=14.5)
    for r in (hs, kills):
        r["player"]["role_change"] = True
    assert sq.exclusion(hs, NOW) == "role_change"
    assert sq.exclusion(kills, NOW) is None and sq.exclusion(other, NOW) is None
    legs, why = sq.pool([hs, kills, other], now=NOW)
    assert why.get("role_change") == 1 and {l["player"] for l in legs} == {"next1me", "ZywOo"}
    x = dict(nick="next1me", prop="hs", scope="12", line=13.5, awp_src="Role change on Leo: Rifler since 2026-11-15")
    assert workspace_api.record_of(x)["player"].get("role_change") is True
    x.update(nick="ZywOo", awp_src="HLTV weapon stats: 37% of 967 kills with the AWP (90 days to 2026-11-29)")
    assert "role_change" not in workspace_api.record_of(x)["player"]
    hub = (workspace_api.Path(workspace_api.__file__).parent / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    assert "role_change:'headshot lines of a player who just changed role'" in hub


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


def test_older_slip_builders_leave_out_his_headshot_lines_too():
    import inspect
    import slip_batches
    import slip_builder
    import slips
    for mod in (slips, slip_builder, slip_batches):
        assert 'str(r.get("awp_src") or "").startswith("Role change")' in inspect.getsource(mod), mod.__name__
    row = dict(side="Less", p=0.69, grade="A-", units=0.5, units_model=0.5, prop="hs", awp=False, igl=False, start="2099-01-01T00:00:00Z",
               matchup="Leo|Drama", nick="next1me")
    keep = slips._legs([dict(row, awp_src="HLTV weapon stats: 5% of 900 kills with the AWP (90 days to 2026-11-29)")], "2026-12-05T00:00:00Z")
    gone = slips._legs([dict(row, awp_src="Role change on Leo: Rifler since 2026-11-15")], "2026-12-05T00:00:00Z")
    assert sum(len(g) for g in keep) == 1 and gone == []


def test_board_shows_no_grade_on_his_headshot_lines():
    """owner 2026-12-05: "so people don't misconstrue this 13.5 hs under line as a lock" - the record keeps no side, chance,
    letter, stake or projection; a 'Role change' hold chip says why. His kills lines and other players keep everything."""
    import slip_quality as sq
    import workspace_api
    from tests.test_slip_quality import NOW
    src = "Role change on Leo: Rifler since 2026-11-15"
    x = dict(nick="next1me", prop="hs", scope="12", line=13.5, side="Less", p=0.692, proj=11.52, grade="A-", units=0.5,
             units_model=0.5, stake_reason="recent record disagrees", awp_src=src, team_name="Leo", opp_name="Johnny Speeds")
    sc = workspace_api.record_of(x)["scout"]
    assert sc["side"] is None and sc["p_side"] is sc["p_over"] is sc["p_under"] is None
    assert sc["grade"] is None and sc["units"] == 0.0 and sc["projection"] is None and sc["chance_withheld"] is True
    assert sc["hold"]["short"] == "Role change" and sc["hold"]["reason"].startswith(src + ". His headshot history")
    import re
    assert not re.search(r"\b(questionable|doubtful|probable|unconfirmed|uncertain|may|likely|pending|unknown|yet)\b", sc["hold"]["reason"], re.I)
    rec = workspace_api.record_of(x)
    rec["event"]["start_utc"] = rec["event"]["lock_utc"] = "2026-11-04T15:00:00+00:00"
    assert sq.exclusion(rec, NOW) == "held"
    kills = workspace_api.record_of(dict(x, prop="kills", line=27.5))["scout"]
    assert kills["grade"] == "A-" and kills["p_side"] == 0.692 and kills["hold"] is None
    other = workspace_api.record_of(dict(x, nick="ZywOo", awp_src="HLTV weapon stats: 37% of 967 kills with the AWP"))["scout"]
    assert other["grade"] == "A-" and other["projection"] == 11.52 and other["hold"] is None
