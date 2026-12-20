"""settle-2399658 (2026-12-20): the one-time correction of HLTV match 2399658's settlements. Temp pick log; HLTV is a fake
scope_result. Every player, line and number is a TEST FIXTURE."""
import json

import pytest

import picklog
import settle_2399658 as job

SLUG = "eternal-fire-vs-nuclear-tigeres-17-10-2026"


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.delenv("SCOUT_SETTLE_2399658", raising=False)
    picklog._db().close()

    def add(pid, player, slug, line, pick, status, actual, hit, scope="12", result=None, prop="kills"):
        con = picklog._db()
        con.execute("INSERT INTO picks (id, key, player, prop, line, pick, status, actual, hit, scope, match_slug, match_start, "
                    "opponent, result) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, f"k{pid}", player, prop, line, pick, status, actual, hit, scope, slug, "2026-10-17T08:00:00+00:00",
                     "Nuclear TigeRES", json.dumps(result) if result else None))
        con.commit()
        con.close()
    return add


def hltv(totals, match=2399658, status="ok"):
    """Fake picklog.scope_result: HLTV's complete Maps 1-2 total per player."""
    def scope_result(r, same_day_only=False):
        if status != "ok":
            return {"status": status, "reason": "fixture"}
        t = totals[r["player"]]
        return {"status": "ok", "total": t, "maps_used": [1, 2], "hltv_match": match, "rounds": 53, "won": 1,
                "per_map": [t // 2, t - t // 2], "maps": [{"number": 1, "kills": t // 2}, {"number": 2, "kills": t - t // 2}]}
    return scope_result


def row(pid):
    con = picklog._read_db()
    try:
        return dict(con.execute("SELECT * FROM picks WHERE id = ?", (pid,)).fetchone())
    finally:
        con.close()


def test_fixes_only_this_matchs_short_settlements(db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0)                           # 28 -> 36: loss -> win
    db(2, "ayuki", SLUG, 29.5, "Less", "settled", 36.0, 0)                           # 36 -> 38: still a loss
    db(3, "senka", "hltv-2399658", 40.0, "More", "settled", 39.0, 0)                # 39 -> 40: loss -> push
    db(7, "tronic", SLUG, 25.5, "More", "settled", 30.0, 1)                          # already right: same
    db(4, "other", "a-vs-b-17-10-2026", 20.5, "More", "settled", 18.0, 0)            # another match: never read
    db(5, "Kvem", "x-slug", 20.5, "More", "settled", 20.0, 0, result={"hltv_match": 2399658})   # found by its stored result
    db(6, "open1", SLUG, 20.5, "More", "open", None, None)                           # not settled: untouched
    monkeypatch.setattr(picklog, "scope_result", hltv({"Djon8": 36, "ayuki": 38, "senka": 40, "Kvem": 21, "other": 30,
                                                       "open1": 30, "tronic": 30}))
    dry = job.run(apply=False)
    assert dry["candidates"] == 5 and dry["fix"] == 4 and dry["same"] == 1 and dry["written"] == 0
    assert row(1)["actual"] == 28.0                                                  # a dry run writes nothing
    out = job.run(apply=True)
    assert out["written"] == 4 and [x["id"] for x in out["outcome_flips"]] == [1, 3, 5]
    assert (row(1)["status"], row(1)["actual"], row(1)["hit"]) == ("settled", 36.0, 1)
    assert (row(2)["status"], row(2)["actual"], row(2)["hit"]) == ("settled", 38.0, 0)
    assert (row(3)["status"], row(3)["actual"], row(3)["hit"]) == ("push", 40.0, None)
    assert (row(5)["actual"], row(5)["hit"]) == (21.0, 1)
    assert (row(4)["actual"], row(4)["hit"]) == (18.0, 0) and row(6)["status"] == "open"     # untouched
    res = json.loads(row(1)["result"])
    assert res["hltv_match"] == 2399658 and res["recheck_2399658"]["was"] == {"status": "settled", "actual": 28.0, "hit": 0}
    again = job.run(apply=True)                                                      # idempotent
    assert again["fix"] == 0 and again["written"] == 0 and again["same"] == 5


def test_waits_and_other_matches_are_never_written(db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0)
    for status in ("wait", "transient"):
        monkeypatch.setattr(picklog, "scope_result", hltv({}, status=status))
        assert job.run(apply=True)["retry"] == 1 and row(1)["actual"] == 28.0
    for status in ("void", "pending", "none"):
        monkeypatch.setattr(picklog, "scope_result", hltv({}, status=status))
        assert job.run(apply=True)["skip"] == 1 and row(1)["actual"] == 28.0
    monkeypatch.setattr(picklog, "scope_result", hltv({"Djon8": 36}, match=2399999))
    assert job.run(apply=True)["skip"] == 1 and row(1)["actual"] == 28.0


def test_compare_and_set_never_overwrites_a_row_changed_meanwhile(db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0)
    monkeypatch.setattr(picklog, "scope_result", hltv({"Djon8": 36}))
    plan = job._plan_row(row(1))
    con = picklog._db()
    con.execute("UPDATE picks SET actual = 35.0, hit = 1 WHERE id = 1")
    con.commit()
    con.close()
    assert job._write(plan, "t") is False and row(1)["actual"] == 35.0


def test_run_once_is_on_by_default_writes_a_marker_and_runs_once(db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0)
    calls = {"n": 0}

    def flaky(r, same_day_only=False):                                               # HLTV blip first, then the result
        calls["n"] += 1
        return {"status": "transient"} if calls["n"] == 1 else hltv({"Djon8": 36})(r)
    monkeypatch.setattr(picklog, "scope_result", flaky)
    slept = []
    out = job.run_once(sleep=slept.append)
    assert slept == [job.START_DELAY_S, job.RETRY_S] and out["tries"] == 2 and row(1)["actual"] == 36.0
    assert [x["id"] for x in out["outcome_flips_all"]] == [1]
    rep = job.report()
    assert rep["source"] == "marker" and rep["written_all"][0]["now"]["actual"] == 36.0
    assert job.run_once(sleep=slept.append) is None and len(slept) == 2              # done: nothing read again


def test_rollback_flag_turns_the_job_off(db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0)
    monkeypatch.setattr(picklog, "scope_result", hltv({"Djon8": 36}))
    assert job.enabled() and job.enabled({"SCOUT_SETTLE_2399658": ""})
    monkeypatch.setenv("SCOUT_SETTLE_2399658", "0")
    assert not job.enabled() and job.run_once(sleep=lambda s: None) is None
    assert row(1)["actual"] == 28.0 and not job.marker_path().exists()
    assert job.report()["source"] == "dry-run" and job.report()["enabled"] is False


def test_server_starts_the_job_and_serves_its_report():
    import inspect
    import server
    src = inspect.getsource(server)
    assert 'target=__import__("settle_2399658").run_once' in src
    assert '"/admin/settle_2399658.json"' in src
