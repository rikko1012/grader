"""unpark-2 (owner 2026-12-20: "No more shadow tests. I want actual results."): every switch below is LIVE with no env
at all (the code default is what production runs) and an explicit 0 / false / no / off rolls it back. The suite's
conftest pins them to "0" so fixtures written before the flip keep describing what they test; this file removes the
pin and checks the live default. Every name, line and time is a TEST FIXTURE."""
import json
import os
import pathlib
import time

import pytest

from sports import grade_rules, snapshots, worker
from sports.model import datasets, featurize, forward
from sports.slips import pool
from sports.tests.bounded_threads import wave

SWITCHES = {
    "SPORTS_FIX_PRIOR_GAMES": featurize.fix_prior_games_on,           # S12 bug sweep #9
    "SPORTS_FIX_PROJ_MEAN": forward.fix_proj_mean_on,                 # S13 bug sweep #10
    "SPORTS_FIX_POS_ORDER": forward.fix_pos_order_on,                 # S14
    "SPORTS_FIX_CRAWL_RETRY": datasets.fix_crawl_retry_on,            # S15
    "SPORTS_NFL_SNAPS_KEEP": datasets.snaps_keep_on,                  # S16 sk-1
    "SPORTS_ATTACH_IDENTITY": snapshots.attach_identity_on,           # S18 ai-1
    "SPORTS_POOL_BOARD_MODEL": pool.board_model_on,                   # S19 bm-1
    "SPORTS_SETTLE_CURRENT_REVISION": worker.current_revision_on,     # S20
    "SPORTS_AUDIT1215_INPUTS_HEAL": forward.inputs_heal_on,           # S23
    "NBA_MVLEAN1": lambda: grade_rules.mvlean_on("nba"),              # S01 mvlean-1
    "SPORTS_MARKS_RETAIN": grade_rules.marks_retain_on,               # S48 mr-1
}


@pytest.mark.parametrize("name", sorted(SWITCHES))
def test_switch_is_on_with_no_env_and_on_for_an_empty_or_unknown_value(monkeypatch, name):
    monkeypatch.delenv(name, raising=False)
    assert SWITCHES[name]() is True, name
    for v in ("", "  ", "1", "true", "on", "none"):
        monkeypatch.setenv(name, v)
        assert SWITCHES[name]() is True, (name, v)


@pytest.mark.parametrize("name", sorted(SWITCHES))
def test_switch_rolls_back_with_an_explicit_off(monkeypatch, name):
    for v in ("0", "false", "No", " OFF "):
        monkeypatch.setenv(name, v)
        assert SWITCHES[name]() is False, (name, v)


def test_settle_switch_reads_a_passed_env_the_same_way():
    assert worker.current_revision_on({}) is True
    assert worker.current_revision_on({"SPORTS_SETTLE_CURRENT_REVISION": "0"}) is False


# ------------------------------------------------------------------------------------------------ S01 mvlean-1
def test_mvlean_default_from_is_the_release_time_and_a_render_value_overrides(monkeypatch):
    monkeypatch.delenv("NBA_MVLEAN1", raising=False)
    monkeypatch.delenv("NBA_MVLEAN1_FROM", raising=False)
    assert grade_rules.mvlean_from() == grade_rules.MVLEAN_DEFAULT_FROM == "2026-12-21T00:00:00Z"
    assert grade_rules.mvlean_active("nba", "2026-12-21T00:00:00Z")
    assert not grade_rules.mvlean_active("nba", "2026-12-20T23:59:59Z")    # a forecast shown before the release: as shown
    assert not grade_rules.mvlean_active("nfl", "2026-12-22T00:00:00Z")    # NBA only
    monkeypatch.setenv("NBA_MVLEAN1_FROM", "2026-12-22T06:00:00Z")
    assert not grade_rules.mvlean_active("nba", "2026-12-22T05:00:00Z")
    monkeypatch.setenv("NBA_MVLEAN1_FROM", "never")
    assert grade_rules.mvlean_from() is None and not grade_rules.mvlean_active("nba", "2026-12-25T00:00:00Z")
    monkeypatch.delenv("NBA_MVLEAN1_FROM")
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    assert not grade_rules.mvlean_active("nba", "2026-12-25T00:00:00Z")


def test_mvlean_board_and_record_use_the_same_default_activation(monkeypatch):
    """The record's shown_letter and the board's mark_quote read the one activation test, so with no env they agree."""
    monkeypatch.delenv("NBA_MVLEAN1", raising=False)
    monkeypatch.delenv("NBA_MVLEAN1_FROM", raising=False)
    r = {"lean": "over", "line": 21.5, "mv_open": 20.5, "model": "sm-1", "forecast_at": "2026-12-21T06:00:00Z"}
    assert grade_rules.shown_letter("nba", r, "A") == "Lean"
    assert grade_rules.shown_letter("nba", dict(r, forecast_at="2026-12-20T06:00:00Z"), "A") == "A"
    monkeypatch.setenv("NBA_MVLEAN1", "0")
    assert grade_rules.shown_letter("nba", r, "A") == "A"


# ------------------------------------------------------------------------------------------------ S48 mr-1
@pytest.fixture
def marks_root(monkeypatch, tmp_path):
    monkeypatch.setattr(snapshots, "snap_root", lambda: tmp_path)
    monkeypatch.setattr(grade_rules, "MARKS_RETRY_S", 0.05)
    for d in (grade_rules._MARKS, grade_rules._FAIL, grade_rules._WH):
        d.clear()
    yield tmp_path
    for d in (grade_rules._MARKS, grade_rules._FAIL, grade_rules._WH):
        d.clear()


_T = [time.time()]
M1 = {"r1": {"gr": "B", "ln": "over", "mr": 1}}
WH1 = {"r9": "cap"}


def _write(root, body):
    p = root / "nba" / "grade_marks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(body), encoding="utf-8")
    os.replace(tmp, p)
    _T[0] += 5
    os.utime(p, (_T[0], _T[0]))


class _Locked:
    def __init__(self, monkeypatch, stat=False):
        self.on, self.reads = False, 0
        real_read, real_stat = pathlib.Path.read_text, pathlib.Path.stat
        me = self

        def rd(path, *a, **k):
            if path.name == "grade_marks.json":
                me.reads += 1
                if me.on:
                    raise PermissionError(32, "locked (test)")
            return real_read(path, *a, **k)

        def st(path, *a, **k):
            if path.name == "grade_marks.json" and me.on and stat:
                raise PermissionError(32, "locked (test)")
            return real_stat(path, *a, **k)
        monkeypatch.setattr(pathlib.Path, "read_text", rd)
        monkeypatch.setattr(pathlib.Path, "stat", st)


def _expire():
    for lg, c in list(grade_rules._MARKS.items()):
        grade_rules._MARKS[lg] = (c[0] - grade_rules.MARKS_CHECK_S - 1, c[1], c[2])
    for lg, c in list(grade_rules._WH.items()):
        grade_rules._WH[lg] = (c[0] - grade_rules.MARKS_CHECK_S - 1,) + tuple(c[1:])


def test_mr1_default_keeps_marks_and_rollback_restores_the_previous_rule(marks_root, monkeypatch):
    monkeypatch.delenv("SPORTS_MARKS_RETAIN", raising=False)
    lk = _Locked(monkeypatch)
    _write(marks_root, {"marks": M1})
    assert grade_rules.marks("nba") == M1
    _write(marks_root, {"marks": M1})
    lk.on = True
    _expire()
    assert grade_rules.marks("nba") == M1 and grade_rules.marks_status("nba") == "retained"   # live: kept
    monkeypatch.setenv("SPORTS_MARKS_RETAIN", "0")
    grade_rules._FAIL.clear()
    _expire()
    assert grade_rules.marks("nba") == {} and grade_rules.marks_status("nba") == "ok"          # rollback: {} as before


@pytest.mark.parametrize("on_stat", [False, True])
def test_mr1_withheld_marks_survive_a_transient_failure_and_rollback_drops_them(marks_root, monkeypatch, on_stat):
    monkeypatch.delenv("SPORTS_MARKS_RETAIN", raising=False)
    lk = _Locked(monkeypatch, stat=on_stat)
    _write(marks_root, {"marks": M1, "withheld": WH1})
    assert grade_rules.withheld("nba", "r9") == "cap"
    _write(marks_root, {"marks": M1, "withheld": WH1})
    lk.on = True
    _expire()
    assert grade_rules.withheld("nba", "r9") == "cap"            # a held quote stays held through the blip
    lk.on = False
    _expire()
    _write(marks_root, {"marks": M1, "withheld": {}})
    _expire()
    assert grade_rules.withheld("nba", "r9") is None             # recovered: the new build's answer
    monkeypatch.setenv("SPORTS_MARKS_RETAIN", "0")
    _write(marks_root, {"marks": M1, "withheld": WH1})
    _expire()
    assert grade_rules.withheld("nba", "r9") == "cap"
    _write(marks_root, {"marks": M1, "withheld": WH1})
    lk.on = True
    _expire()
    assert grade_rules.withheld("nba", "r9") is None             # rollback: the previous rule (unreadable -> none)


def test_mr1_withheld_retention_never_outlives_the_freshness_rule(marks_root, monkeypatch):
    monkeypatch.delenv("SPORTS_MARKS_RETAIN", raising=False)
    lk = _Locked(monkeypatch)
    _write(marks_root, {"marks": M1, "withheld": WH1})
    assert grade_rules.withheld("nba", "r9") == "cap"
    _write(marks_root, {"marks": M1, "withheld": WH1})
    lk.on = True
    c = grade_rules._WH["nba"]
    grade_rules._WH["nba"] = (c[0] - grade_rules.MARKS_CHECK_S - 1, c[1], c[2], c[3] - grade_rules.MARKS_RETAIN_S - 1)
    assert grade_rules.withheld("nba", "r9") is None


def test_mr1_withheld_retention_counts_from_the_last_good_check_not_the_last_file_change(marks_root, monkeypatch):
    """A board not rebuilt for 25+ min (the file unchanged) still keeps its withholding marks through a later blip: each
    good same-mtime check re-confirms them."""
    monkeypatch.delenv("SPORTS_MARKS_RETAIN", raising=False)
    lk = _Locked(monkeypatch)
    _write(marks_root, {"marks": M1, "withheld": WH1})
    assert grade_rules.withheld("nba", "r9") == "cap"
    c = grade_rules._WH["nba"]
    grade_rules._WH["nba"] = (c[0] - grade_rules.MARKS_CHECK_S - 1, c[1], c[2], c[3] - grade_rules.MARKS_RETAIN_S - 1)
    assert grade_rules.withheld("nba", "r9") == "cap"            # good stat, same file: re-confirmed now
    _write(marks_root, {"marks": M1, "withheld": WH1})
    lk.on = True
    _expire()
    assert grade_rules.withheld("nba", "r9") == "cap"            # the blip after it keeps the hold


def test_mr1_700_concurrent_callers_arriving_at_expiry_make_one_marks_attempt(marks_root, monkeypatch):
    """700 members at once (owner load rule) arriving just as the marks cache expires while grade_marks.json is locked:
    ONE read attempt on the file, every caller gets the retained marks and the board's Lean, nobody gets {}."""
    monkeypatch.delenv("SPORTS_MARKS_RETAIN", raising=False)
    lk = _Locked(monkeypatch)
    _write(marks_root, {"marks": M1, "withheld": WH1})
    assert grade_rules.marks("nba") == M1
    monkeypatch.setattr(grade_rules, "MARKS_RETRY_S", 30.0)
    _write(marks_root, {"marks": M1, "withheld": WH1})
    lk.on = True
    _expire()
    lk.reads = 0
    got = wave(lambda i: (grade_rules.marks("nba") == M1, grade_rules.letter_for("nba", "r1", "over", "B")), 700,
               deadline_s=120)
    assert len(got) == 700 and all(g == (True, "Lean") for g in got)
    assert lk.reads == 1                                         # one attempt; the rest were served the retained marks


def test_mr1_700_concurrent_withheld_checks_at_expiry_all_keep_the_hold(marks_root, monkeypatch):
    """withheld() has no lock (as on main): callers arriving at expiry may each try the file, but during a blip every one
    of them still gets the retained withholding mark - never None."""
    monkeypatch.delenv("SPORTS_MARKS_RETAIN", raising=False)
    lk = _Locked(monkeypatch)
    _write(marks_root, {"marks": M1, "withheld": WH1})
    assert grade_rules.withheld("nba", "r9") == "cap"
    _write(marks_root, {"marks": M1, "withheld": WH1})
    lk.on = True
    _expire()
    lk.reads = 0
    got = wave(lambda i: grade_rules.withheld("nba", "r9"), 700, deadline_s=120)
    assert len(got) == 700 and all(g == "cap" for g in got)
    assert 1 <= lk.reads <= 700
