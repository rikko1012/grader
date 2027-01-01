"""Revalidate a resident NHL game log from the same primary read after an interrupted plan."""

import time
from types import SimpleNamespace

import pytest

from sports.new_sports import nhl_board_pages as pages, store
from sports.tests.test_nhl_mid_scorers_0101 import at, coverage, run as run_scorers, scorers  # noqa: F401
from sports.tests.test_nhl_board_plan_1229 import IDS, NOW, game, later, run, source  # noqa: F401


SWITCH = "SPORTS_NHL_BOARD_READ_MARKS_0101"


def prime(get, path, at):
    get.collect_nhl_splits(path.parent / "splits" / "history.db", at)
    con = get.rate_snapshot(path)
    queries = []
    con.set_trace_callback(lambda q: queries.append(q) if "MAX(rowid)" in q and "GROUP BY" not in q else None)
    reader = pages.Slate(get, at, time.monotonic() + 11, share=True)
    reader.prime(path, IDS, time.monotonic() + 3)
    return reader, queries


@pytest.mark.parametrize("prefix", [0, 32])
@pytest.mark.parametrize("enabled", [False, True])
def test_only_covered_primary_reads_save_seeks_after_a_partial_plan(source, monkeypatch, prefix, enabled):  # noqa: F811
    baseline = run(source)[0]
    store.coverage(source, "unrelated", later(1), 1)
    monkeypatch.setenv(SWITCH, str(int(enabled)))
    plan = pages.Pages.plan
    monkeypatch.setattr(pages.Pages, "plan", lambda page, players, stop: plan(page, players[:prefix], stop))
    with store.history_batch(reuse_nhl=True) as get:
        reader, queries = prime(get, source, later(90))
        page = reader.files[source]
        assert page.ready == set(IDS[:prefix])
        assert set(get.nhl_board_marks[source]) == set(IDS[prefix:])
        assert {pid: reader.read(source, pid) for pid in IDS} == baseline
        assert page.hit == len(IDS) and not page.changed
        assert page.read_marks == (len(IDS) - prefix if enabled else 0)
        assert len(queries) == (0 if enabled else len(IDS) - prefix)
        assert not reader.errors


@pytest.mark.parametrize("case", ["revision", "unpaid", "malformed", "other file", "other connection",
                                   "other pin", "inactive", "wrong cutoff", "precedence"])
def test_no_unearned_reuse_or_lost_corrections(source, monkeypatch, case):  # noqa: F811
    pid = IDS[0]
    baseline = run(source)[0][pid]
    if case == "revision":
        store.append(source, [game(pid, 0, value=9, offset=1)])
    else:
        store.coverage(source, "other", later(1), 1)
    monkeypatch.setattr(pages.Pages, "plan", lambda *a: None)
    monkeypatch.setenv(SWITCH, "1")
    with store.history_batch(reuse_nhl=True) as get:
        at = later(90)
        reader, queries = prime(get, source, at)
        page = reader.files[source]
        assert pid not in page.source.marks and pid in page.slots
        assert page.source.stamp and page.source.stamp != page.slots[pid][2]
        marks = get.nhl_board_marks[source]
        assert pid in marks
        if case == "unpaid":
            marks.pop(pid)
        elif case == "malformed":
            marks[pid] = [1, 2, "broken"]
        elif case == "other file":
            get.nhl_board_marks[source.parent / "splits" / "history.db"] = {pid: marks.pop(pid)}
        elif case == "precedence":
            page.source.marks[pid] = list(marks[pid])
            marks[pid] = [1, 2, marks[pid][2]]
        elif case != "revision":
            view = list(get.nhl_fact_source(source, at))
            if case == "other connection":
                view[3] = object()
            elif case == "other pin":
                view[0] = ("different",)
            elif case == "inactive":
                view[2] = lambda: False
            elif case == "wrong cutoff":
                view[1][pid] = "2001-01-01T00:00:00+00:00"
            monkeypatch.setattr(get, "nhl_fact_source", lambda *a, **kw: tuple(view))
        rows = reader.read(source, pid)
        assert rows == store.history(source, "nhl", pid, 40, as_of=at)
        assert (rows != baseline) == (case == "revision")
        assert page.changed == int(case == "revision")
        assert len(queries) == int(case not in ("revision", "precedence"))
        assert not reader.errors

@pytest.mark.parametrize("enabled", [False, True])
def test_repeated_short_turns_retain_every_verified_split(scorers, monkeypatch, enabled):  # noqa: F811
    monkeypatch.setenv(SWITCH, str(int(enabled)))
    monkeypatch.setattr(pages.Pages, "plan", lambda *a: None)
    root, _, players = scorers
    count, initial, _ = run_scorers(scorers)
    expected = [row.get("research_log", {}).get("games") for row in initial]
    assert count == 312
    for seconds, budget in ((124, 11.), (210, 12.362), (325, 11.), (473, 17.)):
        coverage(scorers, seconds - 30)
        n, rows, stats = run_scorers(scorers, seconds, allowance=budget)
        assert n == count
        assert [row.get("research_log", {}).get("games") for row in rows] == expected
        assert not stats.get("nhl_board_check_errors")
        for kind in ("boxes", "splits"):
            assert stats[f"nhl_board_{kind}_hit"] == len(players)
            assert stats.get(f"nhl_board_{kind}_read_marks", 0) == (len(players) if enabled else 0)

def test_real_plan_clock_expiry_keeps_current_pin_and_does_not_renew_age(source, monkeypatch):  # noqa: F811
    baseline = run(source)[0]
    store.coverage(source, "unrelated", later(1), 1)
    # Add one unrelated skater row so plan() executes its delta SQL check and hits the clock cutoff.
    store.append(source, [game("nhl:nhl:99999", 0)])
    now = time.monotonic
    skew, queries = [], []
    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setattr(pages, "time", SimpleNamespace(monotonic=lambda: now() + sum(skew)))

    def expire(q):
        if "GROUP BY player" in q or "WHERE rowid >" in q:
            skew.append(.2)
        elif "MAX(rowid)" in q:
            queries.append(q)

    with store.history_batch(reuse_nhl=True) as get:
        at = later(90)
        get.collect_nhl_splits(source.parent / "splits" / "history.db", at)
        get.rate_snapshot(source).set_trace_callback(expire)
        reader = pages.Slate(get, at, now() + 11, share=True)
        reader.prime(source, IDS, now() + 3)
        page = reader.files[source]
        assert skew == [.2] and not page.ready and not page.source.marks
        assert {pid: reader.read(source, pid) for pid in IDS} == baseline
        assert not queries and page.read_marks == len(IDS)
    reader.finish({})
    assert run(source, later(900))[-1]["nhl_board_boxes_hit"] == 0
