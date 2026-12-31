"""Only facts checked on this exact JSON row at this exact board clock may be reused."""
import json

import pytest

import grade_every as ge
from tests.test_grade_every_1223 import NOW, body, hist, row


@pytest.mark.parametrize("sport", ["nba", "nfl", "nhl"])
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


@pytest.mark.parametrize("sport", ["nba", "nfl", "nhl"])
def test_comparison_keeps_its_own_earlier_deadline(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_STD_LINE", "1")
    primary = row(1, sport=sport, app="fanduel", over=1.8, under=2.1)
    primary["offer"].update(seen_at=NOW, expires_at=NOW + 60)
    early = row(2, sport=sport, app="draftkings", over=1.7, under=2.2)
    early["offer"].update(seen_at=NOW, expires_at=NOW + 5)
    late = row(3, sport=sport, app="betrivers", over=1.8, under=2.1)
    late["offer"].update(seen_at=NOW, expires_at=NOW + 30)
    closed = row(4, sport=sport, state="held")
    text = json.dumps({"novig_rows": [closed, early], "comparison_rows": [late]})
    original = ge.view
    checks = {}

    def observe(rec, read, now, **kwargs):
        if kwargs.get("_seen") is not None:
            checks[rec["offer"]["offer_id"]] = kwargs["_seen"][1]
        return original(rec, read, now, **kwargs)

    def run():
        proof = {}
        _, reads, _ = ge.build(sport, body(primary, sport=sport), now=NOW)
        result = ge._tail(text, sport, reads, NOW, proof)
        return result, proof

    monkeypatch.setattr(ge, "view", observe)
    actual = run()
    assert checks == {"o1": NOW + 60, "o2": NOW + 5, "o3": NOW + 30}
    records = json.loads(actual[0])
    assert records["novig_rows"][1]["scout"]["donor_until"] == NOW + 5
    assert records["comparison_rows"][0]["scout"]["donor_until"] == NOW + 30
    monkeypatch.setattr(ge, "view", lambda rec, read, now, **kwargs: original(rec, read, now))
    assert actual == run()


@pytest.mark.parametrize("delta", [-.001, 0, .001])
def test_nhl_comparison_rechecks_each_period_price_on_a_new_read(monkeypatch, delta):
    monkeypatch.setenv("SCOUT_STD_LINE", "1")
    due = NOW + 5
    when = due + delta
    props = dict(sport="nhl", stat="shots_on_goal", line=.5, period="first_period", over=1.8, under=2.1)
    primary = row(1, app="fanduel", **props)
    primary["offer"].update(seen_at=NOW, expires_at=NOW + 60)
    early, later, pulled = (row(i, app=app, **props) for i, app in enumerate(("novig", "sleeper", "splash"), 2))
    early["offer"].update(seen_at=NOW, expires_at=due)
    later["offer"].update(seen_at=NOW, expires_at=NOW + 30)
    pulled["offer"].update(seen_at=NOW, expires_at=NOW + 60, withdrawn=True)
    text = json.dumps({"novig_rows": [early], "comparison_rows": [pulled, later]})
    original, checks = ge.view, {}

    def observe(rec, read, now, **kwargs):
        if kwargs.get("_seen") is not None:
            checks[rec["offer"]["offer_id"]] = kwargs["_seen"][1]
        return original(rec, read, now, **kwargs)

    def run():
        funding = {}
        _, reads, _ = ge.build("nhl", body(primary, sport="nhl"), now=when)
        return ge._tail(text, "nhl", reads, when, funding), funding

    monkeypatch.setattr(ge, "view", observe)
    actual = run()
    expected = {"o1": NOW + 60, "o3": NOW + 30}
    if delta < 0:
        expected["o2"] = due
    assert checks == expected
    monkeypatch.setattr(ge, "view", lambda rec, read, now, **kwargs: original(rec, read, now))
    assert actual == run()
