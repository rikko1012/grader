"""Candidate c1 (slip_rank_c1.py, research/autobuild_c1_2026_11_30/PREREG_C1.md): a monotone research rank, SHADOW ONLY. These tests pin
its frozen definition (monotone in the stated chance; the live rule's own value with no bands; nothing for CS2 / LoL) and that the
default-off log flag writes rank_p_c1 beside an unchanged live rank_p. The live rank is untouched."""
import json

import slip_quality as sq
import slip_rank_c1 as c1

# the production NBA bands of 2026-11-30 (scout read, wins-losses per stated-chance band)
NBA = {"k": sq.PRIOR_K, "sport_bands": {"nba": [
    {"lo": 0.50, "hi": 0.55, "name": "50-55%", "n": 1748 + 1676, "observed": 1748 / (1748 + 1676), "printed": None},
    {"lo": 0.55, "hi": 0.60, "name": "55-60%", "n": 1450 + 1247, "observed": 1450 / (1450 + 1247), "printed": None},
    {"lo": 0.60, "hi": 0.65, "name": "60-65%", "n": 793 + 545, "observed": 793 / (793 + 545), "printed": None},
    {"lo": 0.65, "hi": 1.0001, "name": "65%+", "n": 669 + 471, "observed": 669 / (669 + 471), "printed": None}]}}


def live(p, table=NBA, sport="nba"):
    return sq.ranked_chance(sport, "assists", "over", p, 0.0, True, table)[0]


def test_live_rank_is_a_step_function_that_inverts_at_65():
    """The finding c1 answers: with these bands a 0.650 leg ranks below a 0.649 leg."""
    assert live(0.650) < live(0.649)
    assert live(0.603) - live(0.595) > 0.04


def test_c1_is_monotone_in_the_stated_chance():
    ps = [0.50 + i / 1000 for i in range(0, 451)]
    r = [c1.rank_p("nba", p, 0.0, NBA) for p in ps]
    assert all(b >= a - 1e-12 for a, b in zip(r, r[1:]))
    assert c1.rank_p("nba", 0.650, 0.0, NBA) >= c1.rank_p("nba", 0.649, 0.0, NBA)


def test_c1_equals_the_live_rule_without_bands_and_skips_other_sports():
    for p in (0.52, 0.6, 0.71, 0.9):
        assert abs(c1.rank_p("nba", p, 0.0, {}) - live(p, {})) < 1e-12
        assert abs(c1.rank_p("nfl", p, 0.0, None) - live(p, None, "nfl")) < 1e-12
    assert c1.rank_p("cs2", 0.6, 0.0, NBA) is None and c1.rank_p("lol", 0.6, 0.0, NBA) is None
    assert c1.rank_p("nba", None, 0.0, NBA) is None and c1.rank_p("nba", True, 0.0, NBA) is None


def test_c1_pools_adjacent_violators_and_keeps_the_push_factor():
    ks = c1.knots("nba", NBA)
    assert len(ks) == 4 and all(b[1] >= a[1] for a, b in zip(ks, ks[1:]))
    bad = {"k": 150, "sport_bands": {"nba": [dict(NBA["sport_bands"]["nba"][2]), dict(NBA["sport_bands"]["nba"][3], observed=0.50)]}}
    kb = c1.knots("nba", bad)                        # 65%+ won far less than 60-65%: the two bands are pooled to one value
    assert kb[0][1] == kb[1][1] and abs(c1.rank_p("nba", 0.70, 0.0, bad) - c1.rank_p("nba", 0.62, 0.0, bad)) < 1e-12
    tab = {"k": sq.PRIOR_K, "sport_bands": {"tennis": NBA["sport_bands"]["nba"]}}
    assert abs(c1.rank_p("tennis", 0.6, 0.1, tab) - 0.9 * c1.rank_p("tennis", 0.6, 0.0, tab)) < 1e-12


def test_log_flag_is_off_by_default_and_writes_c1_beside_the_unchanged_live_rank(tmp_path, monkeypatch):
    import autobuild_log
    import workspace_api
    monkeypatch.setattr(workspace_api, "data_dir", lambda: tmp_path)
    monkeypatch.delenv("AUTOBUILD_LOG", raising=False)
    leg = {"key": "prizepicks|c1test|over", "sport": "nba", "book": "prizepicks", "row_id": "c1test", "side": "over", "line": 5.5,
           "line_type": "standard", "player": "A", "team": "T", "stat": "assists", "period": "full_game", "event": "e1", "start": None,
           "p": 0.65, "p_push": 0.0, "rank_p": live(0.65), "grade": "A", "model_version": "m"}
    slip = {"platform": "prizepicks", "entry_type": "power", "legs": [leg, dict(leg, key="prizepicks|c1test2|over", row_id="c1test2", event="e2", p=0.649,
                                                                              rank_p=live(0.649))], "all_hit": 0.3, "same_match": False}
    o = {"platform": "prizepicks", "entry_type": "power", "count": 1, "size": 2, "sports": ("nba",), "mix": "any", "same_match": False,
         "no_repeat": False, "lines": "all", "side": "any", "awp_hs": "out", "exclude": ()}
    from datetime import datetime, timezone
    monkeypatch.delenv("AUTOBUILD_RANK_C1_LOG", raising=False)
    workspace_api._log_generated(None, o, [slip], datetime.now(timezone.utc), "generate", NBA)
    lines = [json.loads(x) for x in (tmp_path / autobuild_log.NAME).read_text().splitlines()]
    assert lines and all("rank_p_c1" not in l for l in lines[-1]["legs"])
    monkeypatch.setenv("AUTOBUILD_RANK_C1_LOG", "1")
    slip2 = dict(slip, legs=[dict(l, key=l["key"] + "b") for l in slip["legs"]])
    workspace_api._log_generated(None, o, [slip2], datetime.now(timezone.utc), "generate", NBA)
    last = [json.loads(x) for x in (tmp_path / autobuild_log.NAME).read_text().splitlines()][-1]
    assert [l["rank_p"] for l in last["legs"]] == [round(live(0.65), 4), round(live(0.649), 4)]          # live rank unchanged
    assert [l["rank_p_c1"] for l in last["legs"]] == [round(c1.rank_p("nba", 0.65, 0.0, NBA), 4), round(c1.rank_p("nba", 0.649, 0.0, NBA), 4)]
    assert slip2["legs"][0].get("rank_p_c1") is None                                                    # the built slip is never touched
