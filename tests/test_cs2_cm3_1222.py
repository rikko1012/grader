"""cm-3, the last step on cm-2's CS2 chance (cs2_cm3.py): headshots Maps 1-2 on, kills off, and every reader of a cm-2 grade reads
perf-cm3 as well."""
import pytest

import comparison
import cs2_cm3
import cs2_holds
import dist_view
import grader
import line_chance
import picklog
import veto_serve
import vm2


def _base_leg(prop="kills", line=30.5, lam=32.0, sd=6.5, p_team_market=0.5, version="perf-cm3"):
    pf = {
        "version": version,
        "lambda": lam,
        "lambda_kills": lam,
        "sd": sd,
        "spread_c": 1.4,
        "hs_per_kill": 0.48,
        "perf2": {"version": "perf-2", "lambda": lam - 0.5, "sd": sd},
        "cm2_live": {"model": "cm-2", "lambda": lam, "sd": sd, "features": {}, "inputs": {}},
    }
    return {
        "prop": prop,
        "scope": "12",
        "line": line,
        "line_type": "standard",
        "maps_played": 25,
        "kpr": 0.72,
        "hs_pct": 0.48,
        "rating": 1.08,
        "roster_confirmed": True,
        "p_team_market": p_team_market,
        "market_quality": "HARD",
        "perf": pf,
    }


def _hs(line=13.5, lam=16.5, version="perf-cm3", price=0.55):
    g = _base_leg(prop="hs", line=line, lam=lam, p_team_market=price, version=version)
    g["hs_pct"] = 48
    g["perf"].update(lambda_kills=lam / 0.48, spread_c_kills=1.4, maps=2)
    return g


def _row(g):
    """The board row of a grade, as the other-line readers get it."""
    side = "More" if g["p_more"] > g["p_less"] else "Less"
    return {"line": g["line"], "p": max(g["p_more"], g["p_less"]), "side": side, "prop": g["prop"], "scope": "12", "perf_on": True,
            "dist": line_chance.compact_dist(g["dist"]), "model_outcomes": g["probs_raw"]}


def test_headshots_are_on_and_kills_is_off(monkeypatch):
    for k in (cs2_cm3.SWITCH, cs2_cm3.KILLS_SWITCH):
        monkeypatch.delenv(k, raising=False)
    assert (cs2_cm3.version("hs"), cs2_cm3.version("kills")) == ("perf-cm3", "perf-cm2")
    monkeypatch.setenv(cs2_cm3.KILLS_SWITCH, "1")
    assert cs2_cm3.version("kills") == "perf-cm3"
    monkeypatch.setenv(cs2_cm3.SWITCH, "0")                  # one switch turns the whole step off
    assert cs2_cm3.version("hs") == cs2_cm3.version("kills") == "perf-cm2"


def test_both_switches_are_in_the_model_version_with_the_code_defaults():
    defaults = dict(picklog.GRADE_ENV_SWITCHES)
    assert defaults[cs2_cm3.SWITCH] == "1" and defaults[cs2_cm3.KILLS_SWITCH] == ("1" if cs2_cm3.LIVE["kills"] else "0")


def test_headshots_keep_their_side_and_move_toward_half():
    for line in (12.5, 13.5, 15.5, 16.5, 18.5, 21.5):
        old, new = (grader.grade_leg(_hs(line=line, version=v)) for v in cs2_cm3.VERSIONS)
        assert (old["p_more"] > 0.5) == (new["p_more"] > 0.5) and abs(new["p_more"] - 0.5) <= abs(old["p_more"] - 0.5)
        assert new["lambda_final"] == old["lambda_final"] and new["probs_raw"] == old["probs_raw"]     # the projection is cm-2's
        o, u = new["probs_raw"]["over"], new["probs_raw"]["under"]
        assert new["p_more"] == pytest.approx(cs2_cm3.apply(o / (o + u), cs2_cm3.step("hs")), abs=1e-3)
        assert "log_odds" not in old["dist"]


def test_undo_is_the_inverse_of_apply():
    for ab in (cs2_cm3.step("hs"), cs2_cm3.step("kills", 0.7), cs2_cm3.step("kills")):
        for p in (0.03, 0.22, 0.5, 0.58, 0.9):
            assert cs2_cm3.undo(cs2_cm3.apply(p, ab), ab) == pytest.approx(p, abs=1e-9)
    assert cs2_cm3.apply(0.61, None) == cs2_cm3.undo(0.61, None) == 0.61
    assert cs2_cm3.shown(0.5, 0.4, 0.1, {"kind": "normal"}) == (0.5, 0.4, 0.1)
    o, u, q = cs2_cm3.shown(0.5, 0.4, 0.1, {"log_odds": [0.72538, 0.0]})
    assert o + u + q == pytest.approx(1) and q == 0.1 and 0.45 < o < 0.5


@pytest.mark.parametrize("version", cs2_cm3.VERSIONS)
@pytest.mark.parametrize("line", [12.5, 14.5, 15.0, 19.5])
def test_the_chance_at_another_line_is_what_the_card_prints_there(version, line):
    g = grader.grade_leg(_hs(line=line, version=version))
    x = _row(g)
    assert line_chance.cs2_at(x, line)["p_side"] == x["p"]
    there = grader.grade_leg(_hs(line=line + 1, version=version))
    assert line_chance.cs2_at(x, line + 1)["p_side"] == pytest.approx(max(there["p_more"], there["p_less"]), abs=1.1e-3)
    o, u, _ = comparison.probs_at(g["dist"], line)
    assert o / (o + u) == pytest.approx(g["p_more"], abs=1.1e-3)
    assert line_chance.cs2_at(dict(x, dist={k: v for k, v in x["dist"].items() if k != "log_odds"}), line) is None or version == "perf-cm2"


@pytest.mark.parametrize("version", cs2_cm3.VERSIONS)
def test_playable_lines_follow_the_printed_chance(version):
    v = grader.grade_leg(_hs(line=16.5, version=version))["value"]
    for key, side, step in (("more_playable_at_or_below", "p_more", 1), ("less_playable_at_or_above", "p_less", -1)):
        assert grader.grade_leg(_hs(line=v[key], version=version))[side] >= 0.6295
        assert grader.grade_leg(_hs(line=v[key] + step, version=version))[side] < 0.6305


def test_the_chart_note_says_when_the_printed_chance_was_pulled():
    notes = [dist_view.view(grader.grade_leg(_hs(version=v)))["note"] for v in cs2_cm3.VERSIONS]
    assert "chance cap" in notes[0] and "pulled toward 50% to match settled lines" in notes[1]


def test_readers_accept_both_names():
    assert set(cs2_cm3.VERSIONS) <= set(veto_serve.vm1_module().SOURCES) and set(cs2_cm3.VERSIONS) <= set(grader.CONFIG["perf_versions"])
    for v in cs2_cm3.VERSIONS:
        cell, why = vm2.cell_check(_base_leg(prop="kills", version=v))
        assert why is None and cell is not None
        assert cs2_holds.cm2_stale({"projection_source": v}) == cs2_holds.cm2_stale({"projection_source": "perf-cm2"})


def test_the_kills_step_still_works_for_a_test():
    """Off in cs2_cm3.LIVE; a grade routed under perf-cm3 keeps Gemini's formula, so the switch and the research still run."""
    dog, fav = (grader.grade_leg(_base_leg(line=32.5, lam=32.5, p_team_market=p)) for p in (0.25, 0.75))
    assert fav["p_more"] > dog["p_more"] + 0.03 and fav["projection_source"] == "perf-cm3"
