from dataclasses import replace
import numpy as np
import pytest
from gradecore.market_snapshot import Market, Quote, consensus
from gradecore.paired_trials import Cohort, Offer, Outcome, replay, _empirical, DAY

C = Cohort(
    "cs2", "kills", "12", "prizepicks", "standard", "1", "a", "cm", "Over | no push", "standard-bo3", "held"
)
T = 20000 * DAY


def row(i, *, cohort=C, priced=False, **changes):
    at = T + i * 1200
    line = 20.5 + i % 6
    c = 0.65 if i % 2 else 0.40
    o = Offer(
        cohort, str(i), str(i // 4), "p" + str(i), line, at + 1000, at, at - 1, c, c, line + (c - 0.5) * 15
    )
    o = replace(o, **changes)
    if priced:
        key = Market(
            cohort.sport,
            o.event,
            o.player,
            cohort.stat,
            cohort.scope,
            o.line,
            cohort.variant,
            cohort.settlement,
        )
        a = Quote(key, "fanduel", o.at - 8, o.at - 1, T - 1000, 1.77, 2.1, True, True)
        b = replace(a, platform="bovada", over=1.8)
        o = replace(o, market=consensus(key, cohort.platform, o.at, [a, b]))
    return o


def corpus(n=60, priced=False):
    os = [row(i, priced=priced) for i in range(n)]
    return os, [Outcome(o, int(o.line) + int(i % 3 == 0), o.start + 99) for i, o in enumerate(os)]


def test_priors_by_availability_and_event_not_by_event_date():
    os, rs = corpus()
    probe = row(100)

    def result(rows, o=probe):
        return list(replay(os + [o], rows))[-1][1]

    r = result(rs)
    assert r["calibrated"].prior_events == 15
    assert r["calibrated"].prior_offers == 60
    assert r["statistical"].p == probe.control
    assert r["market"].why == r["market_residual"].why == "no_market"
    assert r["line_residual"].mu is not None
    assert all(0 < r[k].p < 1 for k in ("empirical_line", "line_residual", "calibrated"))
    late = result(rs[:-1] + [replace(rs[-1], known=T + DAY)])["calibrated"]
    assert late.prior_offers == 59 and late.p is not None                      # known too late: left out, nothing waits
    first = result(rs[:5])["calibrated"]                                       # 5 results move the live chance a little
    assert first.prior_offers == 5 and abs(first.p - probe.control) < 0.12
    assert result(rs[:1])["calibrated"].why == "warmup"                        # one result has no slope to fit
    assert result(rs, replace(probe, event=os[0].event))["calibrated"].prior_offers == 56
    assert result(rs + [Outcome(probe, 80, probe.start + 5)]) == r
    assert result(rs[::-1]) == r


def test_mature_pairs_get_distinct_rivals_and_synthetic_realistic_ablations():
    os, rs = corpus(priced=True)
    probe = row(101, priced=True)
    A = dict(replay(os + [probe], rs))[probe]
    assert set(A) == {
        "market",
        "statistical",
        "hybrid",
        "market_residual",
        "calibrated",
        "empirical_line",
        "line_residual",
    }
    assert all(x.why is None and 0 < x.p < 1 for x in A.values())
    assert A["market"].p < A["hybrid"].p < A["statistical"].p
    assert A["market_residual"].p != A["market"].p
    B = replace(probe, count_mean=None, independent=None)
    prices = dict(replay(os + [B], rs))[B]
    assert prices["market"].p == A["market"].p
    assert prices["hybrid"].why == prices["market_residual"].why == "no_independent"
    with pytest.raises(ValueError):
        replace(probe, market=os[0].market)


@pytest.mark.parametrize("key", tuple(vars(C)))
def test_no_lending_across_other_books_versions_or_routes(key):
    os, rs = corpus()
    probe = row(121, cohort=replace(C, **{key: "other"}))
    assert dict(replay(os + [probe], rs))[probe]["calibrated"].prior_offers == 0


def test_repeat_revisions_bad_timestamps_invalid_masses_rejected():
    o = row(20)
    for kw in (
        {"known": o.at + 1},
        {"at": o.start},
        {"control": True},
        {"independent": 1.001},
        {"line": float("nan")},
        {"event": ""},
        {"player": ""},
        {"known": None},
        {"count_mean": -1},
    ):
        with pytest.raises(ValueError):
            replace(o, **kw)
    with pytest.raises(ValueError):
        Outcome(o, 47, o.start)
    with pytest.raises(ValueError):
        Outcome(o, 1.5, o.start + 3)
    with pytest.raises(ValueError):
        list(replay([o, replace(o, key="other")], []))
    with pytest.raises(ValueError):
        list(replay([o, replace(o, line=10.0)], []))
    r = Outcome(o, 1, o.start + 1)
    with pytest.raises(ValueError):
        list(replay([o], [r, r]))
    with pytest.raises(ValueError):
        list(replay([], [r]))


def test_rounding_and_push_mass_are_explicit():
    assert _empirical(np.array([-1, 0, 0, 1]), 12, 0) == (0.5, 12.0)
    assert _empirical(np.array([0]), 12, 0) == (None, 12.0)
    assert _empirical(np.array([-1, 0, 1]), 0, 0) == (0.75, 0)
    assert _empirical(np.array([-0.5, 0.5, 0.5, 0.5]), 12.5, 0) == (0.7, 12.5)
    os, r = corpus()
    p = row(160)
    ties = replace(os[-1], line=23)
    assert dict(replay(os[:-1] + [ties, p], r[:-1] + [Outcome(ties, 23, ties.start + 5)]))[p]["line_residual"].prior_offers == 59
