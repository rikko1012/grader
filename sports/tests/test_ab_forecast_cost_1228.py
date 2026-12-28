"""Only definitive vetoes can skip a forecast. A timeout publishes no partial sample."""

from types import SimpleNamespace

import pytest

from sports import auto_build_results as ab
from sports import results_public as rp
from sports import store
from sports.model import shown
from sports.tests.test_auto_build_results_1215 import NOW, _prices, _seed


def _sample(con):
    sample = ab.Reliability("nfl", NOW, rp.BANDS)
    for row in reversed(rp.rows_for(con, "nfl")):
        sample.add(row)
    return sample


def test_only_original_price_vetoes_bypass_display_and_forecast_reads(monkeypatch):
    with store.opened() as con:
        valid = {
            _seed(con, book="prizepicks", player=1, oid="plain")[0].forecast_id,
            _seed(con, book="prizepicks", player=2, oid="explicit",
                  overrides={"sides": _prices(1., 1.)})[0].forecast_id,
            _seed(con, player=3, oid="neutral")[0].forecast_id,
        }
        _seed(con, player=4, oid="modified", overrides={"sides": _prices(.95, 1.04)})
        _seed(con, player=4, oid="later", fc_changes={"forecast_at": "2026-12-06T00:31:00Z"})
        _seed(con, player=5, oid="partial", book="prizepicks", overrides={"sides": _prices(None, 1.)})
        sample = _sample(con)
        read, display = ab._records, shown.as_shown_many
        forecasts, displays = [], []

        def trace(con, ids, kind, deadline, sample):
            if kind == "forecast":
                forecasts.extend(ids)
            yield from read(con, ids, kind, deadline, sample)

        def trace_display(ids):
            displays.extend(ids)
            return display(ids)

        monkeypatch.setattr(ab, "_records", trace)
        monkeypatch.setattr(shown, "as_shown_many", trace_display)
        result = sample.result(con)["auto_build"]
    assert result["audit"]["accepted"] == 3
    assert result["audit"]["rejected"] == {"price_terms": 2, "duplicate_prop": 1}
    assert set(forecasts) == set(displays) == valid and len(forecasts) == len(displays) == 3
    assert "progress" not in result["audit"]


def test_a_missing_neutral_forecast_still_counts_once(monkeypatch):
    with store.opened() as con:
        _seed(con, oid="valid")
        _seed(con, player=2, oid="bad", overrides={"sides": _prices(.9, 1.)})
        sample = _sample(con)
        con.execute("UPDATE records SET late=1 WHERE kind='forecast'")
        result = sample.result(con)["auto_build"]
    assert result["audit"]["rejected"] == {"missing_forecast": 1, "price_terms": 1}
    assert result["audit"]["accepted"] == 0 and not result["cells"]


@pytest.mark.parametrize("stage,forecasts,settlements", [
    ("displays", 0, 0), ("forecasts", 2, 1), ("proof", 1, 0), ("roster", 1, 0), ("outcome", 1, 1),
])
def test_timeout_reports_only_bounded_progress_for_actual_stage(monkeypatch, stage, forecasts, settlements):
    with store.opened() as con:
        _seed(con, oid="one")
        _seed(con, player=2, oid="two")
        _seed(con, player=3, oid="modified", overrides={"sides": _prices(.95, 1.04)})
        sample = _sample(con)
        now = [100.]
        monkeypatch.setattr(ab, "time", SimpleNamespace(monotonic=lambda: now[0]))

        def delayed(original):
            def run(*args, **kwargs):
                value = original(*args, **kwargs)
                now[0] += ab.SECONDS + .25
                return value
            return run

        if stage == "forecasts":
            read = ab._records

            def trace(con, ids, kind, deadline, sample):
                for index, row in enumerate(read(con, ids, kind, deadline, sample)):
                    if kind == "forecast" and index:
                        now[0] += ab.SECONDS + .25
                    yield row

            monkeypatch.setattr(ab, "_records", trace)
        elif stage == "roster":
            teams = ab._teams
            monkeypatch.setattr(ab, "_teams", lambda *args: delayed(teams(*args)))
        elif stage == "proof":
            monkeypatch.setattr(ab, "_profile", delayed(ab._profile))
        elif stage == "outcome":
            monkeypatch.setattr(ab, "_settled", delayed(ab._settled))
        else:
            monkeypatch.setattr(shown, "as_shown_many", delayed(shown.as_shown_many))
        result = sample.result(con)["auto_build"]
    audit = result["audit"]
    assert not result["cells"] and audit["accepted"] == 0 and audit["rejected"] == {"incomplete_read": 3}
    assert audit["failure"] == {"stage": stage, "type": "timeout"}
    assert audit["progress"] == {
        "offers": 3, "price_vetoes": 1, "forecast_candidates": 2, "display_ids": 2,
        "forecasts": forecasts, "settlements": settlements, "verified": settlements,
        "batches": 0, "elapsed_ms": ab.SECONDS * 1000 + 250,
    }
