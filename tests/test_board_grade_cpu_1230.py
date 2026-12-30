"""Guard the two-pass board shortcuts against changing player reads or price decisions."""
from datetime import datetime

import pytest

import grade_every as ge
import standard_line as std
from tests.test_grade_every_1223 import NOW, body, hist, row


@pytest.mark.parametrize("app,line,kind,under", [
    ("prizepicks", 10.5, "standard", None),
    ("prizepicks", 10.5, "demon", None),
    ("underdog", 12.5, "standard", 1.0),
    ("fanduel", 10.5, "alternate", 1.8),
    ("fanduel", 12.5, "alternate", None),
    ("new_app", 12.5, "standard", 1.9),
    ("new_app", 12.5, "standard", 5.0),
])
def test_side_uses_the_existing_standard_or_the_full_new_quote(monkeypatch, app, line, kind, under):
    standards = [row(i, app=a, over=price, under=price) for i, (a, price) in
                 enumerate((("prizepicks", 1.), ("underdog", 1.), ("fanduel", 1.9)))]
    lines = std.Lines([std.entry(r) for r in standards])
    candidate = row(12, app=app, line=line, lt=kind, over=1.9, under=under)
    full = std.entry(candidate)
    calls = []
    original = std.gap
    monkeypatch.setattr(std, "gap", lambda rec: calls.append(1) or original(rec))
    checked = std.entry(candidate, known=lines.main)
    assert checked[:3] == full[:3] and lines.side(checked) == lines.side(full)
    assert bool(calls) == (app not in lines.main)


def test_a_skipped_row_before_its_donor_still_sees_the_final_read(monkeypatch):
    source = body(row(1, state="held"), row(2, history=hist(15, 5, 14.)), row(3, player="unrelated"))
    seen, view = {}, ge.view

    def observe(rec, match, now):
        seen[rec["offer"]["offer_id"]] = match
        return view(rec, match, now)

    monkeypatch.setattr(ge, "view", observe)
    built, reads, _ = ge.build("nba", source, now=NOW, drop=False)
    assert built and seen["o1"] is seen["o2"] is reads[ge.prop_key(row(1))]
    assert seen["o3"] is not seen["o2"]


def test_board_cancellation_still_checks_both_passes():
    source = body(*(row(i) for i in range(513)))
    # At row 512, after pass one, and before rows zero and 512 of pass two.
    checks = iter((True, True, True, False))
    assert ge.build("nba", source, now=NOW, checkpoint=lambda: next(checks)) == (None, {}, {})


def test_an_observation_time_can_repeat_but_its_permission_still_ends():
    stamp = "2026-12-21T20:00:00.123456Z"
    start = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    assert ge._epoch(stamp) == ge._epoch(stamp) == start
    assert ge._epoch("badZ") is None and ge._epoch([]) is None
    rec = row()
    rec["event"].update(lock_utc=stamp)
    assert not ge.closed(rec, start - .001) and ge.closed(rec, start)


@pytest.mark.parametrize("sport,stat,start,end", [
    ("nfl", "rec", 3.5, 8.5),
    ("nfl", "longest_reception", 14.5, 20.5),
    ("nba", "assists", 2.5, 7.5),
    ("nfl", "pass_yds", 200.5, 210.5),
])
def test_each_price_uses_its_own_anchor_and_current_switches(monkeypatch, sport, stat, start, end):
    read = ge.Read(sport, stat)
    for flag in ("1", "0", "1"):
        for name in ("SCOUT_NFL_REC_SPREAD", "SCOUT_LONGEST", "SCOUT_CURVE_ORDER"):
            monkeypatch.setenv(name, flag)
        for price in (.41, .57, .41):
            value = ge._logit(price)
            mean = ge._centre(ge._sig(value), start, sport, stat, "")
            expected = ge._logit(ge._over_at(mean, start, end, sport, stat, ""))
            assert read._moved({start: value}, end) == (expected, start)
