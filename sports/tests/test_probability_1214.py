"""Probability study guards. This file requires neither member nor external data."""

import hashlib
import json
import math
from pathlib import Path

import pytest

from forecast_feedback import opportunity as op, tail_probability as tail
from scripts.probability_report import paired


def test_protocol_registration_and_parent():
    path = Path(__file__).parents[2] / "gradecore" / "verified_tail_1214.json"
    raw = path.read_text(encoding="utf-8")
    assert hashlib.sha256(raw.encode()).hexdigest() == tail.PROTOCOL
    protocol = json.loads(raw)
    assert protocol["parent"] == op.PROTOCOL
    assert protocol["registered"] == tail.REGISTERED


def _test_row(**kwargs):
    r = dict(
        sport="tennis",
        stat="aces",
        platform="underdog",
        period="full_game",
        event="e",
        line=3,
        variant="standard",
        sides_offered=["over", "under"],
        version="v",
        candidate_version="court",
        environment="production",
        baseline_at=op.iso(op.ts(tail.REGISTERED) + 100),
        candidate=3.2,
        baseline=3.7,
    )
    return dict(r, **kwargs)


def _row(**kwargs):
    return tail.attach(_test_row(**kwargs), (0.4, 0.4, 0.2), "match_simulation", lambda: (0.6, 0.2, 0.2))


def _result(n, verified=True):
    return dict(status="played" if n is not None else "void", actual=n, verified=verified)


def test_probability_panel_never_rewards_abstention_by_omission():
    row = _row()
    missing = _row(candidate=None, missing="no_draws", event="x")
    (x,) = paired(
        [
            (row, _result(4)),
            (row, _result(3)),
            (missing, _result(2)),
            (row, _result(3, False)),
            (row, _result(None)),
            (row, None),
        ]
    )
    assert x["automatic_release"] is False and x["raw_only"] is True
    assert x["excluded"] == dict(void=1, unconfirmed_time=1, pending=1)
    assert x["missing"] == dict(no_draws=1)
    assert x["baseline_captured"] == 6 and x["candidate_captured"] == 5
    panel = x["paired"]
    assert panel["events"] == 2 and panel["played"] == 3 and panel["pushes"] == 1 and panel["changed"] == 2
    a, b = panel["baseline"], panel["candidate"]
    assert a["n"] == b["n"] == 2 and a["at_half"] == 2 and b["at_half"] == 1
    assert b["brier"] == pytest.approx((0.25**2 + 0.5**2) / 2)
    assert b["brier_with_push"] == pytest.approx(
        ((0.4**2 + 0.2**2 + 0.2**2) + (0.6**2 + 0.2**2 + 0.8**2) + (0.4**2 + 0.6**2 + 0.2**2)) / 3
    )
    assert b["by_side_decile"]["over_70"]["hit"] == 1
    assert panel["candidate_minus_baseline"]["log_loss"]["ci95"] is not None
    assert paired([(missing, _result(2))])[0]["paired"]["candidate_minus_baseline"]["brier"]["mean"] == 0


def test_native_controls_keep_quotes_apart_and_count_extremes():
    row = _test_row(
        sport="nfl",
        stat="rec",
        raw_baseline_over=0.95,
        raw_baseline_push=0.04,
        raw_candidate_over=0.11,
        raw_candidate_push=0.09,
    )
    q = dict(
        sides=[
            dict(offered=True, side="over", multiplier=1.07),
            dict(offered=True, side="under", multiplier=0.96),
        ]
    )
    a, b = paired([(row, _result(4)), (dict(row, quote=q), _result(2))])
    assert a["paired"]["baseline"]["above_85"]["over"]["hit"] == 1
    assert a["paired"]["candidate"]["above_85"]["under"]["hit"] == 0
    assert a["paired"]["candidate_minus_baseline"]["brier"]["ci95"] is None
    assert b["paired"]["candidate"]["above_85"]["under"]["hit"] == 1
    assert b["multipliers"] == dict(over="1.07", under="0.96")
    bad = dict(row, raw_candidate_over=None)
    assert paired([(bad, _result(4))])[0]["paired"]["changed"] == 0
    with pytest.raises(ValueError):
        paired([(dict(row, version="research:x"), _result(4))])


def test_uncapped_scores_do_not_replace_primary_or_mix_versions():
    row = tail.attach(
        _test_row(sport="cs2", stat="kills", line=3.5), (0.9, 0.1, 0), "rounds_normal", lambda: (0.99, 0.01, 0)
    )
    (panel,) = paired([(row, _result(2))])
    assert panel["paired"]["candidate"]["brier"] == pytest.approx(0.78**2)
    assert panel["uncapped_diagnostic"]["candidate"]["brier"] == pytest.approx(0.99**2)
    assert panel["cap_effect_on_baseline"]["candidate_minus_baseline"]["brier"]["mean"] == pytest.approx(
        0.9**2 - 0.78**2
    )
    for field in op.GROUP:
        with pytest.raises(ValueError):
            paired([(row, None), (dict(row, **{field: "other"}), None)])
    for changes in (
        dict(raw_baseline_over=0.76),
        dict(tail_protocol="fake"),
        dict(raw_candidate_push=0.5),
        dict(sides_offered=["over"]),
        dict(environment="non_production"),
        dict(promotional=True),
    ):
        with pytest.raises(ValueError):
            paired([(dict(row, **changes), None)])


def test_probability_guard_never_backdates_or_guesses():
    def nope():
        raise AssertionError("should not be evaluated")

    for args in (
        dict(sides_offered=["under"]),
        dict(variant="demon"),
        dict(promotional=True),
        dict(baseline_at=op.iso(op.ts(tail.REGISTERED) - 1)),
        dict(version="research:minutes"),
    ):
        row = _test_row(**args)
        assert tail.attach(row, (0.6, 0.2, 0.2), "trial", nope) == row and "tail_protocol" not in row
    for invalid in [
        (None, None, None),
        (0.6, 0.5, 0),
        (0.5, 0.501, -0.001),
        (0.0, 0.0, 1.0),
        (float("nan"), 0.6, 0.4),
    ]:
        row = tail.attach(_test_row(), invalid, "trial", nope)
        assert row["tail_missing"] and "raw_candidate_over" not in row
    row = tail.attach(_test_row(), (0.4, 0.4, 0.2), "trial", lambda: (1.0, 0.0, 0.0))
    (group,) = paired([(row, _result(2))])
    assert group["paired"]["candidate"]["log_loss"] == pytest.approx(-math.log(1e-15))


def test_native_mass_transform_keeps_gaps_and_matches_mean():
    mass = [0, 0.4, 0, 0.1, 0, 0.5, 0]
    for tgt in (1.0, 1.0001, 1.35, 3.2, 4.9, 4.99999999, 5):
        new = tail.tilt(mass, tgt)
        assert sum(new) == pytest.approx(1.0)
        assert sum(i * p for i, p in enumerate(new)) == pytest.approx(tgt, abs=1.1e-8)
        assert all(p == 0 for i, p in enumerate(new) if mass[i] == 0)
    for tgt in (float("nan"), -1, 5.001):
        with pytest.raises(tail.Missing):
            tail.tilt(mass, tgt)
    for bad in ([0.4, 0.5], [0, -0.1, 1.1], [], [0.5, None]):
        with pytest.raises(tail.Missing):
            tail.tilt(bad, 1)


@pytest.mark.parametrize("line", [0, 1, 1.5, 3, 7.5, 45, 98])
def test_integer_and_half_lines_agree_with_count_laws(line):
    a, b, c = tail.count(2.0, 0.0, line)
    assert a + b + c == pytest.approx(1.0)
    assert c == pytest.approx(math.exp(-2) * 2**line / math.factorial(line) if int(line) == line else 0)
    x, y, z = tail.count(3.0, 1.0, line)
    assert x == pytest.approx(0.75 ** (math.floor(line) + 1))
    assert x + y + z == pytest.approx(1.0)
    assert z == pytest.approx(0.25 * 0.75**line if int(line) == line else 0)
    if line % 1:
        assert tail.normal(13, 1.8, line)[2] == pytest.approx(0)


def test_series_pairing_and_map_count_mixture():
    counts = [4] * 10
    o = tail.league(counts, 2.25, "123", 3, 9, 7.5)
    assert o == pytest.approx(
        tuple(0.75 * a + 0.25 * b for a, b in zip(tail.count(8, 0, 7.5), tail.count(12, 0, 7.5)))
    )
    series = [(n, i, 2, 3 + n, 1) for i in (1, 2) for n in range(6)]
    assert sum(tail.dota(series, 8.0, 7.5)) == pytest.approx(1.0)
    for invalid in (series[:-1], series + series[:1], [(0, 1, 1, 3, 1)] + series[1:]):
        with pytest.raises(tail.Missing):
            tail.dota(invalid, 8, 7.5)


def test_tennis_empirical_and_soccer_minutes_mixture():
    assert tail.from_counts({1: 7, 2: 12, 4: 1}, 2) == pytest.approx((0.05, 0.35, 0.60))
    obs = [(0, "a", 1, 45), (1, "b", 2, 90), (2, "c", 1, 45)]
    expected = tail.soccer(obs, [(90, 1), (45, 3)], 2.5, 2)
    assert expected == pytest.approx(
        tuple(0.25 * a + 0.75 * b for a, b in zip(tail.count(4, 0, 2), tail.count(2, 0, 2)))
    )
    with pytest.raises(tail.Missing):
        tail.soccer(obs, [(120, 1)], 2.5, 2)
