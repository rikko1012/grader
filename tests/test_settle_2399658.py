"""settle-2399658 (2026-12-20): the one-time correction of HLTV match 2399658's settlements. Temp pick log; HLTV is a fake
connection behind hltv._player_ids / hltv._series_rows (the job's own read path runs). Every player, line and number is a
TEST FIXTURE."""
import json

import pytest

import picklog
import settle_2399658 as job

SLUG = "eternal-fire-vs-nuclear-tigeres-17-10-2026"


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(picklog, "DB", tmp_path / "picks.db")
    monkeypatch.setattr(picklog, "CORRECTIONS", tmp_path / "settlement_corrections.jsonl")
    monkeypatch.setattr(picklog, "_SCHEMA_OK", [False])
    monkeypatch.delenv("SCOUT_SETTLE_2399658", raising=False)
    picklog._db().close()

    def add(pid, player, slug, line, pick, status, actual, hit, scope="12", per_map=((10, 5), (18, 9)), prop="kills",
            result=None):
        res = result if result is not None else {"source": "hltv", "per_map": [list(m) for m in per_map], "hltv_match": 2399658}
        con = picklog._db()
        con.execute("INSERT INTO picks (id, key, player, prop, line, pick, status, actual, hit, scope, match_slug, match_start, "
                    "team, opponent, result) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (pid, f"k{pid}", player, prop, line, pick, status, actual, hit, scope, slug, "2026-10-17T08:00:00+00:00",
                     "Eternal Fire", "Nuclear TigeRES", json.dumps(res)))
        con.commit()
        con.close()
    return add


@pytest.fixture
def hltv_db(monkeypatch):
    """Fake HLTV: maps[player] = [(kills, hs), (kills, hs)] for match 2399658 (map 2 complete unless partial)."""
    import hltv
    state = {"maps": {}, "partial": False, "down": False, "reads": 0}

    class Con:
        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def close(self):
            pass

    def connect():
        if state["down"]:
            raise OSError("HLTV database unreachable")
        return Con()

    def player_ids(cur, nick, team, *a):
        return [hash(nick) % 1000 + 1] if nick in state["maps"] else []

    def series_rows(cur, ids, since, extra, params, **kw):
        state["reads"] += 1
        assert params == {"mid": 2399658} and "mo.matchid" in extra
        nick = next(n for n in state["maps"] if hash(n) % 1000 + 1 == ids[0])
        return [dict({"number": i + 1, "map": ("de_anubis", "de_dust2")[i], "kills": k, "headshots": h,
                      "rounds": 18 if i == 0 else 29, "won": True,
                      "hltv_match": 2399658}, **({"partial": True} if state["partial"] and i == 1 else {}))
                for i, (k, h) in enumerate(state["maps"][nick])]
    monkeypatch.setattr(hltv, "_connect", connect)
    monkeypatch.setattr(hltv, "_player_ids", player_ids)
    monkeypatch.setattr(hltv, "_series_rows", series_rows)
    return state


def row(pid):
    con = picklog._read_db()
    try:
        return dict(con.execute("SELECT * FROM picks WHERE id = ?", (pid,)).fetchone())
    finally:
        con.close()


def test_fixes_only_this_matchs_short_settlements(db, hltv_db):
    hltv_db["maps"].update({"Djon8": [(11, 8), (25, 14)], "ayuki": [(10, 7), (28, 15)], "senka": [(20, 9), (20, 9)],
                            "Kvem": [(9, 6), (12, 10)], "tronic": [(15, 3), (15, 2)], "other": [(1, 1), (1, 1)],
                            "open1": [(1, 1), (1, 1)]})
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))       # 28 -> 36: loss -> win
    db(2, "ayuki", SLUG, 29.5, "Less", "settled", 36.0, 0, per_map=((10, 7), (26, 14)))       # 36 -> 38: still a loss
    db(3, "senka", "hltv-2399658", 40.0, "More", "settled", 39.0, 0, per_map=((20, 9), (19, 9)))  # 39 -> 40: loss -> push
    db(4, "other", "a-vs-b-17-10-2026", 20.5, "More", "settled", 18.0, 0, result={})          # another match: never read
    db(5, "Kvem", "x-slug", 20.5, "More", "settled", 20.0, 0, per_map=((9, 6), (11, 9)))      # found by its stored result
    db(6, "open1", SLUG, 20.5, "More", "open", None, None)                                    # not settled: untouched
    db(7, "tronic", SLUG, 25.5, "More", "settled", 30.0, 1, per_map=((15, 3), (15, 2)))       # already right: same
    db(8, "Djon8", SLUG, 17.5, "More", "settled", 19.0, 1, prop="hs", per_map=((11, 8), (17, 11)))   # hs 19 -> 22
    dry = job.run(apply=False)
    assert dry["candidates"] == 6 and dry["fix"] == 5 and dry["same"] == 1 and dry["written"] == 0
    assert row(1)["actual"] == 28.0 and not picklog.CORRECTIONS.exists()                     # a dry run writes nothing
    out = job.run(apply=True)
    assert out["written"] == 5 and [x["id"] for x in out["outcome_flips"]] == [1, 3, 5]
    assert (row(1)["status"], row(1)["actual"], row(1)["hit"]) == ("settled", 36.0, 1)
    assert (row(2)["status"], row(2)["actual"], row(2)["hit"]) == ("settled", 38.0, 0)
    assert (row(3)["status"], row(3)["actual"], row(3)["hit"]) == ("push", 40.0, None)
    assert (row(5)["actual"], row(5)["hit"]) == (21.0, 1) and (row(8)["actual"], row(8)["hit"]) == (22.0, 1)
    assert (row(4)["actual"], row(4)["hit"]) == (18.0, 0) and row(6)["status"] == "open"     # untouched
    res = json.loads(row(1)["result"])
    assert res["per_map"] == [[11, 8], [25, 14]] and res["rounds"] == [18, 29] and res["hltv_match"] == 2399658
    assert res["recheck_2399658"]["was"] == {"status": "settled", "actual": 28.0, "hit": 0}
    assert json.loads(row(1)["actual_maps"]) == ["de_anubis", "de_dust2"]                # the settlement's own shape: names
    assert res["identity"] == "hltv id" and res["source"] == "hltv" and res["maps_used"] == [1, 2]   # labels readers accept
    log = [json.loads(x) for x in picklog.CORRECTIONS.read_text(encoding="utf-8").splitlines()]
    assert [x["id"] for x in log] == [1, 2, 3, 5, 8] and log[0]["new"] == {"status": "settled", "actual": 36, "hit": 1}
    import learning                                                       # the file learning checks agrees with the pick log
    assert learning.pending_corrections([row(i) for i in (1, 2, 3, 5, 8)], log) == []
    again = job.run(apply=True)                                           # idempotent
    assert again["fix"] == 0 and again["written"] == 0 and again["same"] == 6
    assert len(picklog.CORRECTIONS.read_text(encoding="utf-8").splitlines()) == 5


def test_identity_waits_and_blips_are_never_written(db, hltv_db):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))
    hltv_db["maps"]["Djon8"] = [(12, 8), (25, 14)]                       # map 1 differs from the stored settlement
    out = job.run(apply=True)
    assert out["skip"] == 1 and "identity" in out["rows"][0]["reason"] and row(1)["actual"] == 28.0
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]
    hltv_db["partial"] = True                                             # map 2 still incomplete: wait
    assert job.run(apply=True)["retry"] == 1 and row(1)["actual"] == 28.0
    hltv_db["partial"] = False
    hltv_db["maps"]["Djon8"] = [(11, 8)]                                  # map 2 not there
    assert job.run(apply=True)["retry"] == 1 and row(1)["actual"] == 28.0
    hltv_db["maps"].clear()                                               # player not identified
    assert job.run(apply=True)["retry"] == 1 and row(1)["actual"] == 28.0
    db(2, "x", SLUG, 30.0, "More", "settled", 28.0, 0, scope="123")       # another scope: listed, never written
    assert job.run(apply=False)["skip"] == 1
    hltv_db["down"] = True
    with pytest.raises(OSError):
        job.run(apply=True)
    assert not picklog.CORRECTIONS.exists()


def test_compare_and_set_never_overwrites_a_row_changed_meanwhile(db, hltv_db):
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))
    out = job.run(apply=False)
    plan = dict(out["rows"][0], maps="[]", hltv={})
    con = picklog._db()
    con.execute("UPDATE picks SET actual = 35.0, hit = 1 WHERE id = 1")
    con.commit()
    con.close()
    assert job._write(plan, "t") is False and row(1)["actual"] == 35.0 and not picklog.CORRECTIONS.exists()


def test_run_once_is_on_by_default_retries_a_blip_and_writes_a_marker(db, hltv_db):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]
    hltv_db["down"] = True
    slept = []

    def sleep(s):
        slept.append(s)
        hltv_db["down"] = s != job.RETRY_S                                # down at the first try, back after the retry wait
    out = job.run_once(sleep=sleep)
    assert slept == [job.START_DELAY_S, job.RETRY_S] and out["tries"] == 2 and row(1)["actual"] == 36.0
    assert [x["id"] for x in out["outcome_flips_all"]] == [1]
    rep = job.report()
    assert rep["source"] == "marker" and rep["written_all"][0]["now"]["actual"] == 36
    reads = hltv_db["reads"]
    assert job.run_once(sleep=slept.append) is None and len(slept) == 2 and hltv_db["reads"] == reads   # done: nothing read


def test_a_no_op_with_skips_does_not_seal_the_job(db, hltv_db):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))
    hltv_db["maps"]["Djon8"] = [(99, 8), (25, 14)]                       # identity skip on every row
    out = job.run_once(sleep=lambda s: None)
    assert out["skip"] == 1 and out["written_all"] == [] and not job.marker_path().exists()
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]                       # next start: corrected and sealed
    assert job.run_once(sleep=lambda s: None)["written"] == 1 and job.marker_path().exists()


def test_a_no_op_still_waiting_does_not_seal_the_job(db, hltv_db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]
    hltv_db["partial"] = True                                             # every try: map 2 still incomplete
    monkeypatch.setattr(job, "MAX_TRIES", 3)
    out = job.run_once(sleep=lambda s: None)
    assert out["retry"] == 1 and out["tries"] == 3 and out["written_all"] == [] and not job.marker_path().exists()
    hltv_db["partial"] = False                                            # next start: corrected and sealed
    assert job.run_once(sleep=lambda s: None)["written"] == 1 and job.marker_path().exists()


def test_corrected_row_is_read_by_the_forecast_feedback_identity_rule(db, hltv_db):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0,
       result={"source": "hltv", "per_map": [[11, 8], [17, 11]], "hltv_match": 2399658, "identity": "canonical match"})
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]
    assert job.run(apply=True)["written"] == 1
    res = json.loads(row(1)["result"])
    assert res["identity"] in ("canonical match", "hltv id")             # forecast_feedback/cs2_rounds.py accepts only these
    assert sum(m[0] for m in res["per_map"]) == row(1)["actual"] == 36.0


def test_rollback_flag_turns_the_job_off(db, hltv_db, monkeypatch):
    db(1, "Djon8", SLUG, 30.0, "More", "settled", 28.0, 0, per_map=((11, 8), (17, 11)))
    hltv_db["maps"]["Djon8"] = [(11, 8), (25, 14)]
    assert job.enabled() and job.enabled({"SCOUT_SETTLE_2399658": ""})
    monkeypatch.setenv("SCOUT_SETTLE_2399658", "0")
    assert not job.enabled() and job.run_once(sleep=lambda s: None) is None
    assert row(1)["actual"] == 28.0 and not job.marker_path().exists() and hltv_db["reads"] == 0
    rep = job.report()
    assert rep["source"] == "dry-run" and rep["enabled"] is False and row(1)["actual"] == 28.0


def test_server_starts_the_job_and_serves_its_report():
    import inspect
    import server
    src = inspect.getsource(server)
    assert 'target=__import__("settle_2399658").run_once' in src
    assert '"/admin/settle_2399658.json"' in src
