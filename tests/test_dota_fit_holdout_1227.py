"""Dota fit holds the same games back, with no model or policy change."""
import copy
import json

import pytest

import dota_fit_bounded as bounded
import dota_fit_holdout as packed
import dota_forecast_worker as worker
import dota_projection_fit as engine
from dota_projection_job import timed_maps
from tests.test_dota_fit_bounded_1227 import mixed, serial
from tests.test_dota_forecast_worker import maps


def test_small_fits_and_changed_engine_keep_the_canonical_read(monkeypatch):
    monkeypatch.delenv("SCOUT_DOTA_FIT_HOLDOUT", raising=False)
    assert not packed.enabled(23999, engine.evaluate)
    assert packed.enabled(24000, engine.evaluate)
    assert not packed.enabled(46080, len)
    assert not packed.enabled(46080, engine.fit)
    monkeypatch.setenv("SCOUT_DOTA_FIT_HOLDOUT", "0")
    assert not packed.enabled(46080, engine.evaluate)


@pytest.mark.parametrize("count", [0, 1, 63, 64, 65, 128, 129])
def test_owned_blocks_are_bounded_and_round_trip_exactly(count):
    rows = [{"series_id": i, "nickname": "niño 星", "facts": {"k": [None, True, -0., 0, i / 7, 2**58]}}
            for i in range(count)]
    expected = serial(rows)
    outer = list(rows)
    chunks = packed._park(outer, rows)
    assert not outer and not any(rows)
    assert len(chunks) == (count + packed.CHUNK - 1) // packed.CHUNK
    train = [{"series_id": "2"}, {"series_id": 4}, {"series_id": "2"}]
    seen, actual = packed._after_fit(train, chunks)
    assert not train and not any(chunks)
    assert seen == [{"series_id": "2"}, {"series_id": 4}]
    assert serial(actual) == expected


def test_reject_invalid_or_altered_block(monkeypatch):
    with pytest.raises(ValueError):
        packed._park([], [{"x":float("nan")}])
    monkeypatch.setattr(packed.zlib, "decompress", lambda value: b"[]")
    with pytest.raises(ValueError, match="round-trip"):
        packed._park([], [{"x":2}])


@pytest.mark.parametrize("source", [maps, mixed])
def test_train_rows_are_unchanged_and_holdout_is_absent_during_fit(source, monkeypatch):
    examples = bounded.bounded_examples(timed_maps(source())[0])
    before = engine.evaluate(examples, [])
    owned = copy.deepcopy(examples)
    seen = []

    def train(rows):
        assert not owned
        assert rows and len(rows) < len(examples)
        seen.append(len(rows))
        return engine.fit(rows)

    monkeypatch.setattr(packed, "fit", train)
    after = packed.evaluate_owned(owned, [])
    assert len(seen) == 1
    assert serial(before) == serial(after)
    assert after[0]["training_digest"] == before[0]["training_digest"]
    assert not after[0]["release_allowed"] and not after[2]["release_allowed"]


def test_worker_preserves_count_residuals_version_and_serialized_result(monkeypatch, tmp_path):
    games = mixed()
    original = serial(games)
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_DOTA_FIT_BOUNDED", "1")
    monkeypatch.setenv("SCOUT_DOTA_FIT_HOLDOUT", "1")
    version = worker.model_version()
    direct, restored = {}, {}
    base = worker.fit_bundle(games, version, timing=direct)
    monkeypatch.setattr(packed, "MIN_ROWS", 0)
    candidate = worker.fit_bundle(games, version, timing=restored)
    assert "packed_holdout" not in direct
    assert restored["packed_holdout"] is True
    assert version == worker.model_version()
    assert serial(games) == original
    assert serial(base) == serial(candidate)
    assert json.loads(serial(candidate))["examples"] == base["examples"] > 0
