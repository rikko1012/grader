from dataclasses import replace
import pytest
from gradecore.feature_trials import Signal, trial
from gradecore.paired_trials import DAY, Cohort, Offer, Outcome

C = Cohort("cs2", "kills", "12", "app", "standard", "model-1", "art", "stat", "no_push", "rules", "ledger")


def cases():
    rows = []
    outcomes = []
    for i in range(61):
        t = DAY * (1000 if i == 60 else 990)
        o = Offer(C, str(i), "m" + str(i // 4), "p" + str(i), 23.5, t + 7200, t + 60, t, 0.6)
        rows.append((o, [Signal("side", i % 2, t, "frozen-v1"), Signal("constant", 42, t, "p")]))
        outcomes.append(Outcome(o, 22 + 2 * (i % 2), t + 86400))
    return rows, outcomes


def last(rows, outcomes):
    return next(p for o, p in trial(rows, outcomes, ["side"]) if o.key == "60")


def test_history_only_paired_on_same_cases():
    rows, labels = cases()
    a = last(rows, labels)
    assert (a.prior_rows, a.prior_events) == (60, 15)
    assert a.extra < a.plain and a.reason is None
    assert a == last(rows[::-1], labels[:-1]) == last(rows, labels[:-1] + [replace(labels[-1], actual=28)])
    pairs = dict(
        (p.signal, p) for o, p in trial(rows, labels, ["constant", "other", "side"]) if o.key == "60"
    )
    assert pairs["constant"].reason == "constant_history" and pairs["other"].reason == "missing_feature"


@pytest.mark.parametrize(
    "issue",
    [
        "late",
        "same_day",
        "missing",
        "push",
        "unresolved",
        "different_artifact",
        "different_version",
        "same_event",
        "different_platform",
    ],
)
def test_one_unusable_outcome_is_left_out(issue):
    rows, r = cases()
    if issue in ("late", "same_day"):
        r[0] = replace(r[0], known=1000 * DAY + (1 if issue == "same_day" else 5000))
    elif issue == "missing":
        rows[0] = (rows[0][0], [])
    elif issue == "push":
        r[0] = replace(r[0], actual=23.5)
    elif issue == "unresolved":
        r = r[1:]
    else:
        if issue == "same_event":
            other = replace(rows[0][0], event=rows[-1][0].event)
        else:
            other = replace(rows[0][0], cohort=replace(C, **{issue.split("_")[1]: "change"}))
        rows[0] = (other, rows[0][1])
        r[0] = replace(r[0], offer=other)
    p = last(rows, r)
    assert p.prior_rows < 60 and p.reason is None and p.extra is not None      # the unusable one is left out, nothing waits


def test_no_duplicates_or_time_travel():
    rows, r = cases()
    with pytest.raises(ValueError):
        last(rows + rows[:1], r)
    with pytest.raises(ValueError):
        last(rows, r + r[:1])
    with pytest.raises(ValueError):
        last(rows[:-1], r)
    o, s = rows[0]
    with pytest.raises(ValueError):
        last([(o, [replace(s[0], available=o.at + 1)])] + rows[1:], r)
    with pytest.raises(ValueError):
        last([(o, s + s)] + rows[1:], r)
    with pytest.raises(ValueError):
        Signal("x", True, 10, "test")
    with pytest.raises(ValueError):
        Signal("x", float("inf"), 10, "test")
