"""Only facts checked on this exact JSON row at this exact board clock may be reused."""
import pytest

import grade_every as ge
from tests.test_grade_every_1223 import NOW, body, hist, row


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("delta", [-.001, 0, .001])
def test_primary_reuses_only_open_admitted_rows(monkeypatch, sport, delta):
    monkeypatch.setenv("SCOUT_STD_LINE", "1")
    due = NOW + 20
    current = row(1, sport=sport, history=hist(15, 5, 13.5))
    current["offer"].update(seen_at=NOW, expires_at=due)
    withdrawn = row(2, sport=sport, app="prizepicks")
    withdrawn["offer"].update(withdrawn=True)
    held = row(3, sport=sport, state="held")
    source = body(current, withdrawn, held, sport=sport)
    when = due + delta
    original = ge.view
    checked = []

    def observe(rec, read, now, **kwargs):
        if kwargs.get("_seen") is not None:
            checked.append(rec["offer"]["offer_id"])
        return original(rec, read, now, **kwargs)

    monkeypatch.setattr(ge, "view", observe)
    funding = {}
    actual, _, grades = ge.build(sport, source, now=when, funding=funding)
    assert checked == (["o1"] if delta < 0 else [])
    monkeypatch.setattr(ge, "view", lambda rec, read, now, **kwargs: original(rec, read, now))
    proof = {}
    expected, _, lines = ge.build(sport, source, now=when, funding=proof)
    assert (actual, grades, funding) == (expected, lines, proof)
