"""Negative controls and prospective checks against the same soccer adapter."""

from datetime import datetime, timezone

import pytest

from scripts import grading_soccer as gs


def _time(day, hour=12, minute=0):
    return datetime(2026, 10, day, hour, minute, tzinfo=timezone.utc).isoformat()


def _pid(p=1):
    return "soccer:player:espn:" + str(p)


def _event(day):
    return "soccer:espn:eng.1:%d:%d" % (day, day)


def _fixture(days=(1, 2, 3, 4)):
    rows = []

    def add(kind, rev, at, **props):
        rows.append(
            (
                "eng.1",
                rev,
                len(rows) + 1,
                dict(league="soccer", event_id=event, kind=kind, known_at=at, observed_at=at, **props),
            )
        )

    for d in days:
        event = _event(d)
        add("event", 1, _time(d, 7), status="scheduled", start_utc=_time(d), start_source="espn")
        add("event", 2, _time(d, 15), status="final", start_utc=_time(d), start_source="espn")
        for p in range(1, 5):
            yes = (p + d) % 3 != 0
            add(
                "context",
                1,
                _time(d, 11),
                context_kind="starter",
                subject_id=_pid(p),
                source="espn",
                present="yes" if yes else "no",
                status="source_listed",
            )
            for stat, value in (
                ("minutes", 90 - p if yes else 22 + p),
                ("shots", p % 3),
                ("passes_attempted", p * 14),
            ):
                add(
                    "stat",
                    1,
                    _time(d, 14),
                    stat=stat,
                    unit="minutes" if stat == "minutes" else "count",
                    value=value,
                    participant_type="player",
                    participant_id=_pid(p),
                    source_ref=str(d),
                    source="espn" if stat == "shots" else "fotmob",
                    scope="regulation",
                    includes_overtime="no",
                    participation="played",
                    final=True,
                )
    return rows


def _offer(**extra):
    return (
        dict(
            sport="soccer",
            competition="eng.1",
            event_id=_event(4),
            player_id=_pid(),
            platform="underdog",
            stat="shots",
            model_version="expansion-count-predictive-v1.1",
            identity_ok=True,
            offer_revision="rev",
            line=1,
            offer_key="key",
            scope="full_game",
            history_scope="regulation",
            made_at=_time(4, 11, 12),
            start=_time(4),
        )
        | extra
    )


def _target(rows, day, p=1, stat="shots"):
    return next(
        r
        for r in rows
        if r[3]["event_id"] == _event(day)
        and r[3].get("stat") == stat
        and r[3].get("participant_id") == _pid(p)
    )


def test_pair_forecast_and_censor_future():
    past = _fixture()
    a = gs.Evidence(reversed(past))
    out = a.forecast(_offer())
    assert out["prior_n"] == 3 and out["training_n"] == 8
    assert 0 < out["projection"] < 5 and 0 < out["p_over"] < 1 and 0 < out["p_push"] < 1
    assert out["scope_basis"] == "count_v1_1_domestic_regulation"
    assert out["features"]["starter"] == 1 and out["rate_per_90"] == 90 * out["rate_per_minute"]
    assert out["grade"] is None and out["eligible"] is out["release_allowed"] is False
    assert out["period"] == "regulation" and out["source"] == "espn"
    alt = a.forecast(_offer(line=1.5))
    assert out["projection"] == alt["projection"] and alt["p_push"] == 0
    assert alt["p_over"] == pytest.approx(out["p_over"] * (1 - out["p_push"]))
    _target(past, 4)[3]["value"] = 6000
    _target(past, 4, stat="minutes")[3]["value"] = 6
    # Future correction to an earlier stat and a later revocation of the lineup.
    past.append(("eng.1", 2, 999, dict(_target(past, 2)[3], known_at=_time(4, 13), value=500)))
    starter = next(r for r in past if r[3]["event_id"] == _event(4) and r[3].get("subject_id") == _pid())
    past.append(("eng.1", 2, 1000, dict(starter[3], observed_at=_time(4, 11, 20), present="no")))
    assert gs.Evidence(past).forecast(_offer(actual=6000, outcome="over")) == out
    assert gs.Evidence(past).forecast(_offer(made_at=_time(4, 11, 25)))["features"]["starter"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "first_half"},
        {"extra_time": "possible"},
        {"settlement_scope": "regulation_plus_extra_time"},
        {"identity_ok": False},
        {"offer_revision": None},
        {"offer_key": ""},
        {"competition": "uefa.champions"},
        {"sport": "tennis"},
        {"line": True},
        {"start": _time(5)},
        {"made_at": _time(4, 10)},
        {"stat": "xg"},
        {"player_id": _pid(100)},
        {"made_at": _time(4, 17)},
        {"model_version": "unknown"},
        {"history_scope": None},
    ],
)
def test_bad_offer(change):
    with pytest.raises(gs.Excluded):
        gs.Evidence(_fixture()).forecast(_offer(**change))


def test_contract_matches_production():
    from sports import expansion_forecasts as prod

    assert gs.COMPETITIONS <= prod.REGULATION_LEAGUES
    assert _offer()["model_version"] == prod.VERSION
    for c in gs.COMPETITIONS:
        assert all((c, src, stat) in prod.FORECAST_INPUTS for stat, src in gs.SOURCES.items())


@pytest.mark.parametrize(
    "changes",
    [
        {"source_ref": "9"},
        {"source": "fotmob"},
        {"includes_overtime": "yes"},
        {"participation": "bench"},
        {"final": False},
        {"scope": "first_half"},
        {"value": None},
        {"value": False},
        {"value": -3},
        {"value": 1.2},
        {"observed_at": _time(4, 1)},
        {"known_at": _time(4, 1)},
        {"source_updated_at": _time(4, 1)},
    ],
)
def test_no_missing_to_zero(changes):
    data = _fixture()
    _target(data, 2)[3].update(changes)
    train, _ = gs.Evidence(data).training("eng.1", "shots", _time(4, 11))
    assert len(train) == 7 and sum(x["actual"] == 0 for x in train) == 2
    assert all(x["rate_per_90"] == x["actual"] * 90 / x["minutes"] for x in train)


def test_late_first_game_facts_and_revision_safety():
    data = _fixture()
    _target(data, 1, stat="minutes")[3].update(known_at=_time(2, 11, 45))
    rows, audit = gs.Evidence(data).training("eng.1", "shots", _time(3))
    assert len(rows) == 3 and audit["no_prior_minutes"] == 5
    with pytest.raises(gs.Excluded, match="insufficient_training"):
        gs.Evidence(data).forecast(_offer(event_id=_event(3), made_at=_time(3, 11, 30), start=_time(3)))
    data.append(("eng.1", 2, 500, dict(_target(data, 2, stat="minutes")[3], known_at=_time(2, 16), value=0)))
    assert gs.Evidence(data).forecast(_offer())["prior_n"] == 2
    _target(data, 3, stat="passes_attempted")[3]["source_ref"] = "foreign"
    assert len(gs.Evidence(data).training("eng.1", "passes_attempted", _time(4))[0]) == 6
    with pytest.raises(ValueError, match="ambiguous revisions"):
        gs.Evidence(data + [data[0]])
