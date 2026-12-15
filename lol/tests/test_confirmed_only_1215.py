"""An unavailable model response cannot move a forecast's last confirmed time."""

from datetime import UTC, datetime, timedelta

import pytest

from lol.center import forecast, slips
from lol.tests.test_audit1215_lolcenter import _board_rows, con  # noqa: F401
from lol.tests.test_consolidation import _future_world


@pytest.mark.parametrize(
    "reason",
    [
        "lpf-1 answer unavailable this cycle (the last saved lpf-1 forecast stands)",
        "so-1 offsets unavailable this cycle (the last saved forecast stands)",
        "series started - no new pre-match forecast",
    ],
)
def test_skips_never_renew_a_previous_forecast(con, tmp_path, monkeypatch, reason):  # noqa: F811
    monkeypatch.setenv(forecast.CONFIRM_FLAG, "1")
    db, _, _ = _future_world(con, tmp_path, monkeypatch)
    first = datetime.now(UTC).replace(microsecond=0)
    assert forecast.run(con, db, now=first)["saved"] == 1
    old = forecast.confirmations(con)
    assert old
    previous = forecast.forecast_one
    monkeypatch.setattr(forecast, "forecast_one", lambda *a, **kw: {"skip": reason})
    retry = first + timedelta(minutes=30)
    later = first + timedelta(seconds=forecast.CONFIRM_MAX_AGE_S + 60)
    forecast.run(con, db, now=retry)
    assert forecast.confirmations(con) == old
    assert _board_rows(con, now=retry)[0][1]
    assert _board_rows(con, now=later)[0][1:] == (None, None, None)
    legs, reasons = slips.candidates(con, "underdog", preview=True, now=later)
    assert not legs and any("re-confirmed" in row for why in reasons.values() for row in why)
    monkeypatch.setattr(forecast, "forecast_one", previous)
    assert forecast.run(con, db, now=later).get("unchanged") == 1
    assert _board_rows(con, now=later)[0][1]


def test_invalid_or_future_confirmation_cannot_extend_freshness():
    now = datetime.now(UTC)
    for stamp in ("not a timestamp", (now + timedelta(minutes=20)).isoformat()):
        assert forecast.unconfirmed({"underdog|x": stamp}, "underdog", "x", now)
