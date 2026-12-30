"""Late standard-line labels must not change any other answer or bypass expiry."""
import json

import pytest

import grade_every as ge
import standard_line
from tests.test_grade_every_1223 import NOW, body, hist, row


@pytest.fixture(autouse=True)
def active(monkeypatch):
    for flag in ("SCOUT_GRADE_EVERY", "SCOUT_STD_LINE", "SCOUT_ONE_CHANCE", "SCOUT_LETTER_PAYS"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setattr(ge.time, "time", lambda: NOW)


def board(sport):
    stat = "points" if sport == "nba" else "rec"
    native = dict(side="over", p_over=.61, p_under=.39, p_side=.61, grade="A", hold=None, units=.5)
    rows = [
        row(1, sport=sport, stat=stat, line=12.5, over=.8, under=1.25, lt="alternate", scout=native),
        row(2, sport=sport, stat=stat, line=12.5, over=.8, under=1.25, lt="alternate", history=hist(15, 5, 14)),
        row(3, sport=sport, stat=stat, line=12.5, app="prizepicks", under=None, lt="demon",
            price_ladder_only=True, inventory_until=NOW+300, research_only=True, slip_ok=False),
        row(4, sport=sport, stat=stat, app="prizepicks", scout=native),
    ]
    for r in rows:
        r["offer"].update(seen_at=NOW-60, revision="x", expires_at=NOW+300)
    return rows


def answer(sport, rows, *, joined=False, now=NOW):
    # An attached tab still does the full replay. With no prior reads its inputs are identical.
    src = body(*rows, sport=sport)
    out, _, terms = ge.build(sport, src, base={} if joined else None, now=now, drop=False)
    return out, terms


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("sample", [False, True])
def test_late_grade_finishes_only_the_reference(monkeypatch, sport, sample):
    rows = board(sport)
    if sample:
        monkeypatch.setattr(ge, "_alternate_read", lambda rec, now: (7, 3, 0, 13., NOW+120))
    expected = answer(sport, rows, joined=True)
    calls = []
    view = ge.view

    def record(rec, read, now):
        calls.append(rec["offer"]["offer_id"])
        return view(rec, read, now)

    monkeypatch.setattr(ge, "view", record)
    actual = answer(sport, rows)
    assert actual == expected
    assert calls == ["o1", "o2", "o3", "o4"]
    first, second, ladder, primary = [r["scout"] for r in json.loads(actual[0])["records"]]
    for sc in (first, second, ladder):
        assert sc["std"] == {"line": 10.5, "grade": primary["grade"]}
        assert sc["grade"] is None and not sc["units"]
    assert first["hold"]["short"] == "Graded at 10.5 \u00b7 A"
    assert ladder["hold"]["label"] == "Standard line 10.5 \u00b7 A"
    assert ladder["validation"]["label"] == ("Recent form" if sample else ladder["hold"]["label"])


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_withdrawn_pair_cannot_inherit_the_later_standard_grade(monkeypatch, sport):
    rows = board(sport)
    finish = ge.Read.finish

    def withdraw(read):
        finish(read)
        read._paired = {("prizepicks", "o3"): ("different receipt",)}

    monkeypatch.setattr(ge.Read, "finish", withdraw)
    actual = answer(sport, rows)
    assert actual == answer(sport, rows, joined=True)
    assert json.loads(actual[0])["records"][2]["scout"]["std"]["grade"] is None


@pytest.mark.parametrize("section", ["offer", "event"])
def test_donor_flags_and_exact_deadline_remain_independent(section):
    r = board("nfl")[0]
    for name in ("stale", "started", "closed", "locked", "suspended", "cancelled", "canceled", "withdrawn", "disabled"):
        r[section][name] = False
        assert ge._donor_until(r, NOW) == NOW+300
        r[section][name] = True
        assert ge._donor_until(r, NOW) == 0
        r[section].pop(name)
    assert ge._donor_until(r, NOW+300) == 0


@pytest.mark.parametrize("missing", [None, "bad", False, {"offered": False, "ask": .15}])
def test_an_unoffered_leg_cannot_set_a_standard_price(missing):
    r = row(app="kalshi", over=2., under=2.)
    r["offer"]["over"]["ask"] = .42
    r["offer"]["under"]["ask"] = .61
    assert standard_line.both(r)
    assert standard_line.gap(r) == pytest.approx(abs(.42 / 1.03 - .5))
    r["offer"]["under"] = missing
    assert not standard_line.both(r)
    assert standard_line.gap(r) is None
    assert ge._two_sided_price(r, "kalshi") is None
