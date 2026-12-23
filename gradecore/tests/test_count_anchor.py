import math
from dataclasses import replace
import pytest
from gradecore.count_anchor import Anchor, Distribution, MatchPrice, lattice, replay
from gradecore.paired_trials import DAY, Cohort, Offer, Outcome

C = Cohort("cs2", "kills", "12", "app", "standard", "m1", "model", "perf-cm2", "p", "rules", "ledger")


def test_alternates_share_one_mass_and_pairs_do_not_force_a_push():
    d = lattice([0, 10, 10, 10.5])
    assert d.mean == pytest.approx(7.625)
    assert d.split(10) == (0.125, 0.25, 0.625)
    assert d.over(10) == pytest.approx(1 / 3)
    assert d.split(10.5) == (0.125, 0.875, 0)
    assert d.over(11.5) == 0
    assert d.over(10**12) == 0
    assert lattice([2, 2]).over(2) is None
    ps = [d.over(v / 2) for v in range(28)]
    assert ps == sorted(ps, reverse=True)
    for vals in [(), (1.0, 1.0), (math.nan,), (-1, 2)]:
        with pytest.raises(ValueError):
            Distribution(vals)
    for z in [float("nan"), float("inf"), True, -1]:
        with pytest.raises(ValueError):
            d.over(z)
    for z in [[], [float("nan")], [1e20]]:
        with pytest.raises(ValueError):
            lattice(z)


def cases():
    rows, labels = [], []
    for i in range(61):
        t = DAY * (1000 if i < 60 else 1002)
        o = Offer(
            C, str(i), "m" + str(i // 4), "p" + str(i), 26.5, t + 7200, t + 60, t, 0.6, 0.6, 27.2 + i % 3
        )
        odds = MatchPrice(
            o.event, "t", "book", "own", 0.53, 1.90, 1.97, t, t + 5, t - 100, True, False, False, True
        )
        rows.append(Anchor(o, 15 + i, i % 5 + 1, 0.5, t, "t", odds))
        labels.append(Outcome(o, 25 + i % 4, t + DAY))
    return rows, labels


def run(rows, labels):
    return next((b, c, d) for a, b, c, d in replay(rows, labels) if a.row.key == "60")


def test_warmup_one_main_line_prior_results_only_and_missing_moneyline():
    rows, labels = cases()
    replace(rows[0], row=replace(rows[0].row, cohort=replace(C, route="perf-cm3")))        # the same projection with a chance step
    with pytest.raises(ValueError):
        replace(rows[0], row=replace(rows[0].row, cohort=replace(C, route="perf-3")))
    ans = run(rows, labels)
    assert ans[0].mean == 26.5 and all(z is not None for z in ans)
    assert ans == run(rows, labels[:-1]) == run(rows[::-1], labels[::-1])
    assert all(z is not None for z in run(rows, [replace(labels[0], known=1002 * DAY)] + labels[1:]))   # 59 results: no wait
    assert run(rows, labels[:1]) == (None, None, None)                                                  # one result fits nothing
    short = run([replace(rows[0], price=None)] + rows[1:], labels)                                      # one price missing
    assert short[:2] == ans[:2] and short[2] not in (None, ans[2])                                      # the other 59 fit it
    assert run(rows[:-1] + [replace(rows[-1], price=None)], labels) == (*ans[:2], None)                 # its own price missing
    a = rows[-1]
    with pytest.raises(ValueError):
        run(rows + [replace(a, row=replace(a.row, key="other", line=25.5))], labels)
    for kw in [
        dict(rank=True),
        dict(rank=0),
        dict(maps=0),
        dict(known=a.row.at + 1),
        dict(concentration=math.nan),
        dict(row=replace(a.row, cohort=replace(C, variant="goblin"))),
    ]:
        with pytest.raises(ValueError):
            replace(a, **kw)
    with pytest.raises(ValueError):
        run(rows, labels + labels[:1])


def test_market_residual_requires_compatible_match_and_independent_model():
    rows, _ = cases()
    a = rows[0]
    assert a.features(True)[-1] == pytest.approx(1.97 / 3.87 - 0.53)
    for kw in [
        dict(event="x"),
        dict(team="other"),
        dict(settlement_verified=False),
        dict(raw_win=True),
        dict(available=a.row.at + 1),
        dict(independent_at=a.row.at + 1),
        dict(win_price=1.1),
        dict(exchange=True, liquid=False),
        dict(bookmaker="app"),
        dict(market_free=False),
        dict(checked=a.row.at - 1801),
        dict(loss_price=float("nan")),
    ]:
        assert replace(a, price=replace(a.price, **kw)).features(True) is None
