"""auto-tune-1221 adversarial review: no noise reverts (paired hysteresis, no back-to-back revert), an unreadable parent keeps
the live version, a future-dated row cannot freeze the judge, the data cut is parsed (mixed formats), a disastrous day moves
no shown chance more than the step and flips no side, the first version seeds every market the old layer serves, and the web
copy of the soccer / tennis versions drops a sport only when the sports service says so."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from gradecore import autotune as at

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
DENSE = [0.5 + i / 1000 for i in range(0, 500)]


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for k in ("AUTO_TUNE", "AUTO_TUNE_NBA", "AUTO_TUNE_SOCCER", "AUTO_TUNE_TENNIS", "AUTO_TUNE_MAX_STEP"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AUTO_TUNE_DIR", str(tmp_path))
    at.reset_cache()
    yield
    at.reset_cache()


def _day_rows(rnd, now, n, true=lambda p: p, key="pts|full_game"):
    out = []
    for _ in range(n):
        p = rnd.uniform(0.5, 0.8)
        out.append({"key": key, "side": rnd.choice(("over", "under")), "p": p, "y": int(rnd.random() < true(p)),
                    "t": (now - timedelta(hours=rnd.uniform(1, 20))).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "ev": f"m{rnd.randrange(10 ** 12)}"})
    return out


@pytest.mark.parametrize("per_day", [10, 50, 300])
def test_calibrated_results_do_not_flap(tmp_path, per_day):
    # perfectly calibrated rows: the bare "any gap -> revert" rule reverted ~29 of 60 days; the paired rule must not
    rnd = random.Random(7)
    rows, events = [], []
    for day in range(60):
        now = NOW - timedelta(days=60 - day)
        rows += _day_rows(rnd, now, per_day)
        events.append(at.daily("nba", rows, d=tmp_path, now=now)["event"])
    assert events.count("revert") <= 4, events
    assert all(a != "revert" or b != "revert" for a, b in zip(events, events[1:]))   # never two reverts in a row


def test_a_clearly_worse_version_is_still_reverted_and_never_twice_in_a_row(tmp_path):
    rnd = random.Random(3)
    rows = _day_rows(rnd, NOW - timedelta(days=2), 400)
    assert at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=2))["event"] == "fit"
    v1 = at._pointer(tmp_path)["nba"]
    rows += _day_rows(rnd, NOW - timedelta(days=1), 400, true=lambda p: min(1.0, p + 0.25))   # v2 grows more confident
    r2 = at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    assert r2["event"] == "fit"
    v2 = at._pointer(tmp_path)["nba"]
    # tamper nothing: make the next day's results disastrous for any confident map (every favoured side loses)
    bad = _day_rows(rnd, NOW, 600, true=lambda p: 0.0)
    r3 = at.daily("nba", rows + bad, d=tmp_path, now=NOW)
    assert r3["event"] == "revert" and r3["reverted"] == v2 and at._pointer(tmp_path)["nba"] == v1
    assert r3["judge"]["z"] is None or r3["judge"]["z"] > at.REVERT_Z
    # the next day is just as bad for v1, but no back-to-back revert: v1 refits instead
    worse = _day_rows(rnd, NOW + timedelta(days=1), 600, true=lambda p: 0.0)
    r4 = at.daily("nba", rows + bad + worse, d=tmp_path, now=NOW + timedelta(days=1))
    assert r4["event"] == "fit" and r4["prev"] == v1 and "note" in r4["judge"]


def test_unreadable_parent_keeps_the_live_version(tmp_path):
    rnd = random.Random(3)
    rows = _day_rows(rnd, NOW - timedelta(days=2), 400)
    at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=2))
    v1 = at._pointer(tmp_path)["nba"]
    rows += _day_rows(rnd, NOW - timedelta(days=1), 400, true=lambda p: min(1.0, p + 0.25))   # v2 grows more confident
    assert at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))["event"] == "fit"
    v2 = at._pointer(tmp_path)["nba"]
    at.version_path(tmp_path, v1).write_text("{broken", encoding="utf-8")
    bad = _day_rows(rnd, NOW, 600, true=lambda p: 0.0)
    r = at.daily("nba", rows + bad, d=tmp_path, now=NOW)
    assert r["event"] == "fit" and r["prev"] == v2 and "unreadable" in r["judge"]["note"]   # never a jump to pre-auto


def test_future_dated_row_cannot_freeze_the_judge_and_the_cut_is_parsed(tmp_path):
    rnd = random.Random(5)
    rows = _day_rows(rnd, NOW - timedelta(days=1), 200)
    rows.append({"key": "pts|full_game", "side": "over", "p": 0.6, "y": 1, "t": "2027-06-01T00:00:00Z", "ev": "f1"})
    rows.append({"key": "pts|full_game", "side": "over", "p": 0.6, "y": 1, "ev": "f2",
                 "t": (NOW - timedelta(days=1, hours=1)).strftime("%Y-%m-%d %H:%M:%S")})       # another format
    r1 = at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    doc = at.read_version(tmp_path, r1["live"])
    assert at._t(doc["data_to"]) <= NOW - timedelta(days=1) + timedelta(hours=at.FUTURE_SLACK_H)
    assert r1["rows"] == 201                                                   # the 2027 row is dropped
    rows += _day_rows(rnd, NOW, 200)
    r2 = at.daily("nba", rows, d=tmp_path, now=NOW)
    assert r2["judge"]["verdict"] in ("keep", "worse") and r2["judge"]["n"] == 200   # exactly the new day's rows


def test_disastrous_day_moves_no_shown_chance_past_the_step_and_flips_no_side(tmp_path):
    rnd = random.Random(6)
    rows = _day_rows(rnd, NOW - timedelta(days=1), 300)
    at.daily("nba", rows, d=tmp_path, now=NOW - timedelta(days=1))
    before = at.read_version(tmp_path, at._pointer(tmp_path)["nba"])["tables"]
    # 5000 rows in one day, every favoured side loses (a feed bug / an upset day) - the judge is cooled off by forcing a fit
    bad = _day_rows(rnd, NOW, 5000, true=lambda p: 0.0)
    doc = at.build("nba", at.game_day(NOW), at.clean_rows(rows + bad), before, "x", NOW)
    for key in ("pts|full_game", "ast|full_game"):
        for side in ("over", "under"):
            b = [at.side_chance(None, key, side, q, {"tables": before}, pooled=True) for q in DENSE]
            a = [at.side_chance(None, key, side, q, {"tables": doc["tables"]}, pooled=True) for q in DENSE]
            assert max(abs(x - y) for x, y in zip(a, b)) <= at.MAX_STEP + 1e-6
            assert all(0.5 <= x <= 0.99 for x in a)
            lo = [at.side_chance(None, key, side, 1 - q, {"tables": doc["tables"]}, pooled=True) for q in DENSE]
            assert all(x <= 0.5 + 1e-9 for x in lo)                           # the other side stays the other side


def test_first_version_steps_from_the_old_layer_and_leaves_unseen_markets_to_it(tmp_path):
    def seed(key, side, q):
        if key == "ast|full_game":                                            # a market the old layer serves on its own
            return 0.5 + 0.4 * (q - 0.5)
        return 0.5 + 0.8 * (q - 0.5)                                          # its answer for any other market
    seed.keys = ("ast|full_game",)
    rows = _day_rows(random.Random(8), NOW, 300)                              # rows only for pts
    at.daily("nba", rows, d=tmp_path, now=NOW, seed=seed)
    doc = at.read_version(tmp_path, at._pointer(tmp_path)["nba"])
    t = doc["tables"]
    # review 2 (A): markets without own rows get no table - the old layer keeps answering for them, exactly
    for key in ("ast|full_game", "reb|full_game"):
        assert at.side_chance(None, key, "over", 0.7, doc) is None
    assert doc["base_tables"]["ast|full_game|over"] and "ast|full_game|over" not in t
    for q in at.GRID:                                                         # pts steps from the old layer's answer
        got = at.side_chance(None, "pts|full_game", "over", q, {"tables": t})
        assert abs(got - (0.5 + 0.8 * (q - 0.5))) <= at.MAX_STEP + 0.006, (q, got)


def _block(sport, name, tmp_path):
    rows = _day_rows(random.Random(9), NOW, 100)
    return at.build(sport, at.game_day(NOW), at.clean_rows(rows), {}, None, NOW, name=name)


def test_web_copy_drops_a_sport_only_when_the_sports_service_says_so(monkeypatch, tmp_path):
    soc, ten = _block("soccer", "auto-soccer-2026-12-21", tmp_path), _block("tennis", "auto-tennis-2026-12-21", tmp_path)
    at.write_remote({"soccer": soc, "tennis": ten}, d=tmp_path)
    # a blip: tennis's version missing from the answer, no pointer -> the last good copy stays
    m = at.merge_remote({"sports": {"soccer": soc}, "on": ["soccer", "tennis"], "pointers": {"soccer": soc["name"]}}, tmp_path)
    assert set(m) == {"soccer", "tennis"} and m["tennis"] == ten
    # tennis reverted to the layer before auto-tune (null pointer) -> dropped
    m = at.merge_remote({"sports": {"soccer": soc}, "on": ["soccer", "tennis"],
                         "pointers": {"soccer": soc["name"], "tennis": None}}, tmp_path)
    assert set(m) == {"soccer"}
    # tennis switched off there -> dropped; everything off there -> nothing
    assert set(at.merge_remote({"sports": {"soccer": soc}, "on": ["soccer"], "pointers": {}}, tmp_path)) == {"soccer"}
    assert at.merge_remote({"sports": {}, "on": []}, tmp_path) == {}
    # an older sports service (no "on") is taken as it is; garbage -> None (keep)
    assert at.merge_remote({"sports": {"soccer": soc}}, tmp_path) == {"soccer": soc}
    assert at.merge_remote("nope", tmp_path) is None and at.write_remote(None, d=tmp_path) is None
    assert set(json.loads((tmp_path / "remote.json").read_text())["sports"]) == {"soccer", "tennis"}
