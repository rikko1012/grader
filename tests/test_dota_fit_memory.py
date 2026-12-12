"""Canonical input hashes must stay identical, including Unicode and nested lists."""
import hashlib
import json
import tracemalloc

import pytest
from dota_projection import digest


def test_training_hash_is_streamed():
    rows = [{'name': 'M\u00fcller', 'nested': [None, 3.25, True], 'payload': 'x'*4096}] * 2048
    for obj in ([], {}, rows[:1], rows):
        expected = hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        assert digest(obj) == expected
    if not tracemalloc.is_tracing():
        tracemalloc.start()
        try:
            assert digest(rows) == expected
            assert tracemalloc.get_traced_memory()[1] < 1024*1024
        finally:
            tracemalloc.stop()
    with pytest.raises(ValueError):
        digest([{'invalid': float('nan')}])


def test_streaming_cache_preserves_previous_document_on_failure(tmp_path, monkeypatch):
    import dota_forecast_worker as worker
    path = tmp_path / 'bundle.json'
    data = {'maps': [{'id': i} for i in range(100)]}
    expected = json.dumps(data, indent=1, sort_keys=True, default=str)
    monkeypatch.setattr(json, 'dumps', lambda *a, **kw: pytest.fail('whole document allocated'))
    worker._write_json(path, data)
    assert path.read_text(encoding='utf8') == expected
    cyclic = []
    cyclic.append(cyclic)
    with pytest.raises(ValueError):
        worker._write_json(path, cyclic)
    assert not list(tmp_path.glob('*.part'))
    assert worker._read_json(path) == data
