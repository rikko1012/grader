"""Line trials keep legitimate moves without changing the original offer comparison."""
import pytest

from forecast_feedback import line_worker, opportunity as op, price_fit
from scripts import opportunity_report as report


DAY = int(op.ts("2026-12-18T00:00:00Z"))
NOW = DAY + 14400


def record(i, line=22.5, *, sport="nba", actual=24, confirmed=True, **changes):
    t = DAY + 60 * i
    row = dict(sport=sport, stat="points" if sport == "nba" else "rec", player="p", event="e",
               period="full_game", platform="prizepicks", variant="standard", line=line,
               offer="one", revision=str(i), first_observation=True, protocol=op.PROTOCOL,
               environment="production", baseline=22., raw_baseline_over=.48, candidate=23.,
               raw_candidate_over=.51, version="sm-1:artifact", candidate_version="role:v",
               baseline_at=op.iso(t), baseline_forecast_id=f"baseline{i}",
               sides_offered=["over","under"], issued=op.iso(t+1), forecast_at=op.iso(t),
               start=op.iso(DAY+3600), known=op.iso(t-1))
    row.update(changes)
    sealed = op.iso(t+2)
    body = dict(registered=op.REGISTERED, sealed=sealed, forecasts=[row])
    result = {k:row[k] for k in op.IDENTITY + ("line","issued","protocol","version",
                                                "candidate_version","baseline_forecast_id")}
    result.update(status="played", actual=actual, sealed=sealed, scheduled_start=row["start"],
                  scheduled_start_changed=False, timing_unresolved=not confirmed,
                  actual_start=dict(not_started_seen_at=op.iso(t+10)), available=op.iso(DAY+7200))
    return dict(batch=f"b{i}", digest=op.digest(body), sealed=sealed, row=row, result=result,
                seq=0, count=1, registered=op.REGISTERED, settled_at=op.iso(DAY+7500))


def evaluate(*records):
    page = dict(status="ok", sport=records[0]["row"]["sport"], basis="production", protocol=op.PROTOCOL,
                rows=list(reversed(records)), next=None)
    return report.evaluate([page], now=NOW)


def trial(i):
    point = dict(point=23.75, over=.58, push=0)
    return dict(count_distribution=dict(point, day=DAY, n=80, events=20, source="a"*64,
                                         version=line_worker.COUNT_VERSION),
                price_law=dict(as_of=DAY+60*i, target_lock=DAY+3600, prices=[], source="b"*64,
                               version=price_fit.VERSION,
                               families=0, exact=0, opportunity=True, prior=point, prediction=point,
                               reason="no_price"))


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_native_move_survives_in_distribution_only(sport):
    def make(*a, **kw):
        return record(*a, sport=sport, **kw)

    first = make(1)
    moved = make(2, 23.5, **trial(2))
    result = evaluate(first, moved, make(3, 23.5, **trial(3)),
                      make(4, 22.5, **trial(4)), make(5, 24.5, first_observation=False),
                      make(6, 25.5, variant="demon"), make(7, 26.5, promotional=True),
                      make(8, 27.5, sides_offered=["over"]), make(9, 28.5, confirmed=False))
    assert result["selected"] == 1 and result["excluded"]["later_revision"] == 5
    expected = evaluate(first)["groups"][0]
    g, = result["groups"]
    for key in ("price_law", "count_distribution"):
        d = g.pop(key)
        assert d["eligible"] == 3
        assert d["counts"]["later_offer"] == 2
        assert d["counts"]["pending_void_or_unverified"] == 1
        assert d["comparisons"]["all"]["point"]["n"] == 2
        assert d["comparisons"]["all"]["point"]["adjusted"] == 1
        assert d["comparisons"]["first_player_event"]["point"]["adjusted"] == 0
    assert g == expected


def test_new_line_must_match_its_own_settlement_and_first_actual():
    first = record(1)
    moved = record(2, 23.5, **trial(2))
    moved["result"]["revision"] = first["row"]["revision"]
    with pytest.raises(ValueError, match="unmatched result"):
        evaluate(first, moved)
    with pytest.raises(ValueError, match="conflicting results"):
        evaluate(first, record(3, 24.5, actual=25, **trial(3)))


def test_native_move_does_not_mix_book_or_candidate_version():
    g = evaluate(record(1), record(2, 23.5, **trial(2)),
                 record(3, 23.5, platform="underdog", variant="balanced", **trial(3)),
                 record(4, 23.5, candidate_version="role:b", **trial(4)))["groups"]
    assert {(s["platform"],s["candidate_version"]):s["count_distribution"]["eligible"] for s in g} == {
        ("prizepicks","role:v"):2, ("prizepicks","role:b"):1, ("underdog","role:v"):1}


def test_seal_must_precede_target_and_source_locks_in_signed_export():
    # The provider closes the target between issue and seal, even though
    # the canonical tip is later. No verified source price is required to
    # exercise the target clock on the independent role distribution.
    annotations = trial(2)
    annotations["price_law"]["target_lock"] = DAY+122
    with pytest.raises(ValueError, match="lock"):
        evaluate(record(1), record(2, 23.5, **annotations))
    price = trial(3)["price_law"]
    price.update(prices=[("book", "book", 23.5, .5, DAY+159, DAY+160, DAY+182)],
                 families=1, exact=1)
    with pytest.raises(ValueError, match="lock"):
        evaluate(record(1), record(3, 23.5, price_law=price))


def test_old_price_version_stays_distinct():
    previous = "price-law-1@a056223064e52b509712"
    assert price_fit.VERSION != previous
    old = trial(1)["price_law"]
    old.pop("target_lock")
    old["version"] = previous
    g, = evaluate(record(1, price_law=old), record(2, 23.5, **trial(2)))["groups"]
    assert g["price_law"]["counts"]["other_version"] == 1
    assert g["price_law"]["eligible"] == 1
