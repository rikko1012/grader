"""Real cohort identities/availability stay separate from point and offer data."""

from scripts import grading_tennis as trial
import pytest

A = "atp:player:365scores:7"
B = "atp:player:365scores:8"
E = "atp:365scores:atp_challenger:814:100"
C = "atp_challenger"
P = "2026-12-13T12:00:00Z"
K = "2026-12-13T17:00:00Z"
L = "2026-12-14T00:00:00Z"
F = "2026-12-14T01:00:00Z"
M = dict(
    event_id=E,
    competition=C,
    source_event_id=100,
    name="venue",
    start=P,
    status="final",
    participants=[dict(id=A), dict(id=B)],
    set_scores={A: [6, 7], B: [4, 5]},
)
CAL = dict(
    competition=C,
    venue="Venue",
    start="2026-12-13",
    end="2026-12-19",
    surface="Hard",
    url="https://example.invalid",
    surface_known_at=K,
    sha256="8" * 64,
)
T = dict(
    M,
    status="scheduled",
    start="2026-12-14T05:00:00Z",
    event_id=E[:-3] + "101",
    source_event_id=101,
    set_scores=None,
)
OFFER = dict(
    event_id=T["event_id"],
    start=T["start"],
    player_id=A,
    platform="underdog",
    sport="tennis",
    stat="games_played",
    line=21.0,
    scope="full_game",
    identity_ok=True,
    offer_key="key",
    made_at=K,
    offer_revision="rev",
)


def data():
    payloads = [
        dict(
            kind="event",
            event_id=E,
            league="atp",
            start_source="365scores",
            start_utc=P,
            status="final",
            known_at=K,
            observed_at=K,
        )
    ]
    for p, sw, rw, gw, sets in ((A, 43, 25, 13, 2), (B, 35, 17, 9, 0)):
        for stat, v in dict(
            service_points=60,
            service_points_won=sw,
            return_points=60,
            return_points_won=rw,
            points_won=sw + rw,
            aces=4,
            double_faults=2,
            sets_won=sets,
            sets_played=2,
            games_played=22,
            games_won=gw,
        ).items():
            payloads.append(
                dict(
                    kind="stat",
                    scope="full_game",
                    event_id=E,
                    league="atp",
                    participant_id=p,
                    known_at=K,
                    observed_at=K,
                    source="365scores",
                    stat=stat,
                    unit="count",
                    participant_type="player",
                    final=True,
                    includes_overtime="no",
                    participation="played",
                    value=v,
                )
            )
    return [(C, 1, i, p) for i, p in enumerate(payloads)]


def grouped(ds=None, match=M, cal=CAL):
    return trial.training(ds or data(), [match], [cal], manifest_at=K, fitted_at=L)


def pred(art, event=T, **kw):
    opts = dict(scheduled_at=K, forecast_at=F, rules_known_at=K, rule_version=trial.RULES)
    return trial.paths(event, art, [CAL], **{**opts, **kw})


def test_paired_training_to_set_level_pricing_inputs():
    by, tally = grouped()
    assert len(by[C, "Hard"]) == 2 and tally[C, "paired Hard"] == 1
    art = trial.fit(by, fitted_at=L)
    meta, samples = pred(art)
    assert pred(art)[0] == meta
    row = trial.forecast(meta, samples, OFFER)
    assert row["draws"] == 4096 and row["p_push"] > 0
    assert row["p_over"] + row["p_under"] + row["p_push"] == 1.0
    assert row["p_over_if_decided"] == pytest.approx(row["p_over"] / (1 - row["p_push"]))
    assert row["release_allowed"] is False and not row["eligible"] and row["grade"] is None
    half = trial.forecast(meta, samples, dict(OFFER, scope="set1", line=9.5))
    assert half["sample_sha256"] == row["sample_sha256"] and half["projection"] < row["projection"]
    samples["games_won"][0, 0] += 1
    with pytest.raises(ValueError):
        trial.forecast(meta, samples, OFFER)


@pytest.mark.parametrize(
    "field,bad",
    [
        ("value", None),
        ("value", False),
        ("value", 55),
        ("value", 60.25),
        ("known_at", L),
        ("observed_at", L),
        ("participation", "unknown"),
        ("final", False),
        ("unit", "percent"),
        ("scope", "set2"),
        ("includes_overtime", "yes"),
        ("participant_id", "other"),
    ],
)
def test_no_approximation(field, bad):
    ds = data()
    ds[1][3][field] = bad
    assert not grouped(ds)[0]


def test_correction_boundary():
    ds = data()
    ds.append((C, 2, 1001, dict(ds[1][3], value=37, known_at=L)))
    assert grouped(ds)[0] == grouped()[0]
    ds[-1][3]["known_at"] = K
    assert not grouped(ds)[0]


@pytest.mark.parametrize(
    "scores",
    [
        None,
        {A: [6, 4], B: [4, 3]},
        {A: [6, 6, 6], B: [0, 0, 0]},
        {A: [6, 5], B: [4, 7]},
        {A: [4, 4], B: [3, 1]},
    ],
)
def test_no_retired_or_short_format(scores):
    assert not grouped(match=dict(M, set_scores=scores))[0]


def test_court_date_and_provenance():
    assert not grouped(cal=dict(CAL, surface_known_at=L))[0]
    assert not grouped(cal=dict(CAL, source_competition_id="901"))[0]
    assert not grouped(cal=dict(CAL, sha256=""))[0]
    assert not grouped(cal=dict(CAL, venue="Venue Two"))[0]
    assert not grouped(cal=dict(CAL, competition="wta125"))[0]
    with pytest.raises(ValueError):
        trial.court(M, [CAL, CAL], as_of=K)
    with pytest.raises(ValueError):
        trial.training(data(), [M], [CAL], manifest_at=L, fitted_at=L)


def test_cannot_learn_the_event_or_invent_scope():
    art = trial.fit(grouped()[0], fitted_at=L)
    with pytest.raises(ValueError):
        pred(art, dict(T, event_id=E, source_event_id=100))
    for kw in (
        dict(rule_version=None),
        dict(rules_known_at=T["start"]),
        dict(scheduled_at=T["start"]),
        dict(forecast_at=T["start"]),
    ):
        with pytest.raises(ValueError):
            pred(art, **kw)
    meta, samples = pred(art)
    for bad in (
        dict(line=-1),
        dict(event_id=E),
        dict(player_id="other"),
        dict(stat="fantasy_tennis"),
        dict(identity_ok=False),
        dict(scope="set3"),
        dict(made_at=T["start"]),
        dict(offer_revision=None),
    ):
        with pytest.raises(ValueError):
            trial.forecast(meta, samples, dict(OFFER, **bad))
