"""Counts always include resolved receipts even when a trial cannot be evaluated."""

from scripts import opportunity_report as report
from forecast_feedback import opportunity as op
from sports.tests.test_workload_evidence_1214 import _batch, _page, NOW
import pytest


def case(i=1, *, status="played", confirm=True, actual=0, value=3, base=2, start=-1000):
    r = dict(
        event="match" + str(i),
        player="p1",
        period="full_game",
        stat="test",
        platform="test",
        version="row1",
        candidate_version="v1",
        offer="o" + str(i),
        line=1.5,
        baseline=base,
        sport="nba",
        candidate=value,
        start=op.iso(NOW + start),
        sides_offered=("over", "under"),
    )
    if value is None:
        r["missing"] = "short_history"
    outcome = dict(verified=confirm, status=status, actual=actual) if status else None
    return r, outcome


def test_before_and_after_tip_are_never_called_final_without_evidence():
    got = report.progress(
        [
            case(1, status=None, start=1),
            case(2, status=None, start=-90),
            case(3, status=None, start=-86400),
            case(4, status=None, start=0),
        ],
        NOW,
    )
    assert got["waiting_before_start"] == 1 and got["waiting_after_start"] == 3
    assert got["waiting_8h"] == 1 and got["played"] == got["void"] == got["events_played"] == 0
    assert not got["matched"] and got["latest_result"] is None


def test_unavailable_and_unconfirmed_are_different_and_count_only_once():
    got = report.progress(
        [
            case(1, value=None),
            case(2, value=None, confirm=False),
            case(3, confirm=False),
            case(4, status="void", actual=None),
            case(5, value=2),
            case(6, value=0),
        ],
        NOW,
    )
    assert got["selected"] == 6 and got["played"] == 5 and got["verified_played"] == 3
    assert got["timing_unconfirmed"] == 2 and got["void"] == 1
    assert got["abstained_played"] == 2 and got["matched"] == 2 and got["changed"] == 1
    assert got["verified_missing"] == {"short_history": 1} and got["events_played"] == 5
    assert got["events_matched"] == 2 and got["changed_events"] == 1
    assert sum(x["rows"] for x in got["by_result"]) == 6


def test_real_zero_tie_push_and_line_control():
    r, a = case(1, value=0, base=5, actual=0)
    r["line"] = 0.0
    q, b = case(1, value=6, base=5, actual=9)
    q["player"] = "p2"
    q["offer"] = "o2"
    e = report.paired_errors(
        [(r, a), (q, b), case(2, value=None), case(3, confirm=False), case(4, status=None)]
    )
    assert e["n"] == 2 and e["events"] == 1 and e["pushes"] == 1
    assert e["mae"] == {"line": 3.75, "candidate": 1.5, "baseline": 4.5}
    assert e["decisions"] == 1 and e["candidate_hits"] == 1 and e["baseline_hits"] == 1
    no_model = report.paired_errors([case(1, base=None, actual=3)])
    assert no_model["n"] == 1 and no_model["mae"]["baseline"] is None
    assert no_model["baseline_hits"] is None and no_model["decisions"] == 0
    assert not no_model.get("roi")
    assert report.paired_errors([])["mae"]["candidate"] is None


def test_offer_with_several_versions_is_counted_as_one_exact_offer_and_each_model():
    a, b = case()
    b["observed"] = op.iso(NOW - 200)
    got = report.progress(
        [
            (a, b),
            (dict(a, candidate_version="v2"), b),
            (dict(a, line=3.5), b),
            (dict(a, sides_offered=("under",)), b),
        ],
        NOW,
    )
    assert got["selected"] == 4 and got["unique_offers"] == 3 and got["events_played"] == 1
    assert got["latest_result"] == op.iso(NOW - 200)


def test_use_only_selected_identity_verified_native_receipts(tmp_path):
    _batch(tmp_path)
    p = _page(tmp_path, "nfl")
    proof = report.evaluate([p], now=NOW)
    assert proof["progress"]["selected"] == proof["selected"] == 2
    assert proof["progress"]["played"] == 2
    assert proof["groups"][0]["verified_matched"]["n"] == 2
    assert proof["groups"][0]["progress"] == proof["progress"]
    p["rows"][0]["result"]["revision"] = "another"
    with pytest.raises(ValueError, match="unmatched result"):
        report.evaluate([p], now=NOW)


def test_whole_sources_do_not_pool_models_or_sports_for_errors():
    row, resp = case()
    for k in op.GROUP:
        with pytest.raises(ValueError, match="mixed"):
            report.paired_errors([(row, resp), (dict(row, **{k: "different"}), resp)])


def test_no_50_50_credit_for_a_tie():
    result = report.paired_errors([case(1, value=1.5), case(2, base=1.5), case(3, value=1.1, base=1.9)])
    assert (
        result["n"] == 3
        and result["decisions"] == 1
        and result["candidate_hits"] == 1
        and result["baseline_hits"] == 0
    )
