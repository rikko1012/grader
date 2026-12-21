"""auto-tune-1221 (gradecore/autotune.py): the daily self-refit is bounded, monotone, never flips a side, fits Over and Under
apart, needs no sample minimum, reverts itself when the next results score worse, and is inert when switched off."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at
from gradecore import cal_tier as ct

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
DENSE = [0.5 + i / 1000 for i in range(0, 500)]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_NBA", "AUTO_TUNE_MAX_STEP"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path))
    at.reset_cache()
    yield
    at.reset_cache()


def rows_for(n=4000, seed=1, now=NOW, under_slope=0.3, over_slope=0.9, keys=("pts|full_game", "reb|full_game"), days=59):
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        p = rnd.uniform(0.5, 0.85)
        side = rnd.choice(("over", "under"))
        true = 0.5 + (p - 0.5) * (under_slope if side == "under" else over_slope)
        out.append({"key": rnd.choice(keys), "side": side, "p": p, "y": int(rnd.random() < true),
                    "t": (now - timedelta(days=rnd.uniform(0, days))).isoformat(), "ev": f"s{seed}-g{i // 3}"})
    return out


def served(tables, key, side, q):
    """The map's shown chance (the pooled map for a market without its own table: a property check of the fitted maps)."""
    return at.side_chance(None, key, side, q, {"tables": tables}, pooled=True)


def test_fit_is_monotone_clamped_and_moves_each_shown_chance_at_most_max_step():
    for prev in ({}, at.seed_tables({"pts|full_game"}, lambda k, s, q: min(0.99, 0.5 + 1.6 * (q - 0.5))),
                 at.seed_tables({"pts|full_game"}, lambda k, s, q: 0.5 + 0.1 * (q - 0.5))):
        for step in (0.02, 0.05):
            tables = at.fit_tables(at.clean_rows(rows_for()), "2026-12-21", prev, step=step)
            for g, t in tables.items():
                assert ct._table_ok(t) and t["x"] == list(at.GRID)
                assert all(a <= b for a, b in zip(t["y"], t["y"][1:])) and at.FLOOR <= t["y"][0] and t["y"][-1] <= at.CEIL
            for key in ("pts|full_game", "reb|full_game", "ast|full_game"):
                for side in ("over", "under"):
                    before = [served(prev, key, side, q) if prev else q for q in DENSE]
                    after = [served(tables, key, side, q) for q in DENSE]
                    assert all(a <= b + 1e-9 for a, b in zip(after, after[1:]))            # monotone in q
                    assert all(0.5 <= a <= 0.99 for a in after)
                    assert max(abs(a - b) for a, b in zip(after, before)) <= step + 1e-6   # bounded per day


def test_side_never_flips_on_either_side():
    tables = at.fit_tables(at.clean_rows(rows_for(under_slope=-0.5)), "2026-12-21", {})
    for q in DENSE:
        for side in ("over", "under"):
            assert served(tables, "pts|full_game", side, q) >= 0.5
            assert served(tables, "pts|full_game", side, 1 - q) <= 0.5
    for po in (0.3, 0.5, 0.7):
        three = at.adjust_three(None, "pts|full_game", po * 0.9, (1 - po) * 0.9, 0.1, block={"tables": tables})
        assert three[2] == 0.1 and three[0] + three[1] == pytest.approx(0.9)
        assert (three[0] >= three[1]) == (po >= 0.5)


def test_over_and_under_are_fitted_apart_and_the_overconfident_side_shrinks():
    rows = at.clean_rows(rows_for(n=8000, under_slope=0.2, over_slope=1.0))
    tables = at.fit_tables(rows, "2026-12-21", {}, step=0.05)
    assert served(tables, "pts|full_game", "under", 0.7) < 0.7 - 0.03      # Unders won less than stated: toward 50%
    assert abs(served(tables, "pts|full_game", "over", 0.7) - 0.7) < 0.03  # Overs were right: about where they were


def test_a_thin_market_leans_on_the_leave_market_out_pool_and_an_unseen_market_has_no_table():
    rows = at.clean_rows(rows_for(n=6000, keys=("pts|full_game",)))
    rows.append({"key": "blocks|full_game", "side": "over", "p": 0.8, "y": 0, "t": NOW.isoformat(), "ev": "b1", "cls": "std"})
    tables = at.fit_tables(rows, "2026-12-21", {})
    assert "blocks|full_game|over" in tables                               # every market with own rows gets its own map
    for q in DENSE:
        assert abs(served(tables, "blocks|full_game", "over", q) - served(tables, "*", "over", q)) < 0.01
    # review 2 (A): a market with no own rows is never served from the pooled map (the layer before auto-tune answers)
    assert "ast|full_game|over" not in tables
    assert at.side_chance(None, "ast|full_game", "over", 0.7, {"tables": tables}) is None


def _version(d, sport, name):
    return json.loads(at.version_path(d, name).read_text(encoding="utf-8"))


def test_daily_writes_a_version_and_the_judge_keeps_or_reverts(tmp_path):
    rows = rows_for(under_slope=0.2)
    r1 = at.daily("nba", rows, d=tmp_path, now=NOW)
    assert r1["event"] == "fit" and r1["live"] == "auto-nba-2026-12-21" and r1["prev"] is None
    assert at._pointer(tmp_path)["nba"] == "auto-nba-2026-12-21"
    assert at.daily("nba", rows, d=tmp_path, now=NOW)["ran"] is False       # once per game-day
    # day 2: nothing settled after the data cut -> keep, no new version
    r2 = at.daily("nba", rows, d=tmp_path, now=NOW + timedelta(days=1))
    assert r2["event"] == "skip" and r2["judge"]["verdict"] == "no_rows" and at._pointer(tmp_path)["nba"] == r1["live"]
    # day 3: new results that the new map scores worse on (Unders that all won) -> automatic revert, no new version that day
    bad = [{"key": "pts|full_game", "side": "under", "p": 0.8, "y": 1,                # 50 matches
            "t": (NOW + timedelta(days=2) - timedelta(minutes=i + 1)).isoformat(), "ev": f"bad{i}"} for i in range(50)]
    r3 = at.daily("nba", rows + bad, d=tmp_path, now=NOW + timedelta(days=2))
    assert r3["event"] == "revert" and r3["judge"]["verdict"] == "worse" and r3["reverted"] == r1["live"]
    assert at._pointer(tmp_path)["nba"] is None                            # back to the layer that served before
    assert not at.version_path(tmp_path, "auto-nba-2026-12-23").exists()
    log = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["event"] for x in log] == ["fit", "skip", "revert"]
    assert log[0]["sides"]["under"]["before"]["stated"] > log[0]["sides"]["under"]["after"]["stated"]
    # day 4: refits again from the seed
    r4 = at.daily("nba", rows + bad, d=tmp_path, now=NOW + timedelta(days=3))
    assert r4["event"] == "fit" and r4["prev"] is None


def test_judge_keeps_a_version_that_scores_better(tmp_path):
    rows = rows_for(n=6000, under_slope=0.1)
    r1 = at.daily("nba", rows, d=tmp_path, now=NOW)
    later = NOW + timedelta(days=1, hours=1)
    more = rows_for(n=1500, seed=7, now=later, under_slope=0.1, days=0.5)
    r2 = at.daily("nba", rows + more, d=tmp_path, now=NOW + timedelta(days=1))
    assert r2["judge"]["verdict"] == "keep" and r2["event"] == "fit" and r2["prev"] == r1["live"]
    assert _version(tmp_path, "nba", r2["live"])["prev_tables"] == _version(tmp_path, "nba", r1["live"])["tables"]


def test_first_version_steps_from_todays_shown_layer(tmp_path):
    seed = lambda key, side, q: 0.5 + 0.5 * (q - 0.5)                        # noqa: E731 - today's layer halves the edge
    r = at.daily("nba", rows_for(over_slope=0.5, under_slope=0.5), d=tmp_path, now=NOW, seed=seed)
    doc = _version(tmp_path, "nba", r["live"])
    for q in DENSE:
        assert abs(served(doc["tables"], "pts|full_game", "over", q) - seed(None, "over", q)) <= 0.02 + 0.003


def test_switches_are_inert_and_files_are_read_once_per_cycle(monkeypatch, tmp_path):
    at.daily("nba", rows_for(), d=tmp_path, now=NOW)
    assert at.live("nba") is None                                          # AUTO_TUNE unset
    monkeypatch.setenv("AUTO_TUNE", "1")
    at.reset_cache()
    block = at.live("nba")
    assert block and at.tag(block).startswith("auto-nba-2026-12-21:")
    monkeypatch.setenv("AUTO_TUNE_NBA", "0")
    assert at.live("nba") is None
    monkeypatch.delenv("AUTO_TUNE_NBA")
    reads = at._cache["reads"]
    out = [at.side_chance("nba", "pts|full_game", "over", 0.5 + (i % 40) / 100) for i in range(700)]
    assert all(0.5 <= x <= 0.99 for x in out) and at._cache["reads"] == reads    # 700 lookups, no file read
    monkeypatch.setenv("AUTO_TUNE", "0")
    assert at.live("nba") is None


def test_corrupt_or_missing_files_never_raise_and_serve_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTO_TUNE", "1")
    (tmp_path / "current.json").write_text("{not json", encoding="utf-8")
    at.reset_cache()
    assert at.live("nba") is None
    r = at.daily("nba", rows_for(), d=tmp_path, now=NOW)
    p = at.version_path(tmp_path, r["live"])
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["tables"]["*|over"]["y"][0] = 0.9                                  # tampered: sha and monotone checks fail
    p.write_text(json.dumps(doc), encoding="utf-8")
    at.reset_cache()
    assert at.live("nba") is None and at.side_chance("nba", "pts|full_game", "over", 0.7) is None


def test_remote_copy_keeps_the_last_good_one(monkeypatch, tmp_path):
    src = tmp_path / "src"
    r = at.daily("soccer", rows_for(keys=("saves|full_game",)), d=src, now=NOW)
    assert at.served_blocks(("soccer", "tennis"), d=src) == {}             # AUTO_TUNE off: nothing handed over
    monkeypatch.setenv("AUTO_TUNE", "1")
    blocks = at.served_blocks(("soccer", "tennis"), d=src)
    assert list(blocks) == ["soccer"] and "diag" not in blocks["soccer"]
    assert at.write_remote(blocks) == ["soccer"]
    assert at.tag(at.live("soccer")).startswith(r["live"])
    mt = (tmp_path / "remote.json").stat().st_mtime_ns
    assert at.write_remote(blocks) == ["soccer"] and (tmp_path / "remote.json").stat().st_mtime_ns == mt   # unchanged: no write
    assert at.write_remote(None) is None                                   # a failed read writes nothing
    assert at.live("soccer") is not None
    at.write_remote({"soccer": dict(blocks["soccer"], sha="bad")})          # an invalid answer never serves
    assert at.live("soccer") is None


def test_status_lists_versions_balance_and_log(tmp_path, monkeypatch):
    at.daily("nba", rows_for(), d=tmp_path, now=NOW)
    s = at.status(d=tmp_path)
    v = s["live"]["nba"]
    assert v["version"] == "auto-nba-2026-12-21" and set(v["sides"]) == {"over", "under"}
    assert set(v["tables"]) == {"*|over", "*|under"} and len(v["tables"]["*|over"]["after"]) == len(at.GRID)
    assert s["log"][-1]["event"] == "fit" and s["flag"]["on"] is False
    json.dumps(s)
