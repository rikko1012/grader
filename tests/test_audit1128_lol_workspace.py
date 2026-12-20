"""Audit 2026-11-28 (LoL area): member pick tracking on merged player identities and the per-player-market record (pm-1),
over the real workspace HTTP path (tests/test_workspace_all_sports.py fixture)."""
import json

from tests.test_workspace_all_sports import check, env, fresh, get, lol_legs, problems  # noqa: F401 - env is a fixture


def _harky(env):
    return next(x for x in env.lol.rows if x["player"] == "Harky" and x["platform"] == "underdog")


def test_a_pick_on_a_merged_player_identity_is_still_trackable(env):
    # the forecast writer saves pid = store.canonical_id(link pid); the board's link still carries the raw (merged) id
    r, legs = lol_legs(env)
    row = _harky(env)
    raw = row["link"]["pid"]
    env.lol.con.execute("INSERT INTO meta(k, v) VALUES(?, ?)", (f"merged:{raw}", json.dumps("lol:player:canon")))
    env.lol.con.execute("UPDATE lol_forecasts SET pid = 'lol:player:canon' WHERE id = ?", (row["forecast"]["id"],))
    env.lol.con.commit()
    env.lol.write()
    fresh()
    assert "forecast_mismatch" not in problems(check(env, legs)[1], legs[0])


def test_a_forecast_of_another_player_is_still_refused(env):
    r, legs = lol_legs(env)
    env.lol.con.execute("UPDATE lol_forecasts SET pid = 'lol:player:someone-else' WHERE id = ?", (_harky(env)["forecast"]["id"],))
    env.lol.con.commit()
    assert "forecast_mismatch" in problems(check(env, legs)[1], legs[0])


def _with_pm_block(env):
    path = env.lol.dir / "learning.json"
    doc = json.loads(path.read_text())
    m = {"n": 40, "series": 40, "side_hit_rate": 0.525, "side_wins": 21, "mean_p_side": 0.6, "mean_displayed_p_side": 0.59, "calibration": []}
    doc["player_market_record"] = {"version": "pm-1", "settled_by_status": {"graded": 40, "push": 2, "void": 1},
                                   "metrics": {"all": m, "stat kills": dict(m, n=30, side_wins=16), "grade B": dict(m, n=10, side_wins=5)},
                                   "side_hit_95ci": {"side_hit": {"mean": 0.525, "lo95": 0.4, "hi95": 0.65}}, "calendar": None}
    path.write_text(json.dumps(doc))
    fresh()


def test_member_record_per_player_market_is_on_by_default(env, monkeypatch):
    """unpark-1220 (owner: "No more shadow tests"): pm-1 is the live record with no env set."""
    _with_pm_block(env)
    monkeypatch.delenv("LOL_RECORD_PER_PROP", raising=False)
    t = get(env, "results?sport=lol")[1]
    assert t["totals"]["picks"] == 40 and t["totals"]["wins"] == 21 and "One result per player, stat and maps" in t["rule"]


def test_member_record_without_a_pm_block_reads_the_line_cohort_by_default(env, monkeypatch):
    """A learning.json saved before pm-1 existed: the default-on rule falls back to the line cohort, never an empty record."""
    monkeypatch.delenv("LOL_RECORD_PER_PROP", raising=False)
    fresh()
    t = get(env, "results?sport=lol")[1]
    assert t["totals"]["picks"] == 120 and t["rule"].startswith("One result per platform, market and line")


def test_member_record_counts_one_result_per_player_market(env, monkeypatch):
    _with_pm_block(env)
    monkeypatch.setenv("LOL_RECORD_PER_PROP", "1")
    t = get(env, "results?sport=lol")[1]
    assert t["totals"]["picks"] == 40 and t["totals"]["wins"] == 21 and t["totals"]["pushes"] == 2 and t["totals"]["void"] == 1
    assert t["totals"]["ci"] == [0.4, 0.65]
    assert "One result per player, stat and maps" in t["rule"]
    assert [g["name"] for g in t["groups"]["stat"]] == ["Kills"]


def test_member_record_rollback_switch_reads_the_line_cohort(env, monkeypatch):
    _with_pm_block(env)
    for off in ("0", "false", "off"):
        monkeypatch.setenv("LOL_RECORD_PER_PROP", off)
        fresh()
        t = get(env, "results?sport=lol")[1]
        assert t["totals"]["picks"] == 120 and t["rule"].startswith("One result per platform, market and line"), off
