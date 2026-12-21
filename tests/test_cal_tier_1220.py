"""cal-tier-1220 (gradecore/cal_tier.py): the shown chance per grade tier - artifact, map, switches, the CS2 (esports_cal) and
tennis / soccer (offer_contracts/expansion_cal_tier.py) hooks, and the rollback (=0 / unset) byte-identical outputs."""
import copy
import json

import pytest

from gradecore import cal_tier as ct

FLAGS = ("CAL_TIER_1220", "CAL_TIER_1220_OWNER_ON") + tuple(f"CAL_TIER_1220_{s.upper()}" for s in ct.SPORTS)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in FLAGS + ("SCOUT_CAL_CHANCE",):
        monkeypatch.delenv(k, raising=False)
    ct.reset_cache()
    yield
    ct.reset_cache()


def _on(monkeypatch, **extra):
    monkeypatch.setenv("CAL_TIER_1220", "1")
    for k, v in extra.items():
        monkeypatch.setenv(k, v)
    ct.reset_cache()


# ------------------------------------------------------------------------------------------------------------ artifact
def test_the_committed_artifact_is_valid_and_records_the_verdicts():
    obj = ct.load(force=True)
    assert obj and obj["sha"] == ct._sha(obj["sports"])
    v = {s: d["verdict"] for s, d in obj["sports"].items()}
    assert v == {"cs2": "fail", "nba": "pass", "nfl": "fail", "soccer": "fail", "tennis": "fail", "lol": "insufficient", "dota": "fail"}
    for s, d in obj["sports"].items():
        assert d["why"] and d["input"]
        if d["verdict"] == "insufficient":
            assert d["tables"] == {}
        else:
            assert "*" in d["tables"] and d["test"]["folds"] and len(d["test"]["folds"]) >= 2
    bad = copy.deepcopy(obj)
    bad["sports"]["nba"]["tables"]["*"]["y"][0] = 0.9           # no longer monotone
    with pytest.raises(ValueError):
        ct.validate(bad)
    bad = copy.deepcopy(obj)
    bad["sha"] = "0" * 12
    with pytest.raises(ValueError):
        ct.validate(bad)


# ------------------------------------------------------------------------------------------------------------ switches
def test_inert_unless_switched_on(monkeypatch):
    for s in ct.SPORTS:
        assert ct.live(s) is None and ct.side_chance(s, "*", 0.7) is None
    _on(monkeypatch)
    assert ct.live("nba")
    assert ct.live("cs2") is None and ct.live("soccer") is None and ct.live("nfl") is None and ct.live("dota") is None
    assert ct.live("tennis") is None                                  # v3: failed on member-visible rows
    assert ct.live("lol") is None
    monkeypatch.setenv("CAL_TIER_1220", "0")
    assert ct.live("nba") is None


def test_per_sport_rollback_and_owner_override(monkeypatch):
    _on(monkeypatch, CAL_TIER_1220_NBA="0", CAL_TIER_1220_OWNER_ON="tennis")
    assert ct.live("nba") is None and ct.live("tennis")
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="cs2, soccer, Tennis, nfl, dota, lol")
    assert ct.live("cs2") and ct.live("soccer") and ct.live("tennis")
    assert ct.live("nfl") is None and ct.live("dota") is None          # not in OWNER_OK: never served by name
    assert ct.live("lol") is None                                     # insufficient: no tables to serve, ever
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="cs2", CAL_TIER_1220_CS2="0")
    assert ct.live("cs2") is None


# ------------------------------------------------------------------------------------------------------------ the map
@pytest.mark.parametrize("sport", ["nba", "tennis", "cs2", "soccer"])
def test_monotone_never_flips_and_reads_both_sides(monkeypatch, sport):
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="cs2,soccer,tennis")
    b = ct.live(sport)
    assert b["keys"]
    for key in b["keys"]:                                             # every tested key: its own table or the pooled one
        prev = 0.5
        for i in range(0, 501):
            q = 0.5 + i / 1000
            c = ct.side_chance(sport, key, q, block=b)
            assert c is not None and 0.5 <= c <= 0.99 and c >= prev - 1e-12
            prev = c
            assert ct.side_chance(sport, key, 1 - q, block=b) == pytest.approx(1 - c, abs=1e-6)   # the other side's reading


def test_untested_keys_and_bad_input_keep_their_chance(monkeypatch):
    _on(monkeypatch)
    assert ct.side_chance("nba", "pra|full_game", 0.7) is None
    assert ct.side_chance("nba", "points|first_half", 0.7) is None
    for p in (None, float("nan"), 1.2, -0.1, True):
        assert ct.side_chance("nba", "points|full_game", p) is None
    assert ct.adjust_three("nba", "points|full_game", 0, 0, 1) is None


def test_adjust_three_keeps_push_and_side(monkeypatch):
    _on(monkeypatch)
    for po, pu, pp in ((0.6, 0.35, 0.05), (0.2, 0.78, 0.02), (0.7, 0.3, 0.0)):
        o, u, p = ct.adjust_three("nba", "rebounds|full_game", po, pu, pp)
        assert p == pp and o + u + p == pytest.approx(1.0) and (o >= u) == (po >= pu)


def test_fit_table_is_monotone_floored_and_merges_thin_bins():
    import random
    rnd = random.Random(1)
    q = [0.5 + rnd.random() * 0.45 for _ in range(3000)]
    y = [1 if rnd.random() < 0.5 + (a - 0.5) * 0.3 else 0 for a in q]
    t = ct.fit_table(q, y, "cs2")
    assert ct._table_ok(t) and t["n"] == 3000
    assert all(v >= 0.5 for v in t["y"]) and t["y"][-1] < 0.75       # overconfident input -> shrunk
    t2 = ct.fit_table([0.9] * 10 + [0.55] * 100, [1] * 10 + [0] * 100, "nba")
    assert len(t2["x"]) == 1                                          # 10 rows cannot keep their own bin
    assert ct._pav([0.6, 0.5, 0.7], [1, 1, 1]) == [0.55, 0.55, 0.7]


# ------------------------------------------------------------------------------------------------------------ CS2 hook
def _row(p=0.66, prop="hs", grade="B+", units=1.0, side="Less", scope="12"):
    return {"side": side, "p": p, "grade": grade, "units": units, "prop": prop, "scope": scope, "model_grade": grade,
            "reason": f"Model {p:.1%} on Under", "confidence": "medium"}


def test_cs2_board_rows_unchanged_while_the_cs2_test_failed(monkeypatch):
    import esports_cal
    rows = [_row(), _row(0.58, "kills", "B", 0.5)]
    keep = json.dumps(rows, sort_keys=True)
    assert esports_cal.cs2_rows(rows) is rows                          # flag unset
    _on(monkeypatch)
    assert esports_cal.cs2_rows(rows) is rows                          # on, CS2 failed: not served
    monkeypatch.setenv("CAL_TIER_1220", "0")
    assert esports_cal.cs2_rows(rows) is rows and json.dumps(rows, sort_keys=True) == keep


def test_cs2_owner_override_calibrates_without_raising_a_stake(monkeypatch):
    import esports_cal
    import grader
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="cs2")
    rows = [_row(), _row(0.72, "kills", "A-", 1.5, "More", "12"), _row(0.56, "hs", "B-", 0.5)]
    out = esports_cal.cs2_rows(rows)
    for raw, x in zip(rows, out):
        assert x["p"] <= raw["p"] and x["p_raw"] == raw["p"] and x["cal_v"].startswith("cal-tier-1220:")
        assert x["units"] <= raw["units"] and x["side"] == raw["side"]
        g = grader.grade_from_p(x["p"])
        assert x["grade"] in (g, "LEAN")
        assert f"{x['p']:.1%}" in x["reason"]


def test_cs2_record_maps_rows_logged_after_the_layer_went_live(monkeypatch, tmp_path):
    import esports_cal
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="cs2")
    doc = esports_cal.mark_live(tmp_path, now=__import__("datetime").datetime(2026, 12, 21, tzinfo=__import__("datetime").timezone.utc))
    e = doc["tags"][-1]
    assert e["kind"] == "cal-tier" and e["cs2"]["tables"]
    ex = {"rows": [{"p": 0.7, "prop": "hs", "scope": "12", "logged": "2026-12-20T10:00:00+00:00"},
                   {"p": 0.7, "prop": "hs", "scope": "12", "logged": "2026-12-22T10:00:00+00:00"},
                   {"p": 0.3, "prop": "kills", "scope": "12", "logged": "2026-12-22T10:00:00+00:00"}], "pushes": []}
    out = esports_cal.forward_export(ex, doc)
    assert out["rows"][0] == ex["rows"][0]                            # logged before: as logged
    assert out["rows"][1]["p"] < 0.7 and out["rows"][1]["p_raw"] == 0.7
    assert out["rows"][2]["p"] > 0.3                                  # an Under-leaning row moves toward 50% from below


# ------------------------------------------------------------------------------------------------------------ tennis / soccer hook
def _f(p=0.72, stat="games_won", scope="set1", sport="tennis", side="under", grade="A", **k):
    from offer_contracts import expansion_reliability as rel
    po = p if side == "over" else 1 - p
    return {"id": "x", "sport": sport, "stat": stat, "scope": scope, "line": 4.5, "side": side, "platform": "prizepicks", "p_over": po,
            "p_under": 1 - po, "p_push": 0.0, "p_side": p, "projection": 3.5, "range80": [3, 7], "sample": 9, "grade": grade,
            "units": 0.0, "model_version": rel.COUNT, **k}


def test_expansion_hook_off_failed_or_untested_is_the_same_object(monkeypatch):
    from offer_contracts import expansion_cal_tier as ect
    f = _f()
    assert ect.correct(f, lambda p: "B", "standard") is f             # flag unset
    _on(monkeypatch)
    assert ect.correct(f, lambda p: "B", "standard") is f             # on, tennis failed (v3): not served
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="tennis")
    for g, v in ((_f(sport="soccer", stat="saves", scope="full_game"), "standard"),          # soccer failed
                 (_f(), "goblin"), (_f(), "alternate"),                                       # not a standard line
                 (_f(stat="aces", scope="full_game"), "standard"),                            # a stat the test never saw
                 (_f(letter_basis="chance_payout_unknown"), "standard")):
        assert ect.correct(g, lambda p: "B", v) is g
    monkeypatch.setenv("CAL_TIER_1220_TENNIS", "0")
    assert ect.correct(f, lambda p: "B", "standard") is f


def test_expansion_hook_shows_the_tier_chance_and_never_raises_a_letter(monkeypatch):
    from offer_contracts import expansion_cal_tier as ect
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="tennis")
    f = _f()
    keep = copy.deepcopy(f)
    g = ect.correct(f, lambda p: "A+", None)
    assert f == keep and g is not f and g["ct"].startswith("cal-tier-1220:") and g["ct_raw_p_side"] == 0.72
    assert g["side"] == "under" and 0.5 <= g["p_side"] < 0.72 and g["p_over"] + g["p_under"] == pytest.approx(1)
    assert g["grade"] == "A"                                           # the rule says A+, the stored letter caps it
    assert ect.correct(f, lambda p: "B", "standard")["grade"] == "B"
    assert ect.correct(_f(grade="Lean"), lambda p: "A")["grade"] == "Lean"
    assert ect.correct(g, lambda p: "B") is g                          # never twice


def test_expansion_hook_reads_the_member_line_type(monkeypatch):
    # workspace_expansion passes line_type_of(o): Underdog's ordinary two-way line arrives as variant 'balanced' and is a standard
    # line (the fit's population); its goblins / demons and a PrizePicks goblin are not
    import workspace_expansion as we
    from offer_contracts import expansion_cal_tier as ect
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="tennis")
    f = _f()
    for o, served in (({"platform": "underdog", "variant": "balanced"}, True), ({"platform": "prizepicks", "variant": "standard"}, True),
                      ({"platform": "prizepicks"}, True), ({"platform": "prizepicks", "variant": "goblin"}, False),
                      ({"platform": "underdog", "variant": "demon"}, False)):
        assert (ect.correct(f, lambda p: "B", we.line_type_of(o)) is not f) == served, o


def test_expansion_forecast_path_rollback_is_byte_identical(monkeypatch):
    from offer_contracts import expansion_cal_tier as ect, expansion_px as px
    cases = [_f(p, st, sc, side=s) for p in (0.55, 0.62, 0.7, 0.85) for st, sc in (("games_won", "set1"), ("sets_won", "full_game"))
             for s in ("over", "under")]
    unset = [json.dumps(ect.correct(px.correct(c, lambda p: "B"), lambda p: "B", "standard"), sort_keys=True) for c in cases]
    _on(monkeypatch)
    assert [json.dumps(ect.correct(px.correct(c, lambda p: "B"), lambda p: "B", "standard"), sort_keys=True) for c in cases] == unset
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="tennis")
    on = [json.dumps(ect.correct(px.correct(c, lambda p: "B"), lambda p: "B", "standard"), sort_keys=True) for c in cases]
    monkeypatch.setenv("CAL_TIER_1220", "0")
    off = [json.dumps(ect.correct(px.correct(c, lambda p: "B"), lambda p: "B", "standard"), sort_keys=True) for c in cases]
    assert off == unset and on != unset
    raw = [json.dumps(px.correct(c, lambda p: "B"), sort_keys=True) for c in cases]
    assert off == raw                                                  # off = exactly the px-1 path as before


RAISING = {"verdict": "pass", "keys": None, "tables": {"*": {"x": [0.6, 0.7, 0.8], "y": [0.66, 0.76, 0.88], "n": 900}}}


def test_the_map_never_creates_a_reliability_hold(monkeypatch):
    # review 2026-12-20 MAJOR 2: the shown copy goes through reliability.member_copy (workspace_expansion._record), whose hold
    # reads its p_side - a map that lifts an Underdog sets_played Under from 64.3% over 65% must not withhold it
    from offer_contracts import expansion_cal_tier as ect, expansion_reliability as rel
    _on(monkeypatch)
    monkeypatch.setattr(ect.cal_tier, "live", lambda sport, obj=None: RAISING)
    f = _f(0.643, "sets_played", "full_game", platform="underdog", grade="B")
    assert not rel.applies(f) and ct.side_chance("tennis", "x", 0.643, block=RAISING) >= rel.UPPER
    g = ect.correct(f, lambda p: "B", "balanced")
    assert g is f and not rel.protected(rel.member_copy(g))
    # the same row on PrizePicks (not a failed group) is mapped as usual
    h = _f(0.643, "sets_played", "full_game", platform="prizepicks", grade="B")
    assert ect.correct(h, lambda p: "B", "standard") is not h
    # a one-sided line whose graded side is under 50%: lifting 1 - p over the extreme band would withhold the missing side
    k = _f(0.2, "games_won", "set1", side="under", grade=None)
    assert rel.inverse(k) is None and 1 - ct.side_chance("tennis", "x", 0.2, block=RAISING) >= rel.EXTREME
    assert ect.correct(k, lambda p: "B", "standard") is k
    # an extreme raw chance is held upstream and never mapped
    e = _f(0.9, grade="A+")
    assert rel.applies(e) and ect.correct(e, lambda p: "B", "standard") is e


def test_record_path_with_the_owner_switch_keeps_holds_raw(monkeypatch):
    # the full member path (px-1 -> cal-tier -> member_copy) over a grid: a row is withheld exactly when the px-1-only path withholds it
    from offer_contracts import expansion_cal_tier as ect, expansion_px as px, expansion_reliability as rel
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="tennis")
    for plat in ("underdog", "prizepicks"):
        for st, sc in (("sets_played", "full_game"), ("games_won", "set1"), ("games_played", "full_game"), ("tie_breakers_played", "full_game")):
            for i in range(50, 99):
                for s in ("over", "under"):
                    f = _f(i / 100, st, sc, side=s, platform=plat, grade="B")
                    base = px.correct(f, lambda p: "B")
                    shown = ect.correct(base, lambda p: "B", "balanced" if plat == "underdog" else "standard")
                    assert rel.protected(rel.member_copy(shown)) == rel.protected(rel.member_copy(base))
                    assert rel.inverse(shown) == rel.inverse(base)


def test_700_concurrent_reads_never_reread_the_artifact(monkeypatch):
    # every board / card / record request reads ct.live(); once loaded, 700 concurrent readers parse the file 0 more times
    from concurrent.futures import ThreadPoolExecutor
    _on(monkeypatch, CAL_TIER_1220_OWNER_ON="cs2")
    assert ct.live("nba") and ct.live("cs2")                          # warm
    calls = []
    real = ct.validate
    monkeypatch.setattr(ct, "validate", lambda obj: calls.append(1) or real(obj))

    def one(i):
        sport = ("nba", "cs2")[i % 2]
        b = ct.live(sport)
        return ct.side_chance(sport, b["keys"][0], 0.5 + (i % 40) / 100, block=b)

    with ThreadPoolExecutor(max_workers=64) as ex:
        out = list(ex.map(one, range(700)))
    assert len(out) == 700 and all(x is not None and 0.5 <= x <= 0.99 for x in out)
    assert calls == []


def test_server_turns_the_layer_on_by_default():
    import server
    env = {}
    server.apply_default_flags(env)
    assert env.get("CAL_TIER_1220") == "1"
    env = {"CAL_TIER_1220": "0"}
    server.apply_default_flags(env)
    assert env["CAL_TIER_1220"] == "0"


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
