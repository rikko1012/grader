"""Reproduce a pregame default with a complete collector proof but no match_overview row."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import threading

import pytest

import cs2_walkover as cw

START = datetime(2026, 12, 25, 9, tzinfo=timezone.utc)
NOW = START + timedelta(hours=24)


def row(**changes):
    r = dict(id=1, match_slug="hltv-2401262", match_start=START.isoformat(), status="open",
             team="The Huns", opponent="WXM", book="underdog", test=2, scope="12",
             prop="kills", result=None, hit=None, actual=None, actual_maps=None, settled_at=None)
    return dict(r, **changes)


def fixture(**change):
    m = dict(match="cs2-match-2401262", maps=["cs2-match-2401262-map-1"], type="before_start",
             rounds=0, startsAt="2026-12-25T08:40:00Z")
    f = dict(mid=2401262, start=START, a="WXM", b="The Huns",
             url="https://www.hltv.org/matches/2401262/the-huns-vs-wxm-macemedia-void-masters-2026",
             live=None, default=START + timedelta(minutes=28), checked=START + timedelta(hours=14),
             evidence=m, blocked=False)
    for k, v in change.items():
        if k in m:
            m[k] = v
        else:
            assert k in f
            f[k] = v
    return tuple(f.values())


@pytest.mark.parametrize("bad", [
    dict(mid=2401261), dict(start=START + timedelta(seconds=1)), dict(live=START),
    dict(a="WXM Academy"), dict(b="WXM"), dict(a=""), dict(b=None),
    dict(url="https://www.hltv.org/matches/2401261/other"), dict(url="https://unrelated.com/matches/2401262/slug"),
    dict(default=None), dict(checked=None), dict(checked=NOW + timedelta(seconds=1)),
    dict(checked=START), dict(start=START.replace(tzinfo=None)), dict(evidence=None), dict(evidence=["before_start"]),
    dict(blocked=True), dict(blocked=None), dict(type="in_game"), dict(rounds=1), dict(rounds="0"),
    dict(rounds=False), dict(match="cs2-match-2401263"), dict(startsAt="2026-12-25T15:00:00Z"),
    dict(startsAt="2026-12-25T09:00:00"), dict(maps=[]), dict(maps=["cs2-match-2401262-map-2"]),
])
def test_no_inference_from_absence_or_conflicting_evidence(bad):
    assert not cw.decisions([row()], NOW, lambda _: [fixture(**bad)])


@pytest.mark.parametrize("bad", [
    dict(team="The Huns II"), dict(opponent="TBD"), dict(book="other"), dict(book=None), dict(test=1),
    dict(scope="2"), dict(prop="saves"), dict(match_slug="other-2401262"), dict(status="settled"),
    dict(hit=0), dict(actual=0), dict(actual_maps="[]"), dict(match_start=START.replace(tzinfo=None).isoformat()),
    dict(result='{"rule_pending":{"rule":"manual"}}'), dict(result="{"), dict(settled_at="yesterday"),
])
def test_restricted_rows_remain_untouched(bad):
    assert not cw.decisions([row(**bad)], NOW, lambda _: [fixture()])


def test_only_one_unambiguous_fixture_and_never_before_grace():
    assert not cw.decisions([row()], NOW, lambda _: [fixture(), fixture(mid=2401264, evidence=None)])
    assert not cw.decisions([row()], NOW, lambda _: [])
    assert not cw.decisions([row()], START + timedelta(hours=2, minutes=59), lambda _: [fixture(checked=START + timedelta(hours=1))])
    assert cw.decisions([row()], START + timedelta(hours=3), lambda _: [fixture(checked=START + timedelta(hours=1))])


def test_batch_atomic_idempotent_and_policy_specific(monkeypatch, tmp_path):
    monkeypatch.delenv("SCOUT_CS2_PREPLAY_DEFAULT", raising=False)
    path = tmp_path / "open.db"
    db = lambda: sqlite3.connect(path)
    rows = [row(id=i, book="underdog" if i <= 33 else "prizepicks" if i <= 49 else None,
                test=2 if i <= 40 else 0, prop="hs" if i % 2 else "kills",
                result='{"evidence":"preserved"}') for i in range(1, 52)]
    with db() as conn:
        conn.execute(f"CREATE TABLE picks({','.join(row().keys())})")
        conn.executemany("INSERT INTO picks VALUES("+",".join("?" for _ in row())+")",
                         [list(r.values()) for r in rows])
        # An outcome and a hold arrived after the open-row query.
        conn.execute("UPDATE picks SET status='settled',actual=33,hit=1 WHERE id=1")
        conn.execute("UPDATE picks SET result='hold' WHERE id=2")
    conn.close()
    calls = []
    monkeypatch.setattr(cw, "_read", lambda mids: calls.append(mids) or [fixture()])
    lock = threading.Lock()
    assert cw.apply(db, lock, rows, NOW) == set(range(3, 52))
    assert calls == [{2401262}]
    assert not cw.apply(db, lock, rows, NOW)
    with db() as conn:
        assert conn.execute("SELECT status,actual,hit FROM picks WHERE id=1").fetchone() == ("settled", 33, 1)
        assert conn.execute("SELECT status,result FROM picks WHERE id=2").fetchone() == ("open", "hold")
        saved = list(conn.execute("SELECT result FROM picks WHERE status='void' AND hit IS NULL AND actual IS NULL AND actual_maps IS NULL"))
        assert len(saved) == 49
        docs = [json.loads(x[0]) for x in saved]
        assert all(d["evidence"] == "preserved" and d["rounds_played"] == 0 for d in docs)
        assert {d["rule"] for d in docs} == {"forfeit_in_scope", "whole_match_forfeit", "legacy_any_forfeit"}
    conn.close()


def test_outage_and_switch_stop_writes(monkeypatch):
    monkeypatch.delenv("SCOUT_CS2_PREPLAY_DEFAULT", raising=False)
    def broken(mids):
        raise TimeoutError("private information")
    monkeypatch.setattr(cw, "_read", broken)
    assert not cw.apply(None, None, [row()], NOW)
    assert cw.STATUS["state"] == "unread" and cw.STATUS["cause"] == "TimeoutError"
    assert "private" not in str(cw.STATUS)
    monkeypatch.setenv("SCOUT_CS2_PREPLAY_DEFAULT", "0")
    assert not cw.apply(None, None, [row()], NOW)
    assert cw.STATUS["state"] == "off"
