"""Confirmed NBA/NFL changes stop obsolete comparison work without publishing a partial tail."""
from contextlib import contextmanager
import json

import pytest

import grade_every as grades
import member_coverage
import supplemental_quotes as quotes
import workspace_api as api
import workspace_listings as listings
import workspace_ready as ready
from tests.test_board_withdrawal_1229 import _case, _keys
from tests.test_early_supersede_1229 import _pull
from tests.test_primary_withdrawal_1229 import _merge


@pytest.fixture(params=["nba", "nfl"])
def board(monkeypatch, request):
    monkeypatch.setenv("SCOUT_STD_LINE", "1")
    monkeypatch.setenv("SCOUT_ONE_ANSWER", "1")
    monkeypatch.setenv("SCOUT_GRADE_INTERRUPT_1229", "1")
    monkeypatch.setattr(grades, "_OUT", {})
    monkeypatch.setattr(grades, "_LOCKS", {})
    monkeypatch.setattr(quotes, "CACHE", {})
    monkeypatch.setattr(member_coverage, "_PREPARING", {})
    p = _case(monkeypatch, request.param)
    p.base = p.old["body"]
    p.tail = (p.lg, "+")
    row = json.loads(p.snap["index"][p.key]["rec"])
    row["offer"].update(platform="novig", offer_id="nv-1", over={"offered": True, "ask": .7},
                        under={"offered": True, "ask": .8})
    row.update(scout={"hold": {"short": "View only"}}, exchange_only=True, comparison_only=True)
    assert grades.prop_key(row) in grades._OUT[p.lg, None]["reads"]
    p.rows_per_field = 1
    p.parts = []

    def attach(sport, snap, base, *args):
        array = listings._dump([row] * p.rows_per_field)
        tail = b',"novig_rows":' + array + b',"comparison_rows":' + array
        full = base[:-1] + tail + b"}"
        quotes._keep(sport, base, None, (), p.now, p.now + 40, full, p.now + 90, tail)
        p.parts.append(quotes.CACHE[sport])
        return full

    p.attach = attach
    monkeypatch.setattr(api, "_with_comparison", attach)
    p.checked = lambda: ready._make_checked(p.srv, p.lg, p.make)
    return p


@pytest.mark.parametrize("stage", ["join", "grade", "finish", "queued"])
def test_confirmed_withdrawal_abandons_the_old_tail_without_a_swap(board, monkeypatch, stage):
    p = board
    p.rows_per_field = 530 if stage in ("join", "grade") else 1
    calls = []
    before = grades.STATS.copy()
    if stage == "queued":
        @contextmanager
        def after_wait():
            _pull(p)
            yield

        monkeypatch.setitem(grades._LOCKS, p.tail, after_wait())
    else:
        method = {"join": "as_offered", "grade": "view", "finish": "_tail"}[stage]
        real = getattr(grades, method)

        def interrupt(*args, **kwargs):
            value = real(*args, **kwargs)
            calls.append(1)
            if len(calls) == (1 if stage == "finish" else 32):
                _pull(p)
            return value

        monkeypatch.setattr(grades, method, interrupt)

    with pytest.raises(ready.Superseded):
        p.checked()
    assert p.tail not in grades._OUT and quotes.CACHE[p.lg] is p.parts[0]
    assert grades.STATS["built"] == before["built"] and grades.STATS["errors"] == before["errors"]
    assert not member_coverage._PREPARING and ready._READY[p.lg] is p.old
    if stage in ("join", "grade"):
        assert 32 <= len(calls) <= 512


def test_current_result_keeps_raw_clocks_graded_bytes_and_single_copy(board, monkeypatch):
    p = board
    original = p.attach(p.lg, p.snap, p.base)
    expected = grades.tail_body(p.lg, p.base, original, wait=True)
    proof = grades._OUT.pop(p.tail)["funding"].copy()
    assert expected != original
    real = grades.view
    calls = []

    def during_join(*a, **kw):
        if not calls:
            assert not _merge(p, p.now - 101, p.rows)["omit"]
        calls.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(grades, "view", during_join)
    got, snap, _ = p.checked()
    assert got == expected and snap is p.snap and len(calls) == 2
    c = quotes.CACHE[p.lg]
    assert c[5] is got is grades._OUT[p.tail]["src"]
    assert c[:5] == p.parts[-1][:5] and c[6:] == p.parts[-1][6:]
    assert grades._OUT[p.tail]["funding"] == proof


def test_inline_only_spends_its_existing_second_try_and_keeps_both_fields(board, monkeypatch):
    p = board
    real = grades.view
    changed = []

    def interrupt(*args, **kwargs):
        if not changed:
            changed.append(True)
            _pull(p)
        return real(*args, **kwargs)

    monkeypatch.setattr(grades, "view", interrupt)
    result = ready._inline(p.srv, p.lg, p.make, "offer withdrawn")
    assert _keys(result) == _keys(p.old) - {p.key}
    assert p.made == [p.lg, p.lg] and len(p.parts) == 2
    assert result["body"] is quotes.CACHE[p.lg][5] is grades._OUT[p.tail]["body"]
    assert result["body"] != p.parts[1][5]
    doc = json.loads(result["body"])
    assert len(doc["novig_rows"]) == len(doc["comparison_rows"]) == 1
    assert all(doc[field][0]["scout"]["units"] == 0 for field in ("novig_rows", "comparison_rows"))


@pytest.mark.parametrize("change", ["hold", "panel", "ordinary"])
def test_a_new_hold_or_period_panel_stops_the_tail_but_not_an_ordinary_poll(board, monkeypatch, change):
    import nfl_listing_prices as panel
    import self_audit

    p = board
    rev = [1]
    monkeypatch.setattr(self_audit, "gen", lambda: rev[0] if change == "hold" else 1)
    monkeypatch.setattr(panel, "token", lambda *args: rev[0] if change == "panel" else 1)
    monkeypatch.setattr(quotes, "_inputs", lambda *_: ((), (("book", rev[0], ()),), None, None, ()))
    # Prime the base under the same initial controls.
    grades._OUT.clear()
    grades.board_body(p.lg, p.prev["body"], wait=True)
    original = grades.view

    def change_during_tail(*a, **kw):
        if a[0].get("comparison_only"):
            rev[0] = 2
        return original(*a, **kw)

    monkeypatch.setattr(grades, "view", change_during_tail)
    if change == "ordinary":
        assert p.checked()[0] is grades._OUT[p.tail]["body"]
    else:
        with pytest.raises(ready.Superseded):
            p.checked()
        assert p.tail not in grades._OUT and quotes.CACHE[p.lg] is p.parts[0]
    assert rev == [2]


@pytest.mark.parametrize("enabled", [True, False])
def test_disappearing_proof_creates_no_failure_cache_and_respects_switch(board, monkeypatch, enabled):
    p = board
    attached = p.attach(p.lg, p.snap, p.base)
    checks = []
    monkeypatch.setenv("SCOUT_GRADE_INTERRUPT_1229", "1" if enabled else "0")

    def current():
        checks.append(1)
        if len(checks) > 1:
            raise RuntimeError("lost receipt")
        return True

    before = grades.STATS.copy()
    got = grades.tail_body(p.lg, p.base, attached, wait=True, still_current=current)
    if enabled:
        assert got is None and p.tail not in grades._OUT and quotes.CACHE[p.lg] is p.parts[0]
        assert grades.STATS["built"] == before["built"]
    else:
        assert got is grades._OUT[p.tail]["body"] and checks == [1]
    assert grades.STATS["errors"] == before["errors"]


def test_a_cache_hit_with_a_changed_listing_is_not_published(board, monkeypatch):
    p = board
    attached = p.attach(p.lg, p.snap, p.base)
    graded = grades.tail_body(p.lg, p.base, attached, wait=True)
    previous = grades._OUT[p.tail]
    monkeypatch.setattr(api, "_with_comparison", lambda *args: graded)
    real = grades.tail_body

    def cached(*args, **kwargs):
        result = real(*args, **kwargs)
        assert result is graded
        _pull(p)
        return result

    monkeypatch.setattr(grades, "tail_body", cached)
    with pytest.raises(ready.Superseded):
        p.checked()
    assert grades._OUT[p.tail] is previous and ready._READY[p.lg] is p.old


def test_last_check_precedes_both_publications(board, monkeypatch):
    p = board
    attached = p.attach(p.lg, p.snap, p.base)
    guard = [True]
    real = grades._tail

    def after_rows(*a, **kw):
        text = real(*a, **kw)
        enabled = grades.offer_sizing.enabled

        def during_metadata():
            guard[0] = False
            return enabled()

        monkeypatch.setattr(grades.offer_sizing, "enabled", during_metadata)
        return text

    monkeypatch.setattr(grades, "_tail", after_rows)
    assert grades.tail_body(p.lg, p.base, attached, wait=True, still_current=lambda: guard[0]) is None
    assert not guard[0] and p.tail not in grades._OUT and quotes.CACHE[p.lg] is p.parts[0]


def test_real_comparison_cache_failure_still_gets_the_original_backoff(board, monkeypatch):
    p = board
    attached = p.attach(p.lg, p.snap, p.base)
    before = grades.STATS.copy()

    def failed(*a):
        raise RuntimeError("comparison cache")

    monkeypatch.setattr(grades, "_swap", failed)
    assert grades.tail_body(p.lg, p.base, attached, wait=True, still_current=lambda: True) is attached
    hit = grades._OUT[p.tail]
    assert hit["src"] is hit["body"] is attached and hit["failures"] == 1
    assert grades.STATS["errors"] == before["errors"] + 1 and quotes.CACHE[p.lg] is p.parts[0]
    assert grades.tail_body(p.lg, p.base, attached, wait=True, still_current=lambda: True) is attached
    assert grades._OUT[p.tail] is hit


def test_bounded_checks_and_no_more_passes_for_a_busy_slate(board):
    p = board
    p.rows_per_field = 530
    attached = p.attach(p.lg, p.snap, p.base)
    checks = []
    before = grades.STATS.copy()
    good = grades.tail_body(p.lg, p.base, attached, wait=True, still_current=lambda: checks.append(1) or True)
    assert good is grades._OUT[p.tail]["body"] is quotes.CACHE[p.lg][5]
    assert 2 <= len(checks) <= 10 and grades.STATS["built"] == before["built"] + 1
    assert grades.tail_body(p.lg, p.base, good, wait=True, still_current=lambda: True) is good
    assert grades.STATS["built"] == before["built"] + 1
