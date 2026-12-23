"""The checked Maps 1–2 path is independent of frozen cm-1, cm-2 and their caches."""

import importlib.util
import json
import sqlite3
import sys
from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

import cm1
import cm2
import cs2_cm3
import cs2_scout
import hltv
import perf_shadow
import picklog
from tests.test_cm1 import DAY, OPP, PLAYER, TEAM, synth_rows
from tests.test_cm2_live import PB, _out

FLAG = "CS2_HLTV_CM2_PARTIAL_1215"
VERSION = "cm-2-rounds-1"
NOW = "2026-12-15T07:00:00+00:00"
THROUGH = date.fromordinal(DAY)


def runtime(monkeypatch, on):
    monkeypatch.setenv(FLAG, "1" if on else "0")
    spec = importlib.util.spec_from_file_location("isolated_cm2", cm2.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def pair(monkeypatch):
    monkeypatch.setattr(hltv, "_connect", lambda: pytest.fail("offline tests only"))
    return runtime(monkeypatch, False), runtime(monkeypatch, True)


def build(m, data):
    return m.build_tables(data, built_at=NOW, through=THROUGH)


def observed(rows, partial=False):
    # Map 1 of series 1 remains a complete ten-player board in every other respect.
    return [(*r, (12 if partial else r[9] + r[10]) if (r[0], r[3]) == (1, 1) else 0) for r in rows]


def rec(m, t):
    return m.for_forecast(t, [PLAYER], TEAM, OPP, DAY, False, 26.5, "kills", "12")


def test_versioned_artifact_and_all_input_tables_use_the_same_complete_maps(pair):
    off, on = pair
    assert (FLAG, "0") in picklog.GRADE_ENV_SWITCHES
    assert picklog._model_version({FLAG: "1"}) != picklog._model_version({FLAG: "0"})
    assert on.VERSION == off.VERSION == "cm-2"
    assert on.ARTIFACT_CANONICAL_SHA == off.ARTIFACT_CANONICAL_SHA
    rows = synth_rows()
    full = build(off, rows)
    current = build(on, observed(rows))
    assert current["meta"]["tables_sha"] != full["meta"]["tables_sha"]
    assert current["meta"]["arrays_sha"] == full["meta"]["tables_sha"]
    short = build(on, observed(rows, True))
    expected = build(off, [r for r in rows if (r[0], r[3]) != (1, 1)])
    assert short["meta"]["excluded_maps"] == {"partial_round_history": 1}
    assert short["meta"]["rows"] == len(rows) - 10
    assert short["meta"]["round_history"] == {"partial": 1, "present": 0, "unknown": len(rows) // 10 - 1}
    assert short["meta"]["arrays_sha"] == expected["meta"]["tables_sha"]
    assert short["meta"]["version"] == VERSION
    for m, t in [(off, short), (on, full)]:
        with pytest.raises(ValueError):
            m.projection(t, [PLAYER], TEAM, OPP, DAY, False)
    with pytest.raises(ValueError):
        build(on, rows)
    malformed = observed(rows)
    malformed[0] = (*malformed[0][:-1], -1)
    with pytest.raises(ValueError):
        build(on, malformed)


@pytest.mark.parametrize("stat", ["hs", "kills"])
def test_real_live_replacement_and_hs_depend_on_checked_table_only(pair, stat, monkeypatch):
    off, on = pair
    rows = synth_rows()
    old = build(off, rows)
    short = build(on, observed(rows, True))
    expected = build(off, [r for r in rows if (r[0], r[3]) != (1, 1)])
    monkeypatch.setattr(perf_shadow, "_team_id", lambda name: TEAM)
    monkeypatch.setattr(cs2_scout, "CM2_HS_LIVE", True)
    monkeypatch.setenv("CM2_LIVE", "1")

    def project(module, t):
        monkeypatch.setitem(sys.modules, "cm2", module)
        monkeypatch.setattr(module, "current", lambda: t)
        return cs2_scout._cm2_live(_out(), PB, DAY, "online", prop=stat)

    original, corrected, ref = project(off, old), project(on, short), project(off, expected)
    assert corrected["cm2_live"]["model"] == VERSION
    assert corrected["version"] == original["version"] == cs2_cm3.version(stat)
    assert corrected["lambda"] == ref["lambda"] != original["lambda"]
    assert corrected["perf2"] == original["perf2"]
    assert corrected["cm2_live"]["inputs"]["maps"] == original["cm2_live"]["inputs"]["maps"] - 1
    assert corrected["cm2_live"]["tables_sha"] != ref["cm2_live"]["tables_sha"]


def test_cache_isolation_and_checked_failure_do_not_silently_switch_routes(pair, monkeypatch, tmp_path):
    off, on = pair
    assert off.POINTER.name == "cm2_tables.json" and on.POINTER.name != off.POINTER.name
    rows = synth_rows()
    original, checked = build(off, rows), build(on, observed(rows, True))
    old_dir = off.save_tables(original, tmp_path)
    with pytest.raises(hltv.Unavailable):
        on.current(tmp_path)
    with pytest.raises(ValueError):
        on.save_tables(original, tmp_path)
    with pytest.raises(ValueError):
        off.save_tables(checked, tmp_path)
    new_dir = on.save_tables(checked, tmp_path)
    assert (tmp_path / old_dir).is_dir() and (tmp_path / new_dir).is_dir()
    assert on.current(tmp_path)["meta"]["version"] == VERSION
    assert off.current(tmp_path)["meta"]["version"] == "cm-2"
    with pytest.raises(hltv.Unavailable):
        on.current(tmp_path / "another")
    monkeypatch.setattr(hltv, "dsn", lambda: "fixture")
    monkeypatch.setattr(on, "fetch_rows", lambda now: (_ for _ in ()).throw(ValueError("offline")))
    assert "error" in on.refresh_tables(cache=tmp_path, force=True)
    assert on.current(tmp_path)["meta"]["dir"] == new_dir
    # Restore the real cache states before simulating a fresh process that
    # encounters a pointer copied from the wrong policy.
    ptr = tmp_path / on.POINTER.name
    bad = json.loads(ptr.read_text())
    bad["dir"] = old_dir
    ptr.write_text(json.dumps(bad))
    other = runtime(monkeypatch, True)
    with pytest.raises(hltv.Unavailable):
        other.current(tmp_path)
    assert "error" in on.refresh_tables(cache=tmp_path)
    for m in (off, on):
        m._T.update(tables=None, meta=None, checked=0, mtime=0)


def test_record_replay_is_independent_of_active_policy_and_never_pools_checked_rows(pair):
    off, on = pair
    legacy = rec(off, build(off, synth_rows()))
    wrapper = rec(on, build(on, observed(synth_rows(), True)))
    assert wrapper["version"] == "cm-2" and wrapper["ineligible"] and "p_more" not in wrapper
    new = wrapper["checked"]
    assert new["version"] == VERSION and new["tables"]["version"] == VERSION
    assert new["history"]["tables_sha"] == new["tables"]["tables_sha"]
    for module in (off, on):
        assert module.replay_status(legacy)[0] == "replayed"
        assert module.replay_status(wrapper)[0] == "ineligible"
        assert module.replay_status(new)[0] == "replayed"
        for wrong in (dict(new, version="cm-2"), dict(legacy, version=VERSION), dict(new, version="other")):
            assert module.replay_status(wrong)[0] == "mismatch"
        mutated = deepcopy(wrapper)
        mutated["checked"]["tables"]["arrays_sha"] = "0" * 16
        assert module.replay_status(mutated)[0] == "mismatch"
        changed = deepcopy(wrapper)
        changed["checked"]["inputs"]["k"] += 2
        assert not module.replay(changed)[0]
        assert not module.replay(dict(wrapper, p_more=0.4))[0]


def test_single_read_uses_month_bound_history_counts_and_keeps_zero_history_maps(pair, monkeypatch):
    # Actual generated monthly query, with driver syntax translated to SQLite.
    off, on = pair
    original = cm1.SQL
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE match_maps(matchid INT,mapid INT,number INT,mapstatsid INT);
    CREATE TABLE match_overview(matchid INT,date TEXT,lan INT);
    CREATE TABLE maps(mapid INT);
    CREATE TABLE matches(matchid INT,mapid INT,teamid INT,sideid INT,score INT);
    CREATE TABLE player_stats(matchid INT,mapid INT,playerid INT,teamid INT,sideid INT,k INT);
    CREATE TABLE map_headshots(mapstatsid INT,playerid INT,hs INT);
    CREATE TABLE map_rounds(mapstatsid INT,round INT,PRIMARY KEY(mapstatsid,round));
    INSERT INTO maps VALUES(3);
    """)
    for mid, n in ((1, 24), (2, 29), (3, 0), (4, 20)):
        db.execute("INSERT INTO match_maps VALUES (?,3,1,?)", (mid, mid + 500))
        db.execute(
            "INSERT INTO match_overview VALUES (?,?,0)", (mid, "2025-09-02" if mid < 4 else "2025-10-01")
        )
        db.executemany("INSERT INTO map_rounds VALUES (?,?)", [(500 + mid, i) for i in range(n)])
        db.executemany("INSERT INTO matches VALUES (?,3,?,0,?)", [(mid, 1, 16), (mid, 2, 13)])
        db.executemany(
            "INSERT INTO player_stats VALUES (?,3,?,?,0,17)", [(mid, i, 1 if i < 5 else 2) for i in range(10)]
        )
    calls = []

    class C:
        def set_session(self, **kw):
            assert kw == {"readonly": True, "autocommit": True}

        def cursor(self):
            return self

        def execute(self, sql, params=()):
            if not sql.startswith("SET "):
                calls.append(sql)
                self.rows = db.execute(sql.replace("%s", "?"), [str(p) for p in params]).fetchall()

        def fetchall(self):
            return self.rows

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "psycopg2", SimpleNamespace(connect=lambda *a, **k: C()))
    monkeypatch.setattr(hltv, "dsn", lambda: "offline")
    raw = on.fetch_rows(date(2025, 9, 30))
    old = off.fetch_rows(date(2025, 9, 30))
    db.close()
    assert len(calls) == 2 and cm1.SQL == original == calls[-1]
    assert [r[:-1] for r in raw] == old and len(raw) == 30
    assert [r[-1] for r in raw[::10]] == [24, 29, 0]
    clean, bad = on.clean_rows(raw)
    assert {r[0] for r in clean} == {2, 3} and dict(bad) == {"partial_round_history": 1}


def test_legacy_array_files_in_a_checked_directory_cannot_change_a_grade(pair, tmp_path, monkeypatch):
    import shutil

    off, on = pair
    rows = synth_rows()
    unchecked = off.save_tables(build(off, rows), tmp_path)
    checked = on.save_tables(build(on, observed(rows, True)), tmp_path)
    shutil.copyfile(tmp_path / unchecked / "p_rows.npy", tmp_path / checked / "p_rows.npy")
    monkeypatch.setitem(sys.modules, "cm2", on)
    monkeypatch.setattr(on, "CACHE", tmp_path)
    monkeypatch.setenv("CM2_LIVE", "1")
    monkeypatch.setattr(perf_shadow, "_team_id", lambda team: TEAM)
    with pytest.raises(hltv.Unavailable):
        cs2_scout._cm2_live(_out(), PB, DAY, "online")
    assert on._T["tables"] is None
    assert off.current(tmp_path)["meta"]["version"] == "cm-2"
    off._T.update(tables=None, meta=None, checked=0, mtime=0)


def test_checked_inputs_only_include_games_before_match_day(pair):
    _, on = pair
    rows = observed(synth_rows(), True)
    actual = rec(on, build(on, rows))["checked"]
    extra = [(999, THROUGH.isoformat(), *r[2:]) for r in rows if r[0] == 1 and r[3] == 2]
    with_late = rec(on, build(on, rows + extra))["checked"]
    assert actual["inputs"] == with_late["inputs"]
    assert actual["lambda"] == with_late["lambda"]
    assert actual["p_more"] == with_late["p_more"]


def test_checked_forecast_cannot_be_relabeled_as_the_original_arm(pair):
    off, on = pair
    checked = rec(on, build(on, observed(synth_rows(), True)))["checked"]
    stripped = dict(checked, version="cm-2")
    stripped.pop("history_rule")
    assert off.replay_status(stripped)[0] == "mismatch"
