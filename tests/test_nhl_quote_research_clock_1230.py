"""An expired hockey quote can no longer schedule a second empty research rebuild."""
from types import SimpleNamespace

import pytest

import league_ready as ready
import workspace_newsports as web


@pytest.mark.parametrize("remaining, expected", [
    (None, None),
    ({"period_until": 1090}, 1090),
    ({"period_until": 1050}, 1050),
    ({"period_until": 1045}, 1045),
    ({}, 1060),
])
def test_retiring_the_quote_removes_only_its_own_clock(monkeypatch, remaining, expected):
    clock = [1031.]
    monkeypatch.setattr(web, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(web, "_bind_portraits", lambda *a: None)
    monkeypatch.setenv("SCOUT_NS_RESEARCH_SYNC_1228", "1")

    def quote(until, receipt, shown):
        rec = {"history": {"l10": {"n": 10}}, "offer": {"line": 1.5}}
        if receipt is not None:
            rec["history_until"] = shown
        return {"rec": rec, "row": receipt or {}, "until": until}

    k, other = ("prizepicks", "removed"), ("prizepicks", "kept")
    index = {k: quote(1030, {"period_until": 1050}, 1030),
             other: quote(1180, remaining, 1060)}
    original = dict(at=1000., built_at=1000., index=index, body=b'old', hold_rev=5, price_due=1030.,
                    quote_until=1030., history_until=min(1050, expected or 1050), good_until=1030.,
                    props={}, left={}, feeds={"prizepicks": {"state": "ok"}}, coverage={}, etag="original")
    monkeypatch.setattr(web, "_SNAP", {"nhl": original})
    srv = SimpleNamespace()
    new = web._retire_quotes(srv, "nhl")
    assert new is not original and new["hold_rev"] != 5 and new["etag"] is None
    assert new["index"] == {other: index[other]}
    assert new["price_due"] == 1180 and new["quote_until"] == new["good_until"] == 1030
    assert new.get("history_until") == expected
    assert ready._hard("nhl", new) == min(expected or 1180, 1000 + web.SNAPSHOT_MAX_AGE_S)
    assert original["index"][k]["row"]["period_until"] == 1050
    if not expected or expected > 1050:
        clock[0] = 1051
        assert web._retire_periods(srv) is new


def test_surviving_quote_still_bounds_the_board():
    assert ready._hard("nhl", {"built_at": 1000, "price_due": 1032, "history_until": 1050}) == 1032
