"""mb-1 (sports SPORTS_MARKET_GRADE) on the hub records (workspace_sports.record_of): the side and letter come from the
sports quote's x, the shown chance is the book price, both numbers ride in scout.basis, untested stats stake 0U, and a
quote with no Grader forecast (secondary markets) still shows its side. A quote without x.mb is unchanged."""
import copy

import pytest

import workspace_sports
from tests.workspace_other_fixture import nba_board


def _mb_x(gr="A", ln="under", pm=0.62, mo=0.47, ms="over", mz=False, mx=False):
    x = {"ln": ln, "pl": pm, "v": "cf-2", "n": 3, "c": None, "cw": [], "gr": gr, "gp": "sports-gp-1", "mb": "mb-1",
         "pm": pm, "mn": 3, "mo": mo, "ms": ms}
    if mz:
        x["mz"] = 1
    if mx:
        x["mx"] = 1
    return x


def _rec(x=None, forecast=True, stat=None):
    doc, view = nba_board()
    m = copy.deepcopy(next(r for r in doc["markets"] if r["n"] == "Reed Lean"))
    if stat:
        m["st"] = stat
    q = m["q"][0]
    if x is not None:
        q["x"] = x
    if not forecast:
        q.pop("f", None)
        q.pop("lr", None)
    return workspace_sports.record_of("nba", doc, m, q, view)[0]


@pytest.fixture(autouse=True)
def _ua(monkeypatch):
    monkeypatch.delenv("SCOUT_UNITS_ALL", raising=False)


def test_no_mb_key_is_todays_record():
    s = _rec()["scout"]
    assert "basis" not in s and s["side"] == "over" and s["grade"] == "B"


def test_market_side_chance_letter_and_both_numbers():
    s = _rec(_mb_x(mx=False))["scout"]
    assert (s["side"], s["grade"], s["p_side"]) == ("under", "A", 0.62)
    assert s["basis"] == {"rule": "mb-1", "book_p": 0.62, "book_sources": 3, "model_p": 0.47, "model_side": "over",
                          "capped": False, "staked": False}
    # Codex decision 2026-12-02: every mb-1 row is 0U - even a snapshot x that lost its mz flag never re-stakes via ua-1
    assert s["units"] == 0 and s["units_model"] == 0 and s["hold"] is None and "0U" in s["stake_reason"]


def test_untested_stat_shows_the_letter_at_zero_units():
    s = _rec(_mb_x(mz=True), stat="pra")["scout"]
    assert (s["side"], s["grade"], s["units"], s["units_model"]) == ("under", "A", 0, 0)
    assert s["basis"]["staked"] is False and "0U" in s["stake_reason"] and "0U" in s["validation"]["detail"]


def test_secondary_market_without_forecast_keeps_its_side():
    r = _rec(_mb_x(mo=None, ms=None, mz=True), forecast=False, stat="pra")
    s = r["scout"]
    assert (s["side"], s["grade"], s["p_side"], s["units"]) == ("under", "A", 0.62, 0)
    assert s["basis"]["model_p"] is None and s["hold"] is None


def test_lean_letter_is_zero_units_too():
    s = _rec(_mb_x(gr="Lean", pm=0.52))["scout"]
    assert (s["grade"], s["units"]) == ("Lean", 0)
