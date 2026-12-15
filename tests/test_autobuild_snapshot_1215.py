"""Protect exact references even when a refresh reuses a provider id."""

import json
from datetime import UTC, datetime

import autobuild_log
import workspace_api as api
import workspace_sports as sports
from tests.test_autobuild_stages import _board, _cs2_row, _cs2_snap, _opts, _Srv


def test_refresh_during_build_does_not_substitute_settlement_or_price(monkeypatch, tmp_path):
    board = _board(datetime.now(UTC))
    moved = {}
    for (book, oid), x in board["index"].items():
        record = json.loads(x["rec"])
        x.update(
            r=oid,
            p=book,
            l=record["offer"]["line"],
            team=record["player"]["team"],
            start=record["event"]["start_utc"],
            m=[1.1, 1.2],
        )
        moved[(book, oid)] = dict(x, l=x["l"] + 7, m=[1.6, 1.7], fid="newer")
    monkeypatch.setattr(api, "_sport_snap", lambda srv, sport: board)
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "data_dir", lambda: tmp_path)
    monkeypatch.setenv("AUTOBUILD_LOG", "1")
    monkeypatch.setitem(sports._SNAP, "nba", board)
    real = api.sq.build

    def build(*args, **kw):
        result = real(*args, **kw)
        board["index"] = moved
        return result

    saved = []

    def capture(path, at, options, slips, slug_of, source, settle_of):
        for s in slips:
            for leg in s["legs"]:
                saved.append((leg, settle_of(leg)))

    monkeypatch.setattr(autobuild_log, "record", capture)
    monkeypatch.setattr(api.sq, "build", build)
    status, body = api._generate(_Srv(), _opts(count=1))
    assert status == 200 and json.loads(body)["slips"] and len(saved) == 2
    for leg, receipt in saved:
        assert leg["line"] == receipt["ref"]["line"]
        assert receipt["ref"]["multiplier"] == (1.1 if leg["side"] == "over" else 1.2)


def test_pool_event_for_spreading_and_member_event_for_recheck_stay_distinct(monkeypatch):
    now = datetime.now(UTC)
    rows = [
        _cs2_row("a", "team-x", "slug-a", "p1", p=0.58),
        _cs2_row("b", None, "slug-a", "p2", p=0.71),
        _cs2_row("c", "team-y", "slug-b", "p3", p=0.69),
    ]
    board = _cs2_snap(rows, now)
    monkeypatch.setattr(api, "_sport_snap", lambda srv, sport: board)
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "record_of", lambda x: x["_rec"])
    monkeypatch.setenv("AUTOBUILD_CS2_CANON", "1")
    status, body = api._generate(_Srv(), _opts(count=1, sports=("cs2",)), log=False)
    assert status == 200
    got = json.loads(body)
    assert got["pool"]["matches"] == 2
    b = next(x for x in got["slips"][0]["legs"] if x["row_id"] == "b")
    assert b["event"] == "team-x"
    assert b["source_event"] == "slug-a"
