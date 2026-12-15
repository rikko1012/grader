"""An offered number, prediction or payout change is a different generation even on the same row."""

import json
from collections import OrderedDict

import pytest

import autobuild_log as log
import slip_audit


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.delenv("AUTOBUILD_LOG", raising=False)
    monkeypatch.setattr(log, "_SEEN", OrderedDict())
    monkeypatch.setattr(log, "_SEEDED", set())
    monkeypatch.setattr(log, "_FULL", [False])


def slip(**overrides):
    legs = []
    for i in range(2):
        legs.append(
            dict(
                sport="nba",
                book="underdog",
                row_id=str(i),
                side="under",
                stat="points",
                period="full_game",
                key=f"underdog|{i}|under",
                player=f"Guard {i}",
                pkey=f"P{i}",
                team=f"T{i}",
                event=f"G{i}",
                start="2026-12-15T18:00:00Z",
                line=12.5,
                line_type="standard",
                p=0.62,
                rank_p=0.5725,
                p_push=0.0,
                grade="B",
                model_staked=True,
                model_version="v1",
                projection=11.4,
                multiplier=0.98,
                revision="r1",
            )
        )
    legs[0].update(overrides)
    return dict(platform="underdog", entry_type="standard", legs=legs)


def page(path):
    return slip_audit.page("autobuild", n=2, paths={"autobuild": path})["slips"]


@pytest.mark.parametrize(
    "change",
    [
        {"line": 13.5},
        {"projection": 11.8},
        {"model_staked": False},
        {"model_version": "v2"},
        {"multiplier": 1.02},
        {"p_push": 0.02},
        {"p": 0.61},
        {"grade": "C"},
        {"event": "Other"},
        {"stat": "assists"},
        {"period": "first_half"},
        {"revision": "r2"},
    ],
)
def test_immutable_decision_and_restart(tmp_path, change):
    path = tmp_path / "records"
    assert log.record(path, "a", {}, [slip(), slip(**change)]) == 2
    log._SEEN.clear()
    log._SEEDED.clear()
    reverse = slip(**change)
    reverse["legs"].reverse()
    assert log.record(path, "b", {}, [reverse, slip()]) == 0
    rows = page(path)
    assert len({r["id"] for r in rows}) == 2
    assert rows[0]["used"]["batch"] == rows[1]["used"]["batch"]
    leg = rows[0]["legs"][0]
    assert leg["model_staked"] and leg["projection"] == 11.4 and leg["multiplier"] == 0.98
    assert leg["model"] == "v1" and leg["revision"] == "r1"


def test_old_log_and_corrupt_tail(tmp_path):
    path = tmp_path / "records"
    old = dict(v="abl-1", at="a", **slip())
    path.write_text(json.dumps(old) + "\n" + json.dumps(old) + '\n{"cut":"partial')
    assert log.record(path, "b", {}, [slip(line=14.5)]) == 1
    rows = page(path)
    assert len(rows) == 2
    assert rows[0]["at"] == "a" and rows[1]["legs"][0]["line"] == 14.5


def test_failed_write_can_retry(tmp_path):
    path = tmp_path / "subdir" / "records"
    assert log.record(path, "a", {}, [slip()]) == 0
    path.parent.mkdir()
    assert log.record(path, "b", {}, [slip()]) == 1
    assert len(page(path)) == 1


def test_size_is_hard_bound_and_capped_write_can_retry(tmp_path, monkeypatch):
    path = tmp_path / "records"
    path.write_bytes(b"{}\n")
    monkeypatch.setattr(log, "MAX_BYTES", 10)
    assert log.record(path, "a", {}, [slip()]) == 0
    assert path.read_bytes() == b"{}\n"
    monkeypatch.setattr(log, "MAX_BYTES", 100_000)
    assert log.record(path, "b", {}, [slip()]) == 1


def test_new_quote_check_without_decision_change_is_not_logged(tmp_path):
    path = tmp_path / "records"
    assert log.record(path, "a", {}, [slip(seen_at="1"), slip(seen_at="2")]) == 1
    assert log.record(path, "b", {}, [slip(seen_at="3")]) == 0
    assert len(page(path)) == 1
