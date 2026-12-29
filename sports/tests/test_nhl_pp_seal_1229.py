"""Seal only previously verified first periods under the existing NHL finish limit."""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, nhl_sources
from sports.tests.test_nhl_pp_compact_1229 import timed, limit  # noqa: F401
from sports.tests.test_nhl_pp_facts_1227 import blocked, db  # noqa: F401
from sports.tests.test_nhl_pp_keep_1227 import clock  # noqa: F401
from sports.tests.test_nhl_pp_ready_1228 import _packed
from sports.tests.test_pp_nhl_period_research_1226 import attach


@pytest.mark.parametrize("seconds,done,midseal,finish,expect", [
    (8, 3.1, None, True, "all"),
    (6.24, 3.23, None, True, "all"),
    (6.24, 3.24, None, True, "none"),
    (8, 3.55, None, True, "none"),
    (8, 3.1, 3.56, True, "partial"),
    (6, 3.0, None, True, "none"),
    (8, 3.1, None, False, "none"),
])
def test_preverified_periods_under_pressure(db, monkeypatch, clock, seconds, done, midseal, finish, expect):
    offers = _packed(db)
    full = attach(db, offers)
    maximum = limit(full)
    monkeypatch.setattr(nhl_sources.Window, "single", blocked)
    original, digest = mr.attach, wire.digest
    monkeypatch.setenv("SPORTS_NHL_PP_FINISH_1229", str(int(finish)))
    clocks = []
    def observe(*args, **kwargs):
        clocks.append((args[4], args[5]))
        spare = kwargs["metrics"]["_nhl_pp_compact"]
        result = original(*args, **kwargs)
        assert len(spare) >= 2
        clock[0] = done
        return result

    with monkeypatch.context() as m:
        m.setattr(mr, "attach", observe)
        m.setenv("SPORTS_NHL_PP_SEAL_1229", "0")
        baseline = attach(db, offers, seconds=seconds, limit=maximum)
    original_rows = baseline["research_prices"][wire.PP]["other"]
    missing = {entry[0][wire.OFFER.index("offer_id")] for entry in original_rows if not entry[2]}
    assert len(missing) >= 2
    sealed = []
    def seal(data):
        result = digest(data)
        if (midseal and len(data) == 6 and isinstance(data[2],list) and isinstance(data[-1],dict)
                and data[2][wire.OFFER.index("offer_id")] in missing):
            sealed.append(1)
            if len(sealed) == 2:
                clock[0] = midseal
        return result

    clock[0] = 0
    monkeypatch.setattr(mr, "attach", observe)
    monkeypatch.setattr(wire, "digest", seal)
    monkeypatch.setenv("SPORTS_NHL_PP_SEAL_1229", "1")
    doc = attach(db, offers, seconds=seconds, limit=maximum)
    assert len(clocks) == 2 and clocks[0] == clocks[1] and clocks[0][1] == 3
    assert doc["counts"]["nhl_pp_box_reads"] == doc["counts"]["nhl_pp_detail_reads"] == 0
    assert limit(doc) <= maximum
    added = 0
    for before, after in zip(original_rows, doc["research_prices"][wire.PP]["other"], strict=True):
        assert before[:2] == after[:2] and (not before[2] or before == after)
        if not before[2] and after[2]:
            assert after[2][3]["scope"] == "first_period"
            added += 1
    assert added == {"all": len(missing), "none": 0, "partial": 1}[expect]
    assert "nhl_pp_1p_finish_logs" not in baseline["counts"]
    assert doc["counts"].get("nhl_pp_1p_finish_logs", 0) == added
    if expect == "all":
        assert doc["research_prices"] == full["research_prices"]
