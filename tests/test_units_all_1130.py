"""ua-1 (owner 2026-11-30: "Just add units to all props" - "Every prop, Leans 0.5U"): every prop with a Grader side shows a stake.

  - flag on (legacy): a Lean shows 0.5U; a letter the model holds at 0 shows its letter's stake within the grade's own caps,
    never under 0.5U; rows with no Grader side (not offered, one-sided, extra book, research only) show none.
  - SCOUT_UNITS_ALL=0: exactly the base commit's output (tests/fixtures/units_all_1130_flagoff.json was written on origin/main
    0ea6178a from the same fixtures, and is identical on c66ad86d; regenerate it only for a deliberate change to these surfaces;
    the model tag is stored as "MODEL", since the tag depends on the checkout's line endings).
  - selection never moves: Auto-build, Studio, batches, recommended slips, posts, exposure, parity and My Picks checks read the
    model's stake (units_model).
Every player, team, line and number below is a LABELLED TEST FIXTURE."""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

import letter_containment
import picklog
import server
import slip_builder
import slip_quality
import slips
import units_all
import workspace_api
import workspace_expansion as wx
from gradecore import parity
from tests import units_all_fixture as F
from tests.test_audit13_site import _grade_stub, card, get as hget, site  # noqa: F401  (fixtures)
from tests.test_workspace_all_sports import env, get, lol_legs, mine, recs, track  # noqa: F401  (fixtures)
from tests.workspace_other_fixture import leg

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "units_all_1130_flagoff.json"
NODE = shutil.which("node")


@pytest.fixture
def ua_on(monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")      # explicit legacy comparison
    return monkeypatch


def _norm(obj):
    s = json.dumps(obj, sort_keys=True, default=str).replace(picklog.MODEL_VERSION, "MODEL")
    s = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?", "T", s)
    return json.loads(re.sub(r'"(d|r)-[0-9a-f]{16}"', '"REV"', s))


# ------------------------------------------------------------------------------------------------------------- the core
def test_default_binding_and_the_legacy_switch(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)
    assert not units_all.enabled() and units_all.key()==("ua", False)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "invalid")
    assert not units_all.enabled()
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    assert units_all.enabled() and units_all.key() == ("ua", True)
    for off in ("0", "false", "off", "no"):
        monkeypatch.setenv("SCOUT_UNITS_ALL", off)
        assert not units_all.enabled() and units_all.key() == ("ua", False)


def test_the_table_the_caps_and_the_floor():
    s = units_all.shown
    assert [s(0, g) for g in ("A+", "A", "A-", "B+", "B", "B-", "LEAN", "Lean", None)] == [3, 2, 1.5, 1, .5, .5, .5, .5, .5]
    assert [s(0, g, units_all.SPORTS) for g in ("A", "B", "C", "Lean")] == [1, .5, .5, .5]
    assert s(0, "A", cap=1.5) == 1.5 and s(0, "A+", cap=0.5) == 0.5 and s(0, "B", cap=0.25) == 0.5      # caps, never under 0.5U
    assert s(0, "A+", floor_only=True) == 0.5                       # a same-match drop: the floor only
    assert s(0.75, "A+") == 0.75 and s(2.0, "LEAN") == 2.0          # the model's own stake is never changed
    assert units_all.model_units({"units": 0.5, "units_model": 0.0}) == 0.0 and units_all.model_units({"units": 1.0}) == 1.0
    assert not units_all.staked({"units": 0.5, "units_model": 0}) and units_all.staked({"units": 0.5})


def test_flag_cap_reads_the_grades_own_caps():
    g = {"flags": ["Gate D: only 8 Maps 1-2 - variance flag, capped 1.5U", "STAND-IN for X: different team and role than his usual - max 1U",
                   "TAPE FIGHT: model More 60% but last 10 went over 2/10 - max 0.5U", "0 units: only 3 recent Maps 1-2",
                   "Kills chances are capped at 78%"], "tape_fight": "More"}
    assert units_all.flag_cap(g, "More") == 0.5                     # TAPE FIGHT on its own side
    assert units_all.flag_cap(g, "Less") == 1.0                     # not on the other side
    assert units_all.flag_cap(g, "More", line_level=False) == 1.0   # another line's chip: player-level caps only
    assert units_all.flag_cap({"flags": ["FORM FIGHT: ... - 0 units"]}, "More") is None


def test_form_fight_card_note_drops_no_units_when_the_pick_is_staked(monkeypatch):
    """Fixer (review 2026-11-30): the card's Notes text for a FORM FIGHT flag said '- no units' beside the staked verdict."""
    f = "FORM FIGHT: model says Over but the last 10 matches went over 3/10"
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    t = server._public_flag(f)
    assert t == "FORM FIGHT - the player's recent record at this line disagrees" and "units" not in t
    assert t.startswith(server._WARN_START)                       # still a member warning (has_warning / flagged)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0"); monkeypatch.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    assert server._public_flag(f) == "FORM FIGHT - the player's recent record at this line disagrees - no units"


def test_reasons_keep_the_fact_without_the_0_units_words():
    r = units_all.reason_text
    assert r("Projection 20.1 vs line 20.5 (-0.4 kills) is small next to how much his totals swing - leans Under 53.1%, 0 units") == \
        "Projection 20.1 vs line 20.5 (-0.4 kills) is small next to how much his totals swing - leans Under 53.1%"
    assert r("Leans Over 75.0% (projection 21.0 vs line 18.5) - 0 units: only 3 recent Maps 1-2") == \
        "Leans Over 75.0% (projection 21.0 vs line 18.5) - only 3 recent Maps 1-2"
    assert r("FORM FIGHT - his last 10 matches at this line disagree with the projection - 0 units") == \
        "FORM FIGHT - his last 10 matches at this line disagree with the projection"
    assert r("0 units: same-match cap (8 bets on this team) - Projection 22 vs line 20.5") == "same-match cap (8 bets on this team) - Projection 22 vs line 20.5"
    assert r("TAPE FIGHT - model Over 60.0%, but his recent record at this line disagrees - max 0.5U") == \
        "TAPE FIGHT - model Over 60.0%, but his recent record at this line disagrees - max 0.5U"


# ------------------------------------------------------------------------------------------------------------- CS2 board
def _board(site, on):
    if on:
        site.setenv("SCOUT_UNITS_ALL", "1")
    else:
        site.setenv("SCOUT_UNITS_ALL", "0"); site.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    F.board_case(site.setattr)
    return {r["id"]: r for r in server.board_payload("underdog")["rows"]}


def test_cs2_board_flag_on_every_sided_row_has_a_stake(site):
    on = _board(site, True)
    assert (on["ud:staked"]["units"], on["ud:staked"]["units_model"]) == (1.0, 1.0)              # the model's stake, unchanged
    assert (on["ud:lean"]["units"], on["ud:lean"]["units_model"], on["ud:lean"]["grade"]) == (0.5, 0.0, "LEAN")   # Lean 0.5U
    assert on["ud:lean"]["model_grade"] == "LEAN" and "0 units" not in on["ud:lean"]["reason"]
    # a letter the model holds at 0: its letter's stake within its own caps, the reason stays as a plain fact
    assert (on["ud:gatecap"]["units"], on["ud:gatecap"]["units_model"]) == (1.5, 0.0)            # A (2U) capped 1.5U (thin)
    assert on["ud:gatecap"]["stake_reason"] == "only 3 recent Maps 1-2" and on["ud:gatecap"]["reason"].endswith("- only 3 recent Maps 1-2")
    assert (on["ud:gate"]["units"], on["ud:gate"]["units_model"]) == (1.0, 0.0)                  # B+ = 1U
    assert on["ud:scout"]["units"] == 0.5 and on["ud:scout"]["units_model"] == 0.0               # SCOUT with a side: Lean stake
    # a side the platform does not offer: no pick to stake - exactly as before
    assert on["ud:notoffered"]["units"] == 0.0 and "units_model" not in on["ud:notoffered"] and on["ud:notoffered"]["unavailable"]
    # the same-match cap: 6 keep the scaled model stake, the 2 it pushed out show 0.5U; its words are unchanged
    team = [on[f"ud:t{i}"] for i in range(8)]
    kept, dropped = team[:6], team[6:]
    assert all(r["units"] == r["units_model"] == 0.5 and r["cap_n"] == 8 for r in kept)
    assert all((r["units"], r["units_model"], r["grade"]) == (0.5, 0.0, "LEAN") for r in dropped)
    assert all(r["stake_reason"] == "same-match exposure cap (8 bets on this team)" for r in dropped)
    assert all(r["cap_reason"] == "same-match cap (8 bets on this team)" for r in team)
    assert sum(units_all.model_units(r) for r in team) == server.SAME_RESULT_CAP                  # the cap holds on model stakes
    assert sum(r["units"] for r in team) == 4.0                    # shown total over 3U: the floor sits outside the pool (reported)
    assert not any("_ua_cap" in r or "ua_cap" in r for r in on.values())
    # every row with a Grader side that members can take shows a stake above 0
    assert all(r["units"] > 0 for r in on.values() if r.get("side") and not r.get("unavailable"))


def test_cs2_flag_off_is_the_base_commits_output(site):
    site.setenv("SCOUT_UNITS_ALL", "0"); site.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    F.board_case(site.setattr)
    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))
    # Unavailable stakes are absent. The per-offer veto survives rollback of
    # the presentation switches, even for the two explicit exposure cuts.
    old = gold["cs2_board"]
    old_row = next(x for x in old["rows"] if x["id"] == "ud:notoffered")
    old_rec = next(x for x in old["records"] if x["offer"]["offer_id"] == "ud:notoffered")["scout"]
    assert old_row["units"] == old_rec["units"] == 0
    old_row["units"] = old_rec["units"] = None
    for key in ("ud:notoffered", "ud:t6", "ud:t7"):
        raw = next(x for x in old["rows"] if x["id"] == key)
        saved = next(x for x in old["records"] if x["offer"]["offer_id"] == key)["scout"]
        assert saved["units"] == raw["units"] and not saved["units"] and "no_stake" not in saved
        if key != "ud:notoffered":
            assert raw["cap_n"] == 8 and raw["units_full"] > 0
        saved["no_stake"] = "model_zero"
    assert _norm(F.board_doc()) == _norm(old)


def test_golden_holds_no_checkout_model_tag():
    """CI 2026-11-30 (ubuntu): picklog.MODEL_VERSION hashes the grade files' bytes as checked out, so a Windows checkout (CRLF,
    98d84d39c4) and a Linux one (LF, 042a5339de - the tag Render logs) differ. The golden keeps the "MODEL" placeholder _norm
    writes for the running tag, never one machine's tag; anything else in it is compared byte for byte."""
    text = GOLDEN.read_text(encoding="utf-8")
    assert not re.findall(r'"(?:model_version|graded_model)": "[0-9a-f]{10}"', text)
    assert text.count('"model_version": "MODEL"') == 14 and text.count('"graded_model": "MODEL"') == 14


def test_cs2_selection_never_moves(site):
    off = _board(site, False)
    on = _board(site, True)
    now = "2000-01-01T00:00:00Z"
    roff, ron = list(off.values()), list(on.values())
    assert slips._legs(roff, now) == slips._legs(ron, now)
    st = slip_builder.normalize_settings({"book": "underdog"})
    t0 = datetime(2000, 1, 1, tzinfo=timezone.utc)
    assert [slip_builder.why_excluded(r, st, picklog.MODEL_VERSION, t0) for r in roff] == \
           [slip_builder.why_excluded(r, st, picklog.MODEL_VERSION, t0) for r in ron]
    allowed = ("A+", "A", "A-", "B+", "B", "B-")
    assert [r["id"] for r in roff if r.get("grade") in allowed and (r.get("units") or 0) > 0] == \
           [r["id"] for r in ron if r.get("grade") in allowed and units_all.staked(r)]                    # posts' filter
    assert server.team_exposure([{"nick": r["nick"], "kills": r} for r in roff if r.get("team_name") == "Echo"]) == \
           server.team_exposure([{"nick": r["nick"], "kills": r} for r in ron if r.get("team_name") == "Echo"])
    # A same-match veto binds on the member record before the legacy floor.
    # Preserve the two plain stake exclusions and assert the explicit veto in both modes.
    for board in (off, on):
        capped = workspace_api.record_of(dict(board["ud:t7"]))
        assert capped["scout"]["units"] == 0 and capped["scout"]["no_stake"] == "model_zero"
        assert slip_quality.exclusion(capped, t0, research_ok=True) == "no_stake"
    assert [slip_quality.exclusion(workspace_api.record_of(dict(on[k])), t0, research_ok=True)
            for k in ("ud:gatecap", "ud:gate")] == ["stake", "stake"]
    for a, b in zip(roff, ron):
        ra, rb = workspace_api.record_of(dict(a)), workspace_api.record_of(dict(b))
        assert slip_quality.exclusion(ra, t0, research_ok=True) == slip_quality.exclusion(rb, t0, research_ok=True), a["id"]
        assert parity.of_record(ra, rated=True) == parity.of_record(rb, rated=True), a["id"]


def test_cs2_record_and_my_picks_check_read_the_model_stake(site):
    on = _board(site, True)
    rec = workspace_api.record_of(dict(on["ud:lean"]))
    assert rec["scout"]["units"] == 0.5 and rec["scout"]["units_model"] == 0.0
    fc = {"units": 0.0, "grade": "LEAN"}
    assert workspace_api._same_stake_and_grade(on["ud:lean"], fc)                    # never 'forecast_mismatch' for a floor stake
    assert not workspace_api._same_stake_and_grade(on["ud:lean"], {"units": 0.5, "grade": "LEAN"})
    assert workspace_api._same_stake_and_grade(on["ud:t7"], {"units": 1.0, "grade": "B+"})   # a same-match drop, as before
    assert workspace_api._same_stake_and_grade(on["ud:staked"], {"units": 1.0, "grade": "B+"})
    rec = workspace_api.record_of(dict(on["ud:notoffered"]))
    assert "units_model" not in rec["scout"]


def test_lc1_held_letter_reads_lean_with_the_lean_stake(ua_on):
    held = letter_containment._cs2_lean({"side": "More", "grade": "B+", "model_grade": "B+", "units": 1.0, "units_model": 1.0, "p": 0.64})
    assert (held["grade"], held["units"], held["units_model"], held["letter_held"]) == ("LEAN", 0.5, 0.0, True)
    # fixer (review 2026-11-30): a held row whose side the feed no longer offers has no pick to stake, as outside a hold
    for gone in ({"unavailable": "The feed no longer offers the Over"}, {"side_unavailable": True}, {"available": False}):
        held = letter_containment._cs2_lean(dict({"side": "More", "model_grade": "B", "units": 0.0, "p": 0.6}, **gone))
        assert held["units"] == 0.0 and "units_model" not in held, gone
    ua_on.setenv("SCOUT_UNITS_ALL", "0"); ua_on.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    held = letter_containment._cs2_lean({"side": "More", "grade": "B+", "model_grade": "B+", "units": 1.0, "p": 0.64})
    assert held["units"] == 0.0 and "units_model" not in held


# ------------------------------------------------------------------------------------------------------------- CS2 card
def test_cs2_card_lean_and_gated_letter(card, site):
    set_grade, logged = card
    site.setenv("SCOUT_UNITS_ALL", "1")
    set_grade(_grade_stub(p_more=0.47, p_less=0.53, grade="C", grade_less="C", units=0.0, units_less=0.0))      # Lean Under 53%
    h = hget("/api/grade?player=s0und&line=36.5&prop=kills&maps=12&book=underdog")
    v = h.body()["verdict"]
    assert (v["side"], v["grade"], v["units"], v["units_model"]) == ("Less", "LEAN", 0.5, 0.0)
    assert logged[-1]["units"] == 0.0                                                 # the pick log keeps the model's own stake
    set_grade(_grade_stub(line=35.5, p_more=0.25, p_less=0.75, grade="C", grade_less="A", units=0.0, units_less=0.0,
                          zero_reason="only 3 recent Maps 1-2", flags=["Gate D: only 3 Maps 1-2 - variance flag, capped 1.5U",
                                                                       "0 units: only 3 recent Maps 1-2"]))
    v = hget("/api/grade?player=s0und&line=35.5&prop=kills&maps=12&book=underdog").body()["verdict"]
    assert (v["model_grade"], v["units"], v["units_model"], v["stake_reason"]) == ("A", 1.5, 0.0, "only 3 recent Maps 1-2")
    assert "0 units" not in v["reason"] and logged[-1]["units"] == 0.0
    site.setenv("SCOUT_UNITS_ALL", "0"); site.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output                                               # the flag joins the card's cache key
    v = hget("/api/grade?player=s0und&line=35.5&prop=kills&maps=12&book=underdog").body()["verdict"]
    assert v["units"] == 0.0 and "units_model" not in v and "0 units: only 3 recent Maps 1-2" in v["reason"]


def test_a_row_saved_before_ua1_never_shows_more_than_the_floor_until_regraded(site):
    """Fixer (review 2026-11-30): BOARD rows restored from .cache/board.json after the deploy have no ua_cap (the cap of their
    grade flags) until their next regrade. A gated letter the model holds at 0 then shows the floor (0.5U), never its uncapped
    table stake (the card reads the live flags and may cap at 1.5U - the board must never show more than that)."""
    site.setenv("SCOUT_UNITS_ALL", "1")
    F.board_case(site.setattr)
    for rid in ("ud:gatecap", "ud:gate", "ud:lean", "ud:staked"):
        server.BOARD[rid].pop("ua_cap", None)
    rows = {r["id"]: r for r in server.board_payload("underdog")["rows"]}
    assert (rows["ud:gatecap"]["units"], rows["ud:gatecap"]["units_model"]) == (0.5, 0.0)
    assert (rows["ud:gate"]["units"], rows["ud:lean"]["units"], rows["ud:staked"]["units"]) == (0.5, 0.5, 1.0)
    assert all("_ua_cap" not in r for r in rows.values())


def test_board_and_card_agree_on_a_gated_letter(ua_on, site):
    """The board saves the grade's smallest flag cap (ua_cap) when it grades; the card reads the same flags: one stake per line."""
    g = {"flags": ["Gate D: only 3 Maps 1-2 - variance flag, capped 1.5U"], "grade_less": "A", "zero_reason": "only 3 recent Maps 1-2"}
    v = {"side": "Less", "units": 0.0, "model_grade": "A", "grade": "LEAN", "p": 0.75, "reason": "x - 0 units: only 3 recent Maps 1-2"}
    board_row = units_all.cs2_apply(dict(v), units_all.flag_cap(g, "Less"))
    card_res = units_all.cs2_card({"verdict": dict(v), "grade": g})
    assert board_row["units"] == card_res["verdict"]["units"] == 1.5


# ------------------------------------------------------------------------------------------------------------- LoL / NBA / NFL
def test_flag_off_workspace_records_are_the_base_commits(env, monkeypatch):
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0"); monkeypatch.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    monkeypatch.setattr(server, "PP_OPEN_LINK", False)        # unpark-1220: the links are on by default; PP_OPEN_LINK=0 is part of the base
    monkeypatch.setenv("SCOUT_PAYOUT_MODIFIERS", "0")          # pmod-1 (coverage-1220) adds a payout block per record; =0 is part of the base
    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for sp in ("nba", "nfl", "lol"):
        st, doc = get(env, f"board?sport={sp}")
        assert st == 200 and _norm(doc["records"]) == _norm(gold["ws_" + sp]), sp
    d = json.loads(server.lol_member_board())
    d.pop("at", None)
    assert _norm(d) == _norm(gold["lol_member"])


def test_lol_rows_carry_the_grade_stake(ua_on, env):
    r = recs(env, "lol")
    a = r[("Harky", "underdog")]["scout"]
    assert (a["grade"], a["units"], a["units_model"]) == ("A-", 1.5, 0.0) and a["stake_reason"] == server.LOL_UNITS_NOTE
    lean = r[("Guigo", "underdog")]["scout"]
    assert lean["grade"] is None and lean["side"] == "over" and lean["units"] == 0.5          # a Lean: 0.5U
    for k, x in r.items():
        s = x["scout"]
        if (s.get("offer_fact") or {}).get("stake"):                       # E24 (default on): a one-sided payout the policy does
            assert s["units"] is None and s["stake_reason"] == s["offer_fact"]["stake"], k     # not price has no stake
        elif s.get("hold") or not s.get("side") or not x["offer"][s["side"]]["offered"]:
            assert s["units"] is None and "units_model" not in s, k           # one-sided / not offered: no stake
        else:
            assert s["units"] >= 0.5, k
    doc = json.loads(server.lol_member_board())
    assert doc["stake_note"] == server.LOL_UNITS_NOTE and "0U" not in json.dumps(doc["slips"])
    assert all(row["units"] is None or row["units"] >= 0.5 for row in doc["rows"])


def test_lol_receipt_keeps_the_stake_shown(ua_on, env):
    r, legs = lol_legs(env)
    assert track(env, legs, "underdog", "standard")[0] == 200
    x = next(p for p in mine(env)["receipts"] if p["player"] == "Harky")
    assert (x["units"], x["units_model"], x["forecast_units"]) == (1.5, 0.0, 0.0)      # what was shown; the saved forecast's own
    assert x["projection"] == r[("Harky", "underdog")]["scout"]["projection"] is not None      # fixer: a stored receipt keeps it


@pytest.mark.parametrize("flag", ["1", "0"])
def test_lol_and_nba_receipts_keep_every_base_field(env, monkeypatch, flag):
    """Receipts are stored for good: whatever the flag, a new receipt carries every field the base commit's payload() wrote
    (base 0ea6178a / c66ad86d: workspace_lol / workspace_sports payload keys), and with the flag off nothing more."""
    monkeypatch.setenv("SCOUT_UNITS_ALL", flag)
    base = {"player", "team", "opponent", "matchup", "competition", "stat_label", "period_label", "platform_label", "scout_side", "on_side",
            "displayed_p", "grade", "units", "stake_reason", "projection", "forecast_p", "forecast_at", "forecast_grade", "forecast_units",
            "l10", "feed_at", "rules_version", "entry_type"}
    r, legs = lol_legs(env)
    assert track(env, legs, "underdog", "standard")[0] == 200
    n = recs(env, "nba")
    assert track(env, [leg(n[("Reed Lean", "prizepicks")], "over"), leg(n[("Karl Anders", "prizepicks")], "under")], "prizepicks")[0] == 200
    got = {p["player"]: p for p in mine(env)["receipts"]}
    for who, extra in (("Harky", set()), ("Reed Lean", {"research", "hold"})):
        x = got[who]
        assert base | extra <= set(x), (who, sorted(base | extra - set(x)))
        assert x["projection"] is not None, who
        if flag == "0":
            assert "units_model" not in x and x["units"] == 0, who


def test_nba_nfl_rows_carry_the_grade_stake(ua_on, env):
    for lg in ("nba", "nfl"):
        st, doc = get(env, f"board?sport={lg}")
        for x in doc["records"]:
            s = x["scout"]
            if s.get("grade"):
                assert s["units"] == units_all.SPORTS.get(s["grade"], 0.5) and s["units_model"] == 0, x["key"]
                assert s["stake_reason"].startswith("Stake from the grade") and "Stakes remain 0" not in json.dumps(s)
            elif s.get("side") and (s.get("hold") or {}).get("short") == "No grade yet":
                assert s["units"] == 0.5 and s["units_model"] == 0, x["key"]            # Lean Over / Under: 0.5U
            else:
                assert s["units"] is None and "units_model" not in s, x["key"]          # no Grader side: no stake
    reed = recs(env, "nba")[("Reed Lean", "prizepicks")]["scout"]
    assert (reed["grade"], reed["units"]) == ("B", 0.5)


def test_nba_receipt_keeps_the_stake_shown(ua_on, env):
    r = recs(env, "nba")[("Reed Lean", "prizepicks")]
    code, _ = track(env, [leg(r, "over"), leg(recs(env, "nba")[("Karl Anders", "prizepicks")], "under")], "prizepicks")
    assert code == 200
    x = next(p for p in mine(env)["receipts"] if p["player"] == "Reed Lean")
    assert (x["grade"], x["units"], x["units_model"], x["forecast_units"]) == ("B", 0.5, 0, 0)


def _nba_reed(over=1, under=1):
    from tests.workspace_other_fixture import nba_board
    import copy
    import workspace_sports
    doc, view = nba_board()
    m = copy.deepcopy(next(x for x in doc["markets"] if x["n"] == "Reed Lean"))
    q = m["q"][0]
    q["o"] = [over, under]
    return workspace_sports.record_of("nba", doc, m, q, view)[0]


def test_nba_nfl_lettered_side_not_offered_has_no_stake(ua_on):
    """Fixer (review 2026-11-30): a lettered B Over whose Over the platform does not offer right now (a two-sided line with one
    side suspended, e.g. Polymarket / BetRivers) has no pick to stake - no stake drawn, no 'Stakes remain 0' words."""
    s = _nba_reed()["scout"]
    assert (s["grade"], s["units"], s["units_model"]) == ("B", 0.5, 0)            # offered: the grade's stake
    r = _nba_reed(over=0)
    s = r["scout"]
    assert r["offer"]["over"]["offered"] is False and s["side"] == "over" and s["grade"] == "B"
    assert s["units"] is None and "units_model" not in s and s["stake_reason"] is None
    assert "Stakes remain 0" not in json.dumps(s) and "0U" not in json.dumps(s)
    ua_on.setenv("SCOUT_UNITS_ALL", "0"); ua_on.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    s = _nba_reed(over=0)["scout"]
    assert (s["units"], s["stake_reason"]) == (0, "Stakes remain 0.")              # rollback: today's exact output


def test_extra_book_copies_carry_no_stake_words_and_the_flag_joins_their_key(ua_on):
    """Fixer (review 2026-11-30): an NBA/NFL extra-book copy has no stake ('stakes are set for that entry only'), so it must not
    copy the base record's 'Stake from the grade ...' detail either; its shared body changes with the flag, so the flag joins
    the ws_books key."""
    import workspace_books
    base = _nba_reed()
    assert "Stake from the grade" in base["scout"]["validation"]["detail"]
    off = {"offered": True, "payout": None, "price": None}
    for line in (6.5, 7.5):                                       # the same line, another line
        r = workspace_books.derive("fanduel", "FanDuel", "sportsbook", "nba", [base], line, dict(off, price=1.91), dict(off, price=1.91),
                                   "2099-01-01T00:00:00Z", "2099-01-01T00:00:00Z", "k", read=lambda b, l: (None, None))
        s = r["scout"]
        assert s["units"] is None and "units_model" not in s, line
        assert "Stake from the grade" not in json.dumps(s), line
    keys = []

    class Srv:
        def shared(self, k, fn, ttl=None, stale=0, **kw):
            keys.append(k)
            return 200, b"{}"
    workspace_books.board(Srv(), "nba", "fanduel")
    ua_on.setenv("SCOUT_UNITS_ALL", "0"); ua_on.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    workspace_books.board(Srv(), "nba", "fanduel")
    assert keys[0] != keys[1] and units_all.key() in keys[1]


def test_sports_selection_stays_on_the_letter():
    assert slip_quality.STAKE_RULE == {"cs2": "staked", "lol": "letter", "nba": "letter", "nfl": "letter", "soccer": "letter",
                                       "tennis": "letter", "dota": "letter"}  # dota-grades-on-1211


# ------------------------------------------------------------------------------------------------------------- soccer / tennis
def _exp(grade, **extra):
    o = {"sport": "soccer", "platform": "prizepicks", "offer_id": "x", "revision": "r", "stat": "shots", "scope": "full_game", "line": 1.5,
         "start": "2099-01-02T18:00:00Z", "sides": {"over": {}}, "variant": "standard", "observed_at": "2099-01-01T00:00:00Z",
         "event_id": "n:e", "player_id": "n:p", "player": "P", "label": "Shots", "match": "A vs B"}
    research = {"identity": {"event_id": "e", "player_id": "p", "competition": "eng.1"}, "games": [{"value": v} for v in (1, 2, 0, 3, 1, 2)],
                "scope": "full_game"}
    f = {"side": "over", "grade": grade, "p_side": 0.45, "p_over": 0.45, "p_under": 0.55, "p_push": 0.0, "projection": 1.2, "range80": [0, 3],
         "model_version": "m", "made_at": "2099-01-01T00:00:00Z", "sample": 6, "id": "fid", "sport": "soccer", **extra}
    return wx._record(o, research, f)


FAV = {"p_side": 0.55, "p_over": 0.55, "p_under": 0.45}       # the offered Over is the model's own side


def test_soccer_tennis_letters_carry_their_stake(ua_on):
    ua_on.setenv("SCOUT_ONESIDED_STAKE_RULE", "0")    # the ua-1 ladder on an Over-only fixture; E24's payout rule: test_offer_sides_1201
    for grade, want in (("A+", 3.0), ("A", 2.0), ("A-", 1.5), ("B+", 1.0), ("B", 0.5), ("Lean", 0.5)):
        s = _exp(grade, units=None, **FAV)["scout"]
        assert (s["units"], s["units_model"], s["stake_reason"]) == (want, 0.0, f"Stake {want:g}U · new model"), grade
    s = _exp("Lean", units=0.0, thin_model={"version": "thin-1"}, **FAV)["scout"]
    assert s["stake_reason"] == "Stake 0.5U · new model"           # 6 saved games: the thin model's own words, the stake shown
    assert wx.member_stake_reason({"units": 0.0, "thin_model": {"version": "thin-1"}}, 3, shown=1.5) == "Stake 1.5U · under 5 past games"
    s = _exp(None, units=None)["scout"]
    assert s["units"] is None and "units_model" not in s            # no letter: no stake
    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))["expansion"]
    ua_on.setenv("SCOUT_UNITS_ALL", "0"); ua_on.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    assert _norm([_exp(g, **e) for g, e in (("Lean", {"thin_model": {"version": "thin-1"}, "units": 0.0}), ("A", {"units": None}),
                                             ("B+", {"component_model": "x", "units": 0.0}), (None, {"units": None}))]) == _norm(gold[:4])


def test_one_sided_expansion_line_the_model_expects_to_lose_has_no_stake(ua_on):
    """Fixer (review 2026-11-30): an Over-only soccer / tennis line graded on the Over while the model's own chance there is under
    50% (its side, the Under, is not offered) has no pick to stake - as CS2 (no_less_side) and LoL (pick_offered) never stake it.
    No stake is drawn: units None, no units_model, no '0U' words."""
    for grade in ("Lean", "A", "B+"):
        s = _exp(grade, units=None)["scout"]                       # p_side 0.45 on an Over-only line
        assert s["units"] is None and "units_model" not in s and s["stake_reason"] is None, grade
        assert s["grade"] == grade and s["side"] == "over"         # the grade and side are untouched
    assert _exp("Lean", units=None)["offer"]["under"]["offered"] is False
    ua_on.setenv("SCOUT_UNITS_ALL", "0"); ua_on.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    s = _exp("Lean", units=None)["scout"]
    assert s["units"] == 0.0 and s["stake_reason"] == "Stake 0U · new model"      # rollback: today's exact output


def test_expansion_side_not_offered_has_no_stake(ua_on):
    rec = _exp("A", units=None, side="under", p_side=0.55, p_over=0.45, p_under=0.55)     # only the Over is offered
    s = rec["scout"]
    assert s["units"] is None and "units_model" not in s and s["stake_reason"] is None


def test_expansion_receipt_keeps_the_stake_shown(ua_on):
    ua_on.setenv("SCOUT_ONESIDED_STAKE_RULE", "0")    # the ua-1 receipt on an Over-only fixture; E24's payout rule: test_offer_sides_1201
    rec = _exp("A", units=None, **FAV)
    x = {"rec": rec}
    p = wx.payload(x, {"side": "over"}, {})
    assert (p["units"], p["units_model"], p["forecast_units"]) == (2.0, 0.0, 0)
    ua_on.setenv("SCOUT_UNITS_ALL", "0"); ua_on.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    p = wx.payload({"rec": _exp("A", units=None)}, {"side": "over"}, {})
    assert p["units"] == 0 and "units_model" not in p and p["projection"] == 1.2


# ------------------------------------------------------------------------------------------------------------- pages
@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_v3_lean_only_sports_row_reads_its_stake(tmp_path):
    js = (ROOT / "web" / "v3" / "board.js").read_text(encoding="utf-8")
    lean_only = re.search(r"  function leanOnly\(r\) \{.*?\n  \}", js, re.S).group(0)
    stake_of = re.search(r"  function stakeOf\(r, tr\) \{.*?\n  \}", js, re.S).group(0)
    src = "const window = {};\n" + lean_only + "\n" + stake_of + """
const r = u => ({scout: {side: 'over', grade: null, hold: {short: 'No grade yet'}, units: u}});
console.log(JSON.stringify([stakeOf(r(0.5)), stakeOf(r(null)), stakeOf({scout: {side: 'under', grade: 'A', units: 1}}),
  stakeOf({scout: {side: null, units: null}}), stakeOf(Object.assign(r(0.5), {extra: true}))]));"""
    f = tmp_path / "s.js"
    f.write_text(src, encoding="utf-8")
    out = json.loads(subprocess.run([NODE, str(f)], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert out == ["0.5", "0", "1", None, None]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_classic_board_texts_show_the_stake_and_never_0u(tmp_path):
    from tests.test_audit13_site_ui import run_page
    rows = [{"id": "a", "side": "Less", "grade": "LEAN", "model_grade": "LEAN", "units": 0.5, "units_model": 0.0, "p": 0.531, "state": "GRADE"},
            {"id": "b", "side": "More", "grade": "LEAN", "model_grade": "A", "units": 1.5, "units_model": 0.0, "p": 0.75, "state": "GRADE",
             "stake_reason": "only 3 recent Maps 1-2"},
            {"id": "c", "side": "More", "grade": "B+", "model_grade": "B+", "units": 1.0, "units_model": 1.0, "p": 0.64, "state": "GRADE"},
            {"id": "d", "side": "More", "grade": "LEAN", "model_grade": "LEAN", "units": 0, "p": 0.53, "state": "GRADE"}]
    out = run_page(tmp_path, "(() => INPUT.rows.map(r => ({why: stakeWhy(r), stake: boardStakeHtml(r), bet: isBet(r), ltl: mcWhy(Object.assign({reason: ''}, r))})))()",
                   {"rows": rows})
    a, b, c, d = out
    assert a["why"] == "Lean – the chance is under 55% · 0.5U, the Lean stake" and "0.5U" in a["stake"] and not a["bet"]
    assert b["why"] == "A · 1.5U — only 3 recent Maps 1-2" and "1.5U" in b["stake"] and not b["bet"]
    assert c["bet"] and "1U" in c["stake"]
    assert d["why"] == "Lean – the chance is under 55%, so 0 units" and "0U" in d["stake"]     # no units_model (flag off): as before
    for x in (a, b, c):
        assert "0U" not in x["stake"].replace("1.0U", "") and "0 units" not in x["why"] and "0 units" not in x["ltl"]


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_compare_tray_chip_and_cap_tooltip_follow_the_model_stake(tmp_path):
    """Fixer (review 2026-11-30): the compare tray keeps units_model (card rows too) and breaks ties on the model's stake; with
    ua-1 on, the 'Bets only' chip and the same-match cap tooltip say what is true of the shown stakes. Flag off: as before."""
    from tests.test_audit13_site_ui import run_page
    out = run_page(tmp_path, """(() => {
      const base = {side: "More", p: 0.64, grade: "B+", model_grade: "B+", state: "GRADE"};
      const capped = Object.assign({}, base, {units: 0.5, units_model: 0, cap_n: 8, units_full: 1}), staked = Object.assign({}, base, {units: 0.5, units_model: 0.5});
      const card = ctRowOfCard({grade: {prop: "kills", line: 20.5}, verdict: {side: "More", p: 0.75, grade: "LEAN", model_grade: "A", units: 1.5, units_model: 0,
                                stake_reason: "only 3 recent Maps 1-2"}});
      const cardOff = ctRowOfCard({grade: {prop: "kills", line: 20.5}, verdict: {side: "More", p: 0.75, grade: "A", units: 2}});
      const snap = ctSnap(Object.assign({}, capped, {letter_held: true}));
      const rank = [ctRank(capped, staked), ctRank(Object.assign({}, capped, {units: 0.5}), Object.assign({}, staked, {units: 0.5}))];
      const offRank = ctRank({p: 0.6, grade: "B", units: 0.5}, {p: 0.6, grade: "B", units: 1});
      const offChip = betsChipText(), offTip = capFull({side: "More", cap_n: 8, units: 0.5, units_full: 1, cap_reason: "same-match cap (8 bets on this team)"}, "Echo", 3);
      document.documentElement = {dataset: {}};          // the stub DOM has none; the page marks <html data-ua="1">
      uaMark(true);
      const onChip = betsChipText(), onTip = capFull({side: "More", cap_n: 8, units: 0.5, units_full: 1, units_model: 0.5, cap_reason: "same-match cap (8 bets on this team)"}, "Echo", 3);
      uaMark(false);
      return {card, cardOff, snap, rank, offRank, offChip, offTip, onChip, onTip};
    })()""")
    assert out["card"]["units_model"] == 0 and out["card"]["units"] == 1.5 and "units_model" not in out["cardOff"]
    assert out["snap"]["units_model"] == 0 and out["snap"]["letter_held"] is True
    assert out["rank"][0] > 0                     # same chance and letter: the model-staked line ranks first, as before ua-1
    assert out["offRank"] > 0                     # flag off: the old tie-break on units
    assert out["offChip"] == "Including 0U lines" and "capped at 3U" in out["offTip"]
    assert "0U" not in out["onChip"] and out["onChip"] == "Including lines the model stakes at 0 units"
    assert "model's stakes" in out["onTip"] and "0.5U" in out["onTip"]


def test_lol_side_not_offered_and_one_sided_rows_have_no_stake(tmp_path, monkeypatch):
    """A LoL line whose model side the book does not list (Underdog: the Under option missing / suspended) or a one-sided line:
    no pick to stake - units None and no units_model; a two-sided Lean: 0.5U."""
    import threading
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    monkeypatch.setattr(server, "_LOL_MEMBER", {"mtime": None, "body": None, "lock": threading.Lock()})

    def row(key, sides, side, grade, policy):
        return {"platform": "underdog", "market_key": key, "market_type": "single", "player": key, "team": "T1", "opponent": "T2",
                "series_start": "2099-01-02T18:00:00Z", "stat": "kills", "scope": "Maps 1-2", "line": 7.5, "sides": sides,
                "link": {"sid": "s1"}, "quote_checked_at": _recent(),       # es-stale-1211: re-read a minute ago
                "forecast": {"current": True, "model_side": side, "grade": grade, "units_policy": policy,
                             "p_over": 0.4, "p_under": 0.6, "inputs": {}}}
    from tests.test_lol_member_page import _recent
    both = {"higher": {"status": "active"}, "lower": {"status": "active"}}
    doc = {"rows": [row("lean", both, "under", "Lean", 0.0),
                    row("notoffered", {"higher": {"status": "active"}, "lower": {"status": "suspended"}}, "under", "B", 0.5),
                    row("onesided", {"higher": {"status": "active"}}, "under", "B", 0.5)]}
    path = tmp_path / "board.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    rows = {r["player"]: r for r in json.loads(server._lol_member_rebuild(path, ("t",)))["rows"]}
    assert (rows["lean"]["units"], rows["lean"]["units_model"]) == (0.5, 0.0)
    for k in ("notoffered", "onesided"):
        assert rows[k]["units"] is None and "units_model" not in rows[k], k
    import workspace_lol
    assert workspace_lol.record_of(rows["notoffered"], {}, [])["scout"]["units"] is None


def test_mark_html_is_memoised_and_off_returns_the_page_itself(monkeypatch):
    """The classic /sports page mark: one copy per page object (the gzip / ETag caches key on body identity, 700 members = one
    compression), and SCOUT_UNITS_ALL=0 returns the very same bytes object."""
    page = b'<!doctype html>\n<html lang="en"><head></head><body>x</body></html>'
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    a, b = units_all.mark_html(page), units_all.mark_html(page)
    assert a is b and a.startswith(b'<!doctype html>\n<html data-ua="1" lang="en">') and a.count(b"data-ua") == 1
    assert units_all.mark_html(b"{}") == b"{}" and units_all.mark_html("text") == "text"
    monkeypatch.setenv("SCOUT_UNITS_ALL", "0"); monkeypatch.setenv("SCOUT_SIDE_FACTS", "0")      # os-3 too: the full rollback = the base output
    assert units_all.mark_html(page) is page


def test_mark_html_is_single_flight_under_700_concurrent_requests(monkeypatch):
    """700 members opening a cold classic /sports page at once get one marked copy (one shared gzip), never one each."""
    import threading
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    page = b'<html lang="en"><body>' + b"x" * 200000 + b"</body></html>"
    got, gate = [], threading.Barrier(700)

    def hit():
        gate.wait()
        got.append(units_all.mark_html(page))
    ts = [threading.Thread(target=hit) for _ in range(700)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(got) == 700 and len({id(x) for x in got}) == 1
