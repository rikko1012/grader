"""Yield between bounded pieces of a preview, not hundreds of scheduler turns on a large slate."""
import json
from types import SimpleNamespace

import pytest

import board_first as bf


@pytest.mark.parametrize("cpu_used,enabled,expected", [(0., True, 2), (.005, True, 8), (0., False, 8)])
def test_even_a_coarse_clock_releases_regularly(monkeypatch, cpu_used, enabled, expected):
    clock = [0.]
    waits = []

    def tick():
        clock[0] += cpu_used
        return clock[0]
    monkeypatch.setenv("SCOUT_PREVIEW_SLICE_0102", "1" if enabled else "0")
    monkeypatch.setattr(bf, "time", SimpleNamespace(thread_time=tick, sleep=waits.append))
    body = json.dumps({"sport": "nhl", "records": [{"sport": "nhl"}] * (bf.YIELD_EVERY * 8)}).encode()
    top, lines, end = bf._scan("nhl", body, 10.)
    assert top["sport"][1] == "nhl" and lines == {} and end == len(body)
    assert waits == [bf.YIELD_S] * expected
