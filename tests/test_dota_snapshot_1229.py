"""The audit snapshot is evidence as of its own export, never a claim of earlier settlement."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

import dota_cal_export as export
import dota_release_export as release
from gradecore import dota_release as rules

START = (datetime.now(timezone.utc) - timedelta(days=10)).replace(microsecond=0)
MODEL = "dota-lane-2+example"


def at(minutes):
    return (START + timedelta(minutes=minutes)).isoformat()


def rows():
    base = dict(platform="prizepicks", offer_id="offer", revision="r1", event_id="event", player_id="player",
                line=9.5, offered_sides=["over", "under"], start_at=at(0), stat="kills", scope="maps_1_2")
    ids = dict(series_id=53, dltv_player_id=32)
    forecast = dict(base, **ids, kind="forecast", forecast_id="pick", cohort=MODEL, model_version=MODEL,
                    cohort_registered=True, source="forecasts.db", artifact_id="fit", inputs_ok=True,
                    made_at=at(-36), offer_observed_at=at(-38), series_start_at=at(5), p_over=.32,
                    p_under=.68, p_push=0., p_void=0., c1_mean=8., team=None, maps=2)
    return [forecast, dict(base, kind="observation", source="lines.db", variant="standard", observed_at=at(-38)),
            release.offer_seen_row(forecast),
            dict(ids, stat=base["stat"], scope=base["scope"], kind="result", state="observed", actual=3)]


def selected(doc, **kwargs):
    from dota_cal_evidence import observed_before
    args = dict(before=(rules.ts(doc["generated_at"]) + timedelta(seconds=1)).isoformat(),
                model=MODEL, platform="prizepicks", stat="kills", scope="maps_1_2", side="under")
    return observed_before(doc, **{**args, **kwargs})


def test_saved_snapshot_carries_original_clocks_and_revision():
    raw = rows()
    before = copy.deepcopy(raw)
    doc = export.export(raw)
    leg, = doc["cohorts"][MODEL]["legs"]
    assert leg["status"] == "win"
    assert leg["receipt"]["revision"] == "r1"
    assert leg["receipt"]["offer_id"] == "offer"
    assert leg["receipt"]["artifact_id"] == "fit"
    assert leg["receipt"]["offer_observed_at"] == at(-38)
    assert leg["receipt"]["series_start_at"] == at(5)
    baseline, _ = export.cohort_legs(raw, MODEL)
    assert baseline == [{k: v for k, v in leg.items() if k != "receipt"}] and raw == before
    got, = selected(json.loads(json.dumps(doc)))
    assert got["known_by"] == doc["generated_at"] and "settled_at" not in got
    assert got["actual"] == 3 and got["match_key"] == "53"
    assert selected(doc, before=doc["generated_at"]) == []
    assert selected(doc, before=at(481)) == []  # do not infer availability from a fixed lag
    assert selected(doc, before="2027-01-01") == []


@pytest.mark.parametrize("kwargs", [dict(platform="underdog"), dict(scope="maps_1_2_3"), dict(stat="assists"),
                                     dict(side="over"), dict(model="another")])
def test_scope_is_exact(kwargs):
    assert not selected(export.export(rows()), **kwargs)


@pytest.mark.parametrize("field,val", [("source", "forecast_offer"), ("offer_id", "unrelated"),
                                        ("revision", "reposted"), ("variant", "adjusted"), ("start_at", at(6)),
                                        ("observed_at", at(-35)), ("offered_sides", ["under"])])
def test_mirror_of_forecast_cannot_prove_an_independent_journal_read(field, val):
    raw = rows()
    raw[1][field] = val
    assert not selected(export.export(raw))


@pytest.mark.parametrize("replacements", [
    {"series_start_at": None}, {"series_start_at": at(-37)}, {"artifact_id": None}, {"offer_observed_at": None},
    {"revision": None}, {"inputs_ok": False}, {"p_over": 0.}, {"source": "legacy"},
])
def test_missing_inconsistent_or_legacy_data_fail_closed(replacements):
    raw = rows()
    raw[0].update(replacements)
    assert not selected(export.export(raw))


def test_unknown_or_changed_results_cannot_backdate():
    raw = rows()
    doc = export.export(raw)
    for field, value in [("generated_at", at(50)), ("state", "unavailable")]:
        assert not selected({**doc, field: value})
    stale = copy.deepcopy(doc)
    stale["cohorts"][MODEL]["legs"][0]["actual"] = 27
    assert not selected(stale)
    doc["cohorts"][MODEL]["truncated"] = True
    assert not selected(doc)
    assert not selected(export.export([*raw, dict(raw[-1], actual=27)]))
    for actual in (9.5, None):
        raw[-1]["actual"] = actual
        assert not selected(export.export(raw))


def test_legacy_reader_and_size_limit():
    doc = export.export(rows())
    data = export._payload(doc, 10**6)
    assert selected(json.loads(data))
    compact = export._payload(doc, len(data) - 1)
    assert len(compact) < len(data)
    old = json.loads(compact)
    assert old["schema"] == "dota-cal-legs-1" and old["cohorts"][MODEL]["decided_pooled"] == 1
    assert "receipt" not in old["cohorts"][MODEL]["legs"][0]
    assert not selected(old)


@pytest.mark.parametrize("graded_by,expected", [(None, 0), ("low_score", 0), ("high_score", 1)])
def test_explicit_rule_required_for_underdog(graded_by, expected):
    raw = rows()
    for item in raw[:3]:
        item["platform"] = "underdog"
    raw[0]["graded_by"] = graded_by
    assert len(selected(export.export(raw), platform="underdog")) == expected


def test_amendment_not_silently_treated_as_pooled_base():
    raw = rows()
    other = MODEL.split("+")[0] + "+c2-edition"
    raw[0].update(cohort=other, model_version=other)
    assert not selected(export.export(raw), model=other)


def test_journal_pipeline_preserves_proof_and_legacy_leg(tmp_path, monkeypatch):
    import dota_capture as cap
    import dota_forecast_worker as worker
    from tests.test_dota_forecast_worker import START as start, capture, run, state
    from tests.test_dota_release_export import export as files, games, players
    from tests.test_dota_release_worker_rows import _series

    journal = tmp_path / "forecast"
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(journal))
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_C2", "0")
    offer = state(under=True)
    capture([offer])
    assert run()["written"] == 1
    db = cap.lines_db()
    try:
        _, listed = cap.listed_now(db, "underdog", 600)
        final = (start - timedelta(minutes=20)).isoformat()
        cap.record_read(db, "underdog", final, [{k: v for k, v in row.items()
                        if k not in ("state_id", "first_seen_at", "listed_at")} for row in listed],
                        prev_digest=cap.last_digest(db, "underdog"))
    finally:
        db.close()
    src = files(tmp_path, {"series": [_series()], "games": games(), "game_players": players(kills=(3, 4), others=True)})
    raw, _ = release.build(None, src, journal)
    model = worker.model_version()
    doc = export.export(raw)
    leg, = doc["cohorts"][model]["legs"]
    assert leg["actual"] == 7 and leg["receipt"]["revision"] == offer["revision"]
    assert leg["receipt"]["series_start_at"] == start.isoformat()
    assert leg["receipt"]["final_listing_at"] == final
    assert leg["receipt"]["offer_observed_at"] == leg["receipt"]["first_listing_at"]
    assert not selected(doc, model=model, side=leg["side"], platform="underdog")


def test_many_polls_hold_only_first_and_last_verified_clock():
    raw = rows()
    first, last = at(-240), at(-1)
    raw.extend(dict(raw[1], observed_at=at(t)) for t in range(-240, 101))
    raw.extend([dict(raw[1], observed_at=at(-.5), revision="changed"),
                dict(raw[1], observed_at=at(-900), offer_id="unrelated")])
    known, _ = export.evidence.receipt_index(raw)
    assert len(known) == 1
    assert list(known.values()) == [[rules.ts(at(0)), rules.ts(first), rules.ts(last)]]
    leg, = selected(export.export(raw))
    assert leg["receipt"]["first_listing_at"] == first
    assert leg["receipt"]["final_listing_at"] == last
    leg2, = selected(export.export(raw[::-1]))
    assert leg2 == dict(leg, known_by=leg2["known_by"])


def test_conflicting_lock_is_not_an_earlier_clock():
    raw = rows()
    raw.append(dict(raw[0], series_start_at=at(-3), forecast_id="moved", model_version="new", cohort="new"))
    assert not selected(export.export(raw))
    assert not selected(export.export(raw[::-1]))


def test_damaged_receipt_is_not_observed():
    doc = export.export(rows())
    doc["cohorts"][MODEL] = None
    assert not selected(doc)
