"""The busy member pass still uses the latest exact receipt and original clocks."""
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from sports import listed_research
from sports.new_sports import member
from sports.tests import test_new_sports_member_1211 as sample


def _count_reads(monkeypatch):
    original = member._ro
    reads = []

    def connect(path):
        con = original(path)
        if path.name == member.FORECAST_DB:
            def decode(raw):
                if raw.startswith(b"{"):
                    reads.append(len(raw))
                return raw.decode()
            con.text_factory = decode
        return con

    monkeypatch.setattr(member, "_ro", connect)
    return reads


@pytest.mark.parametrize("newer, refused", [(0, False), (0, True), (7, False), (8, False)])
def test_exact_receipt_stops_loading_older_histories(tmp_path, monkeypatch, newer, refused):
    sample.clock()
    offer = sample.offer()
    sample.offers_file(tmp_path, "wnba", [offer])
    # Identical forecast clocks force the rowid tie-breaker. A repricing
    # may hide a still-current quote as deep as the eighth receipt.
    for i in range(9):
        snapshot = dict(offer, line=12.5) if i > 8 - newer else offer
        status = "insufficient_history" if refused and i == 8 else "ok"
        sample.put(tmp_path, sample.receipt(snapshot, status=status), rid=f"nsf-{i:032x}")
    reads = _count_reads(monkeypatch)
    doc = member.build(tmp_path, "wnba", env={}, now=sample.NOW)
    if newer == 8:
        assert not doc["rows"] and doc["counts"]["withheld_transient"] == 1
        # One more read proves a current-model success on a different quote.
        assert len(reads) == 9
    elif refused:
        row, = doc["rows"]
        assert row["quote"]["missing_reason"] == "forecast_not_ok"
        assert not {"forecast", "policy", "join"}.intersection(row)
        assert len(reads) == 1
    else:
        row, = doc["rows"]
        assert row["forecast"]["id"] == f"nsf-{8-newer:032x}"
        assert len(reads) == 1 + newer

    # The separate audit API still returns a complete, indexable list.
    with closing(member._ro(tmp_path / member.FORECAST_DB)) as con:
        batch = member._receipts_for(con, "wnba", offer["platform"], offer["offer_id"])
    assert [fid for fid, _ in batch] == [f"nsf-{i:032x}" for i in range(8, 0, -1)]


@pytest.mark.parametrize("bad, valid", [(0, True), (15, True), (16, False)])
def test_protection_still_verifies_prospective_receipts_and_obeys_limit(tmp_path, monkeypatch, bad, valid):
    sample.clock()
    offer = sample.offer()
    for i in range(17):
        receipt = sample.receipt(offer, clock="supplied" if i >= 17 - bad else "wall")
        sample.put(tmp_path, receipt, rid=f"nsf-{i:032x}")
    reads = _count_reads(monkeypatch)
    with closing(member._ro(tmp_path / member.FORECAST_DB)) as con:
        assert member.has_ok_receipt(con, "wnba", offer["platform"], offer["offer_id"]) is valid
    assert len(reads) == min(1 + bad, 16)


def test_unsorted_size_keeps_the_exact_wire_limit():
    value = {"z": [True, False, None, 1e-6], "a": {"ä": "é🚀\n\t\\"}}
    assert member._size(value) == len(member._canon(value).encode())
    with pytest.raises(ValueError):
        member._size({"v": float("nan")})


@pytest.mark.parametrize("cap", [member.MAX_BYTES, 1800])
def test_first_measurement_reused_only_while_exact(tmp_path, monkeypatch, cap):
    from sports.new_sports import cfb_role, member_research

    sample.clock()
    offers = [sample.offer("cfb", oid=str(n), stat="rush_yds") for n in range(3)]
    sample.offers_file(tmp_path, "cfb", offers)
    (tmp_path / "cfb" / "history.db").touch()
    sizes, allowances, current = [], [], []
    measure = member._size

    def count(value):
        if isinstance(value, dict) and value.get("schema") == member.SCHEMA:
            sizes.append(measure(value))
        return measure(value)

    def model(root, doc, now, env, room, seconds):
        allowances.append((room, cap - len(member._canon(doc).encode()) - 256))
        current.append(doc)
        doc["rows"][0]["extra"] = "test"
        raise ValueError  # A partial optional mutation must invalidate the first size.

    def research(directory, sport, rows, at, room, *args, **kwargs):
        allowances.append((room, cap - len(member._canon(current[0]).encode()) - 128))
        return 0

    monkeypatch.setattr(member, "_size", count)
    monkeypatch.setattr(cfb_role, "attach", model)
    monkeypatch.setattr(member_research, "attach", research)
    doc = member.build(tmp_path, "cfb", now=sample.NOW, max_bytes=cap)
    assert len(allowances) == 2 and all(x == y for x, y in allowances)
    assert doc["counts"]["cfb_role_unavailable"] == "ValueError"
    assert len(sizes) == (3 if cap == 1800 else 2)


@pytest.mark.parametrize("elapsed, timeout, expected", [
    (68, "90", 11), (69, "90", 11), (74, "90", 6), (78, "90", 2),
    (78.1, "90", None), (80, "90", None), (82, "120", None),
    (69, "85", 6), (72, "80", None),
])
def test_late_optional_research_respects_remaining_time(tmp_path, monkeypatch, elapsed, timeout, expected):
    monkeypatch.setenv(member.SNAPSHOT_ENV, "1")
    monkeypatch.setenv("SPORTS_JOB_NEW_SPORTS_MEMBER_TIMEOUT_S", timeout)
    tick = [100.]
    calls = []
    cache = tmp_path / "listed-nfl-stats.json"
    cache.write_text(json.dumps({"previous": True}))

    def publish(*args, **kwargs):
        tick[0] += elapsed
        return {"status": "ok", "sports": {}}

    def research(directory, at=None, seconds=11, spare=None):
        calls.append((directory, at, seconds))
        tick[0] += seconds
        cache.write_text("{}")

    monkeypatch.setattr(member, "time", SimpleNamespace(monotonic=lambda: tick[0]))
    monkeypatch.setattr(member, "run", publish)
    monkeypatch.setattr(listed_research, "run", research)
    assert member.main(["--root", str(tmp_path)]) == 0
    if expected is None:
        assert not calls and json.loads(cache.read_text()) == {"previous": True}
    else:
        assert calls == [(tmp_path, None, expected)]
        assert tick[0] - 100 <= min(90, int(timeout)) - 10
