"""SLIP_QUALITY_V2 & production calibration defaults (2026-12-22):
- Drops negative-EV C grades from NBA/NFL Auto-build when SLIP_QUALITY_V2=1
- Excludes the 6 settled ~50% zero-signal markets while keeping sharp markets
- Leaves out a leg the sportsbooks price against, read from the row's own market_chance (0-1, same line and side)
- Promotes monotone slip_rank_c1 ranking for research sports
- Verifies server.DEFAULT_ON includes NBA_ASSISTS_CAL2, SOCCER_GA_PRIOR, TENNIS_POP_SHRINK, TENNIS_THIN_LEAN_CAP, SLIP_QUALITY_V2
"""
from datetime import datetime, timedelta, timezone

import pytest

import server
import slip_quality as sq


def _rec(sport="nba", stat="points", period="full_game", grade="B", side="over", p=0.61,
         book="prizepicks", oid="1", books=None, line_type="standard"):
    now = datetime.now(timezone.utc)
    r = {
        "sport": sport,
        "state": {"kind": "ok"},
        "event": {"id": f"e-{oid}", "label": "A vs B", "status": "scheduled",
                  "start_utc": (now + timedelta(hours=2)).isoformat()},
        "player": {"key": f"p-{oid}", "name": f"Player {oid}", "team": "TM"},
        "market": {"stat": stat, "period": period, "line_type": line_type},
        "offer": {"platform": book, "offer_id": oid, "line": 18.5,
                  "over": {"offered": True}, "under": {"offered": True}},
        "scout": {
            "side": side,
            "grade": grade,
            "p_over": p if side == "over" else 1 - p,
            "p_under": 1 - p if side == "over" else p,
            "p_push": 0.0,
            "projection": 21.0,
            "validation": {"kind": "live"} if sport == "cs2" else {"kind": "research"},
            "units": 0.5 if sport == "cs2" else 0,
        },
        "slip_ok": True,
    }
    if books is not None:                                    # books' chance of the OVER, as workspace_sports writes it
        r["market_chance"] = {"p_over": books, "p_under": round(1 - books, 4), "sources": 3}
    return r


def test_v2_drops_c_grades_and_keeps_ab_on_nba_nfl(monkeypatch):
    now = datetime.now(timezone.utc)
    rec_c = _rec(sport="nba", stat="points", grade="C", p=0.54)
    rec_b = _rec(sport="nba", stat="points", grade="B", p=0.61)

    monkeypatch.delenv("SLIP_QUALITY_V2", raising=False)
    assert sq.exclusion(rec_c, now, research_ok=True) is None

    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.delenv("SLIP_PP_RECORD", raising=False)       # off unless set
    assert sq.exclusion(rec_c, now, research_ok=True) == "grade"
    assert sq.exclusion(rec_b, now, research_ok=True) is None
    monkeypatch.setenv("SLIP_PP_RECORD", "1")                # po-1: per app - PrizePicks keeps the C letter, Underdog does not
    assert sq.exclusion(rec_c, now, research_ok=True) is None
    assert sq.exclusion(_rec(sport="nba", stat="points", grade="C", p=0.54, book="underdog"), now, research_ok=True) == "grade"


def test_v2_blocks_the_coin_flip_markets_and_keeps_the_others(monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    zero_cases = [
        ("nfl", "pass_yds", "full_game"),
        ("cs2", "kills", "map1"),
        ("soccer", "passes_attempted", "full_game"),
        ("tennis", "games_played", "full_game"),
        ("tennis", "games_won", "set1"),
    ]
    for sp, st, pr in zero_cases:
        assert sq.exclusion(_rec(sport=sp, stat=st, period=pr, grade="A"), now, research_ok=True) == "zero_signal"

    sharp_cases = [
        ("nfl", "rec_yds", "full_game"),
        ("cs2", "hs", "maps12"),
        ("soccer", "shots_on_target", "full_game"),
        ("tennis", "games_played", "set1"),
        ("tennis", "sets_played", "full_game"),         # won 117/184, then 73/131: not a coin flip (2026-12-22)
    ]
    for sp, st, pr in sharp_cases:
        assert sq.exclusion(_rec(sport=sp, stat=st, period=pr, grade="A"), now, research_ok=True) is None


def _why(monkeypatch, v2="1", **k):
    monkeypatch.setenv("SLIP_QUALITY_V2", v2)
    return sq.exclusion(_rec(stat=k.pop("stat", "threes"), p=0.60, **k), datetime.now(timezone.utc), research_ok=True)


def test_v2_books_rule_reads_the_rows_own_chance_for_graders_side(monkeypatch):
    # NBA standard line on PrizePicks: 57.735% needed, 3 points under it = 54.735%
    assert _why(monkeypatch, books=0.5473) == "sharp_disagree"
    assert _why(monkeypatch, books=0.5474) is None
    assert _why(monkeypatch, books=0.5473, v2="0") is None                         # rollback
    # Grader's side is the Under: the books' Under is what counts, never the side they favour
    assert _why(monkeypatch, side="under", books=0.60) == "sharp_disagree"
    assert _why(monkeypatch, side="under", books=0.40) is None
    # a whole-number line: 0.4648 / 0.3815 with a 15% push is 54.9% of decided results, kept; 0.4618 / 0.4116 is 52.9%, out
    now = datetime.now(timezone.utc)
    for over, under, want in ((0.4648, 0.3815, None), (0.4618, 0.4116, "sharp_disagree")):
        r = _rec(stat="rebounds", p=0.60)
        r["market_chance"] = {"p_over": over, "p_under": under, "sources": 3}
        assert sq.exclusion(r, now, research_ok=True) == want
    # Underdog (payout moves per pick), NFL and a non-standard line keep the 47% rule only
    for k in ({"book": "underdog"}, {"sport": "nfl", "stat": "rec_yds"}, {"line_type": "goblin"}):
        assert _why(monkeypatch, books=0.4701, **k) is None
        assert _why(monkeypatch, books=0.4699, **k) == "sharp_disagree"


def test_v2_no_book_price_never_removes_a_leg_and_never_moves_its_rank(monkeypatch):
    assert _why(monkeypatch) is None
    for bad in ({}, None, {"p_over": None}, {"p_over": 0.0}, {"p_over": 54.0}, {"p_over": True}):
        r = _rec(stat="threes", p=0.60)
        r["market_chance"] = bad
        assert sq.exclusion(r, datetime.now(timezone.utc), research_ok=True) is None
    assert sq.make_leg(_rec(p=0.60), None)["rank_p"] == sq.make_leg(_rec(p=0.60, books=0.70), None)["rank_p"]


def test_v2_every_reason_has_member_words():
    import pathlib
    import slip_modes
    hub = (pathlib.Path(__file__).parents[1] / "web" / "upgrade-hub.js").read_text(encoding="utf-8")
    for code in ("zero_signal", "sharp_disagree"):
        assert code in slip_modes.AROUND_WHY and f"{code}:'" in hub


def test_page_rules_match_the_server_cut(monkeypatch):
    monkeypatch.setenv("SLIP_QUALITY_V2", "0")
    assert sq.page_rules() is None
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    r = sq.page_rules()
    assert r["research_grades"] == list(sq.RESEARCH_GRADES_V2) and "C" not in r["research_grades"]
    assert "research_grades_by_app" not in r
    monkeypatch.setenv("SLIP_PP_RECORD", "1")
    assert sq.page_rules()["research_grades_by_app"] == {"prizepicks": list(sq.RESEARCH_GRADES_PP)} and "C" in sq.RESEARCH_GRADES_PP
    assert ["nfl", "pass_yds", None] in r["skip"]
    assert r["book_floors"] == {"nba|prizepicks": 0.54735} and r["book_floor"] == 0.47


@pytest.mark.parametrize("pp", ["0", "1"])
def test_build_around_button_follows_the_server_cut(monkeypatch, tmp_path, pp):
    """web/upgrade.js buildable against slip_quality.exclusion on the same records (an NBA letter carries 0 units on the live board)."""
    import json
    import pathlib
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    monkeypatch.setenv("SLIP_PP_RECORD", pp)
    recs = [_rec(), _rec(grade="C", p=0.54), _rec(books=0.50), _rec(books=0.56), _rec(books=0.50, book="underdog"),
            _rec(sport="nfl", stat="pass_yds"), _rec(sport="nfl", stat="rec_yds", side="under", books=0.40), _rec(sport="cs2", stat="hs", period="maps12")]
    recs.append(_rec())
    recs[-1]["scout"]["no_stake"] = "market_disagrees"
    recs += [_rec(grade="C", p=0.54, book="underdog"), _rec(sport="nfl", stat="rec", grade="C", p=0.54), _rec(grade="Lean")]
    want = [sq.exclusion(r, datetime.now(timezone.utc), research_ok=True) is None for r in recs]
    assert want == [True, pp == "1", False, True, True, False, True, True, False, False, pp == "1", False]
    src = (pathlib.Path(__file__).parents[1] / "web" / "upgrade.js").read_text(encoding="utf-8")
    a = src.index("  const buildable = (r) =>")
    js = tmp_path / "b.js"
    js.write_text("const R=" + json.dumps({"me": {"features": {"slip_rules": sq.page_rules()}}})
                  + ";const isNum=v=>typeof v==='number'&&Number.isFinite(v),gaBlocked=()=>false,gaGuards=()=>true;"
                  + src[a:src.index("  function legWithheld", a)] + "\nconsole.log(JSON.stringify(" + json.dumps(recs) + ".map(buildable)));", encoding="utf-8")
    assert json.loads(subprocess.run(["node", str(js)], capture_output=True, text=True, check=True).stdout) == want


def test_v2_monotone_ranking_for_research_sports(monkeypatch):
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    # Non-monotone band table where 65%+ won less than 60-65% (historical NBA dip)
    table = {
        "k": 150,
        "sport_bands": {
            "nba": [
                {"lo": 0.50, "hi": 0.55, "name": "50-55%", "n": 400, "observed": 0.51, "printed": 0.525},
                {"lo": 0.55, "hi": 0.60, "name": "55-60%", "n": 400, "observed": 0.56, "printed": 0.575},
                {"lo": 0.60, "hi": 0.65, "name": "60-65%", "n": 400, "observed": 0.62, "printed": 0.625},
                {"lo": 0.65, "hi": 1.0001, "name": "65%+", "n": 400, "observed": 0.58, "printed": 0.70},
            ]
        },
    }
    leg_lo = sq.make_leg(_rec(sport="nba", stat="points", grade="B", p=0.649, oid="10"), table=table)
    leg_hi = sq.make_leg(_rec(sport="nba", stat="points", grade="A", p=0.651, oid="11"), table=table)
    assert leg_hi["rank_p"] >= leg_lo["rank_p"]


def test_default_on_includes_validated_calibrations_and_v2():
    for flag in ("NBA_ASSISTS_CAL2", "SOCCER_GA_PRIOR", "TENNIS_POP_SHRINK", "TENNIS_THIN_LEAN_CAP", "SLIP_QUALITY_V2"):
        assert flag in server.DEFAULT_ON
    env = {"SLIP_QUALITY_V2": "0"}
    server.apply_default_flags(env)
    assert env["SLIP_QUALITY_V2"] == "0"
    assert env["NBA_ASSISTS_CAL2"] == "1"
    assert env["SOCCER_GA_PRIOR"] == "1"
