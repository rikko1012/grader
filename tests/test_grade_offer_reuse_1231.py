"""The fast paths must preserve the literal offered sides and the latest source clock."""
import pytest

import grade_every as ge
import standard_line
from tests.test_grade_every_1223 import NOW, hist, row


@pytest.mark.parametrize("order", ["older_first", "latest_first"])
def test_one_sided_replacement_still_retires_the_old_pair(monkeypatch, order):
    old = row(1, sport="nfl", stat="rec", app="fanduel", over=1.8, under=2.1)
    new = row(2, sport="nfl", stat="rec", app="fanduel", over=1.8, under=None)
    old["offer"].update(seen_at=NOW-60, revision="old")
    new["offer"].update(seen_at=NOW-20, revision="new")
    price = ge._two_sided_price
    looked_up = []

    def observe(rec, book):
        looked_up.append(rec["offer"]["revision"])
        return price(rec, book)

    monkeypatch.setattr(ge, "_two_sided_price", observe)
    read = ge.Read("nfl", "rec")
    for r in ((old, new) if order == "older_first" else (new, old)):
        read.add(r, NOW, shared=True)
    assert read.price(10.5) is None
    assert read._quotes[10.5]["fanduel"][:2] == (NOW-20, None)
    assert looked_up == ["old"]


@pytest.mark.parametrize("over,under", [(1.1, None), (None, 1.1), (1.1, 0.9)])
def test_view_passes_its_exact_offered_sides_to_the_estimate(monkeypatch, over, under):
    rec = row(1, sport="nfl", stat="rec", over=over, under=under, history=hist(14, 6, 13.))
    read = ge.Read("nfl", "rec")
    read.add(rec, NOW)
    expected = ge.chance(rec, read, NOW)
    chance, calls = ge.chance, []

    def record(r, evidence, now, *, _sides=None):
        calls.append(_sides)
        got = chance(r, evidence, now, _sides=_sides) if _sides is not None else chance(r, evidence, now)
        assert got == expected
        return got

    monkeypatch.setattr(ge, "chance", record)
    ge.view(rec, read, NOW)
    assert calls == [[s for s in ge.SIDES if rec["offer"][s]["offered"]]]


def test_build_and_extend_existing_standard_without_an_empty_pass(monkeypatch):
    calls, more = [], standard_line.Lines.more

    def observe(lines, rows):
        calls.append(len(rows))
        return more(lines, rows)

    monkeypatch.setattr(standard_line.Lines, "more", observe)
    read = ge.Read("nfl", "rec")
    for app in ("prizepicks", "underdog"):
        item = standard_line.entry(row(app=app, sport="nfl", stat="rec"))
        ge._standard({id(read): (read, [item])})
    assert read.lines.main == {"prizepicks": (10.5,), "underdog": (10.5,)}
    assert read.lines.at == ("prizepicks", 10.5)
    assert calls == [1, 1]
