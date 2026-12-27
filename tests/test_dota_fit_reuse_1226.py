"""Bounded sharing with no forecast, provenance, version or policy change."""
from datetime import datetime, timedelta, timezone
import gzip
import json
import weakref

import pytest

import dota_forecast_worker as w
from tests.test_dota_forecast_worker import maps


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("DOTA_FORECAST_DIR", str(tmp_path))
    monkeypatch.setenv("SCOUT_DOTA_FIT_REUSE", "1")


def serial(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def test_forced_success_never_inflates_old_export(monkeypatch):
    old = [{"value": 1}]
    new = [{"value": 2}]
    assert w.load_maps_cached(read=lambda: old)[0] == old
    calls = []
    load = json.load

    def trace(*args, **kwargs):
        calls.append(1)
        return load(*args, **kwargs)

    monkeypatch.setattr(json, "load", trace)
    actual, fresh, cached = w.load_maps_cached(force=True, read=lambda: new)
    assert actual is new and fresh and not cached and not calls
    assert w.load_maps_cached(read=lambda: pytest.fail("should use fresh cache")) == (new, fresh, True)
    assert len(calls) == 1


@pytest.mark.parametrize("stale", [True, False])
def test_forced_failed_read_must_check_age_on_fallback(stale):
    age = w.MAPS_MAX_AGE + 10 if stale else 10
    read_at = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()
    with gzip.open(w.cache_dir() / "maps.json.gz", "wt", encoding="utf-8") as out:
        json.dump({"read_at": read_at, "maps": [1]}, out)

    def failed():
        raise ValueError("export")

    if stale:
        with pytest.raises(ValueError, match="export"):
            w.load_maps_cached(force=True, read=failed)
    else:
        assert w.load_maps_cached(force=True, read=failed) == ([1], read_at, True)


def test_discarded_or_corrupt_cache_does_not_replace_fresh_call(monkeypatch):
    path = w.cache_dir() / "maps.json.gz"
    path.write_bytes(b"not-gzip")
    assert w.load_maps_cached(force=True, read=lambda: [1])[0] == [1]

    def broken():
        raise RuntimeError("export")

    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump({"read_at": "unreadable"}, stream)
    with pytest.raises(RuntimeError, match="export"):
        w.load_maps_cached(force=True, read=broken)


def test_failed_source_releases_large_locals_before_inflating_fallback(monkeypatch):
    assert w.load_maps_cached(read=lambda: [1])[0] == [1]
    ref = []
    load = json.load

    class ResultSet:
        pass

    def failed():
        rows = ResultSet()
        ref.append(weakref.ref(rows))
        raise RuntimeError("failed export")

    def fallback(*args, **kwargs):
        assert ref and ref[-1]() is None
        return load(*args, **kwargs)

    monkeypatch.setattr(json, "load", fallback)
    assert w.load_maps_cached(force=True, read=failed)[0] == [1]


def test_no_additional_allocation_after_memory_error(monkeypatch):
    assert w.load_maps_cached(read=lambda: [1])[0] == [1]

    def memory():
        raise MemoryError()

    monkeypatch.setattr(json, "load", lambda *_: pytest.fail("no fallback inflation under pressure"))
    with pytest.raises(MemoryError):
        w.load_maps_cached(force=True, read=memory)


@pytest.mark.parametrize("mode", ["rollback", "cache_only", "default"])
def test_forced_read_order_is_reversible(monkeypatch, mode):
    assert w.load_maps_cached(read=lambda: [1])[0] == [1]
    monkeypatch.delenv("SCOUT_DOTA_FIT_REUSE")
    monkeypatch.delenv("SCOUT_DOTA_FIT_BOUNDED", raising=False)
    if mode == "rollback":
        monkeypatch.setenv("SCOUT_DOTA_FIT_BOUNDED", "0")
    elif mode == "cache_only":
        monkeypatch.setenv("SCOUT_DOTA_FIT_REUSE", "0")
    order = []
    real = json.load
    monkeypatch.setattr(json, "load", lambda f: order.append("cache") or real(f))
    assert w.load_maps_cached(force=True, read=lambda: order.append("fresh") or [2])[0] == [2]
    assert order == (["fresh"] if mode == "default" else ["cache", "fresh"])


def test_same_feature_blocks_reuse_only_verified_equal_in_order_current_series_fields(monkeypatch):
    from dota_fit_reuse import share
    left = dict(values={"a": 1.0, "b": -0.0}, lane_matchup={"same": [1, 2]},
                lane_forecast={"x": [{"v": "hi"}]}, input_map_ids=[1, 3])
    right = json.loads(serial(left))
    other = json.loads(serial(left))
    examples = [dict(series_id=1, player_id=1, facts=left),
                dict(series_id=1, player_id=1, facts=right),
                dict(series_id=2, player_id=1, facts=other)]
    before = serial(examples)
    real = json.dumps

    def no_serialization(*_, **kw):
        pytest.fail("sharing must not create serialized keys")

    monkeypatch.setattr(json, "dumps", no_serialization)
    assert share(examples) == 4
    assert all(left[k] is right[k] and other[k] is not left[k] for k in left)
    monkeypatch.setattr(json, "dumps", real)
    assert serial(examples) == before
    assert examples[0]["facts"] is not examples[1]["facts"]


@pytest.mark.parametrize("left,right", [
    ({"a": 1.0}, {"a": 1}),
    ({"a": 0.0}, {"a": -0.0}),
    ({"a": True}, {"a": 1}),
    ({"a": 1, "b": 2}, {"b": 2, "a": 1}),
    ({"a": float("nan")}, {"a": float("nan")}),
    ({"a": float("inf")}, {"a": float("inf")}),
    ({"a": ["x" * 200000]}, {"a": ["x" * 200000]}),
    ([0] * 10000, [0] * 10000),
    ([1, [2, [3, [4, [5, [6]]]]]], [1, [2, [3, [4, [5, [6]]]]]]),
    ([1, 2], (1, 2)),
    ([1, 2], [2, 1]),
])
def test_ambiguous_reordered_unbounded_or_nonfinite_values_are_never_shared(left, right):
    from dota_fit_reuse import share
    rows = [dict(series_id=1, player_id=2, facts={"values": x}) for x in (left, right)]
    assert share(rows) == 0
    assert rows[-1]["facts"]["values"] is right


def test_no_unbounded_lookback_or_copy():
    from dota_fit_reuse import share

    class NoSlice(list):
        def __getitem__(self, n):
            assert type(n) is int
            return super().__getitem__(n)

    rows = NoSlice(dict(series_id=1, player_id=i, facts={"values": {"k": 3}}) for i in range(175))
    rows.append(dict(series_id=1, player_id=0, facts={"values": {"k": 3}}))
    assert share(rows) == 0


def test_worker_opt_in_means_identical_complete_bundle_and_original_input(monkeypatch):
    import dota_fit_reuse
    # Exercise the legacy post-collection opt-in on the rollback path.
    monkeypatch.setenv("SCOUT_DOTA_FIT_BOUNDED", "0")
    data = maps()[:54]
    before = serial(data)
    hits = []
    share = dota_fit_reuse.share

    def tracked(examples):
        result = share(examples)
        hits.append(result)
        return result

    monkeypatch.setattr(dota_fit_reuse, "share", tracked)
    monkeypatch.delenv("SCOUT_DOTA_FIT_REUSE")
    version = w.model_version()
    reference = serial(w.fit_bundle(data, version))
    assert not hits
    monkeypatch.setenv("SCOUT_DOTA_FIT_REUSE", "1")
    actual = serial(w.fit_bundle(data, version))
    assert hits and hits[0] > 100
    assert actual == reference and serial(data) == before and w.model_version() == version
