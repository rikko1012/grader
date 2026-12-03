"""cf-1 golden replay, workspace half (review 2026-12-03, finding 6): workspace_sports.record_of + the card's "Behind the
grade" block for every NBA quote of the golden board subset must equal origin/main a11d011d's output byte for byte
(sha256 per item; sports/tests/fixtures/cf1_golden_a11d011d.json). The compact quotes fed in are main's own, which
sports/tests/test_cf1_golden_1203.py shows this branch reproduces exactly. No sports import (test_sports_isolation)."""
import hashlib
import json
from pathlib import Path

from tests import cf1_golden_records as recs

FIX = json.loads((Path(__file__).resolve().parents[1] / "sports" / "tests" / "fixtures" / "cf1_golden_a11d011d.json")
                 .read_text(encoding="utf-8"))


def _h(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:20]


def test_nba_records_x_and_cards_are_byte_identical_to_main():
    b = FIX["boards"]["nba"]
    ms = [dict(m, q=g["q"], kn=g["kn"]) for m, g in zip(b["markets"], FIX["golden"]["nba"]["quotes"])]
    out = recs.run(json.loads(json.dumps(b)), json.loads(json.dumps(ms)))
    gold = FIX["golden_records_nba"]
    assert sorted(out) == sorted(gold)
    for k in sorted(gold):
        assert [_h(x) for x in out[k]] == gold[k], k
    assert len(gold["records"]) == sum(len(m["q"]) for m in ms) >= 20
