"""2026-12-10 launch blocker: N0 (the CS2 performance-model input) sat STALE from 2026-12-04 19:20Z - every re-evaluation was
refused by the shrink guard because ONE verified IN later arrival was now judged 'outside_top': the scraper's raw_pages
upsert rewrites fetched_at on a re-fetch, so the match was re-judged on a later ranking snapshot. CS2_N0_RESUME_1210
(default OFF) keeps a re-fetched match on the verdict of its first fetch; real data loss is still refused. The refusal now
names the matches, the stored baseline no longer expires after 7 days, and /health ops alerts on a stuck N0."""
import os, sys, time
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
import hltv_store, perf_live

KEY = perf_live.STORE_KEY


def _ev(pre, late_in=(), sha="s", why=None):
    return {"pre": frozenset(pre), "late_in": frozenset(late_in), "counts": {"history": 0}, "snapshots": [],
            "snapshots_used": [], "sha": sha, "rule": perf_live.INPUT_RULE, "_why": dict(why or {})}


@pytest.fixture
def env(monkeypatch):
    saved = {}

    def save(k, v):
        saved[k] = (time.time(), v)

    def load(k, *a, **kw):
        if k not in saved:
            return None
        at, v = saved[k]
        return (at, v) if time.time() - at <= kw.get("max_age_days", hltv_store.MAX_AGE_DAYS) * 86400 else None
    monkeypatch.setattr(hltv_store, "save", save)
    monkeypatch.setattr(hltv_store, "load", load)
    monkeypatch.setattr(perf_live, "_IN", {"val": None, "next": 0.0, "loading": False, "error": None, "loaded_at": None,
                                           "stale_since": None, "refused": None})
    monkeypatch.delenv("CS2_N0_RESUME_1210", raising=False)
    evals = []
    monkeypatch.setattr(perf_live, "_load_n0", lambda: dict(evals.pop(0)))
    return saved, evals


def _again():
    perf_live._IN["next"] = 0.0
    return perf_live.n0()


def test_off_the_rejudged_match_is_refused_exactly_as_before_and_named(env):
    saved, evals = env
    evals += [_ev({1, 2}, {10, 11}, "a"), _ev({1, 2}, {11, 12}, "b", {10: "outside_top"})]
    assert perf_live.n0()["sha"] == "a"
    rev_ok = perf_live.input_revision()
    v = _again()
    assert v["sha"] == "a" and 10 in v["late_in"] and 12 not in v["late_in"]          # last verified set kept, STALE
    rev = perf_live.input_revision()
    assert rev.startswith(rev_ok + ";STALE evaluated ") and "carried" not in rev   # revision format unchanged with the switch off
    st = perf_live.input_status()
    assert st["stale"] and "1 IN match(es)" in st["last_error"] and st["resume_switch"] is False
    assert st["last_refused"]["in"] == [{"matchid": 10, "now": "outside_top"}] and st["last_refused"]["in_n"] == 1
    assert "_why" not in v and "_why" not in saved[KEY][1]                         # verdict maps are never kept


def test_on_a_rejudged_in_match_keeps_its_first_verdict_and_new_matches_enter(env, monkeypatch):
    saved, evals = env
    evals += [_ev({1, 2}, {10, 11}, "a"), _ev({1, 2}, {11, 12}, "b", {10: "outside_top"})]
    perf_live.n0()
    monkeypatch.setenv("CS2_N0_RESUME_1210", "1")
    v = _again()
    assert v["late_in"] == frozenset({10, 11, 12}) and v["carried_in"] == frozenset({10}) and v["db_sha"] == "b"
    assert v["sha"] not in ("a", "b") and not perf_live.input_status()["stale"]
    rev = perf_live.input_revision()
    assert ";carried=1" in rev and "STALE" not in rev
    assert perf_live.input_status()["carried"] == {"pre": [], "in": [10]}
    evals.append(_ev({1, 2}, {11, 12, 13}, "c", {10: "outside_top"}))               # the next evaluation keeps carrying it
    v = _again()
    assert v["late_in"] == frozenset({10, 11, 12, 13}) and not perf_live.input_status()["stale"]


@pytest.mark.parametrize("verdict", ["absent", "no_raw_page", "no_teams", "history", "no_snapshot"])
def test_on_real_data_loss_is_still_refused(env, monkeypatch, verdict):
    saved, evals = env
    why = {} if verdict == "absent" else {10: verdict}
    evals += [_ev({1, 2}, {10, 11}, "a"), _ev({1, 2}, {11, 12}, "b", why)]
    perf_live.n0()
    monkeypatch.setenv("CS2_N0_RESUME_1210", "1")
    v = _again()
    assert v["sha"] == "a" and perf_live.input_status()["stale"]
    assert perf_live.input_status()["last_refused"]["in"] == [{"matchid": 10, "now": verdict}]


def test_on_a_refetched_seed_match_stays_in_the_seed(env, monkeypatch):
    saved, evals = env
    evals += [_ev({1, 2}, {10}, "a"), _ev({2}, {10}, "b", {1: "history"})]
    perf_live.n0()
    monkeypatch.setenv("CS2_N0_RESUME_1210", "1")
    v = _again()
    assert v["pre"] == frozenset({1, 2}) and v["carried_pre"] == frozenset({1}) and not perf_live.input_status()["stale"]
    evals.append(_ev({}, {10}, "c"))                                                 # a seed match gone from the evaluation
    v = _again()
    assert v["pre"] == frozenset({1, 2}) and perf_live.input_status()["stale"]
    assert perf_live.input_status()["last_refused"]["seed"] == [{"matchid": 1, "now": "absent"}, {"matchid": 2, "now": "absent"}]


def test_refusal_keeps_the_stored_baseline_alive_past_the_store_age(env, monkeypatch):
    saved, evals = env
    evals += [_ev({1, 2}, {10}, "a")]
    perf_live.n0()
    t_verified = saved[KEY][1]["verified_at"]
    saved[KEY] = (time.time() - 6.9 * 86400, saved[KEY][1])                         # 6.9 days into a refusal
    hltv_store_saves = []
    real_save = hltv_store.save
    monkeypatch.setattr(hltv_store, "save", lambda k, v: (hltv_store_saves.append(k), real_save(k, v)))
    evals.append(_ev({1, 2}, set(), "b", {10: "outside_top"}))
    _again()
    assert hltv_store_saves == [KEY] and time.time() - saved[KEY][0] < 5             # re-saved now ...
    assert saved[KEY][1]["verified_at"] == pytest.approx(t_verified) and saved[KEY][1]["sha"] == "a"   # ... same verified set
    # a restart 8 days after the last verified evaluation: the baseline is still there, the shrunk set is still refused
    saved[KEY] = (time.time() - 8 * 86400, saved[KEY][1])
    monkeypatch.setattr(perf_live, "_IN", {"val": None, "next": 0.0, "loading": False, "error": None, "loaded_at": None,
                                           "stale_since": None, "refused": None})
    evals.append(_ev({1, 2}, set(), "b", {10: "outside_top"}))
    v = perf_live.n0()
    assert v["sha"] == "a" and perf_live.input_status()["stale"]
    assert perf_live.input_status()["evaluated_at"] == pytest.approx(t_verified)      # the real verification time, not the re-save


def test_ops_check_alerts_on_a_stuck_n0(env, monkeypatch):
    import server
    saved, evals = env
    now = datetime.now(timezone.utc)
    assert server.perf_input_check(now)["state"] == "ok"                              # never loaded: nothing to alert on
    evals += [_ev({1, 2}, {10}, "a")]
    perf_live.n0()
    assert server.perf_input_check(now)["state"] == "ok"
    evals.append(_ev({1, 2}, set(), "b", {10: "outside_top"}))
    _again()
    c = server.perf_input_check(now)
    assert c["state"] == "warn" and c["stale"] and c["refused_in"] == [10] and "refused" in c["last_error"]
    perf_live._IN["loaded_at"] = time.time() - 3 * 3600                             # verified 3 h ago, still refused
    c = server.perf_input_check(datetime.now(timezone.utc))
    assert c["state"] == "fail" and c["evaluated_age_h"] >= 2.9 and c["fail_h"] == server.PERF_INPUT_FAIL_H
    server._OPS.update(at=0.0, out=None)
    try:
        assert server.ops_checks(now=datetime.now(timezone.utc))["checks"]["perf_input"]["state"] == "fail"
    finally:
        server._OPS.update(at=0.0, out=None)                                       # no cached 'fail' left for other tests


def test_switch_parsing():
    assert not perf_live.resume_on({}) and not perf_live.resume_on({"CS2_N0_RESUME_1210": "0"})
    assert perf_live.resume_on({"CS2_N0_RESUME_1210": "1"}) and perf_live.resume_on({"CS2_N0_RESUME_1210": " on "})
