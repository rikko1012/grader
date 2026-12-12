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
