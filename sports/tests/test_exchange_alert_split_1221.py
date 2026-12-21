"""Optional exchange prices never impersonate an unavailable player history."""

import json

import pytest

from sports.service import expansion_side_alerts


def _run(failures, history=()):
    prices = ["HttpError"] * len(failures)
    return {"history_run": {
        "finished_at": "2026-12-21T11:02:28Z", "records": 4472,
        "errors": list(history) + prices,
        "sources": {
            "fotmob": {"errors": list(history)},
            "exchanges": {"state": "budget", "errors": prices, "detail": {"failures": failures}},
        },
    }}


@pytest.mark.parametrize("sport,series", [("soccer", "KXLIGAMXGAME"), ("tennis", "KXATPMATCH")])
def test_only_exchange_failed(sport, series):
    run = _run([dict(venue="kalshi", series=series, status=429, held=False)])
    before = json.dumps(run)
    alert, = expansion_side_alerts(sport, run)
    assert alert["level"] == "warn" and alert["code"] == "expansion_exchange_prices_partial"
    assert alert["detail"]["failures"] == [dict(venue="kalshi", series=series, status=429)]
    assert json.dumps(run) == before


def test_equal_errors_keep_the_actual_history_failure_and_bound_exchange_details():
    state = _run([dict(venue="poly-tag", series="102448", status=503, error="secret")] * 12, ["HttpError"])
    history, prices = expansion_side_alerts("soccer", state)
    assert history["level"] == "warn" and history["code"] == "expansion_history_partial"
    assert history["detail"]["errors"] == ["HttpError"] and history["detail"]["records"] == 4472
    assert prices["detail"]["error_count"] == 12
    assert prices["detail"]["failures"] == [dict(venue="polymarket", status=503)]


def test_only_registered_series_and_statuses_reach_alerts():
    state = _run([dict(venue="kalshi", series="KXATPMATCH", status=True),
                  dict(venue="kalshi", series=["secret"], status="https://secret/"),
                  dict(venue="https://secret/", status=404), None],
                 ["HttpError:403:secret/path", "secret"])
    history, prices = expansion_side_alerts("soccer", state)
    assert "secret" not in json.dumps([history, prices])
    assert prices["detail"]["failures"] == [{"venue": "kalshi"}]


def test_unattributed_history_warning_and_budget_only_are_unchanged():
    state = _run([])
    assert not expansion_side_alerts("soccer", state)
    state["history_run"]["errors"] = ["HttpError"]
    alert, = expansion_side_alerts("soccer", state)
    assert alert["code"] == "expansion_history_partial"
    state["history_run"]["sources"] = None
    assert expansion_side_alerts("soccer", state) == [alert]
