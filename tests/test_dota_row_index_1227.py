"""Replay the two SQL result shapes with the actual psycopg row implementations."""
import json
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from psycopg2.extras import DictCursor, DictRow, RealDictCursor, RealDictRow

import dota_forecast_worker as worker
import dota_projection_data as data


def read_rows(monkeypatch, lanes, expected, *, too_many=False):
    start = datetime(2026, 12, 24, tzinfo=timezone.utc)
    end = start + timedelta(minutes=37)
    game = dict(map_id=200, series_id=25, number=1, radiant_team_id=3, dire_team_id=4,
                series_start=start, ended_at=end, observed_at=end, game_seen=end, player_seen=end,
                score1=1, score2=0, duration_seconds=2220, winner_team_id=3, best_of=1)
    games = [dict(game, team_id=3 + i//5, player_id=i+1, nickname="p"+str(i),
                  hero_id=i+90, role=i%5+1, kills=i, deaths=4, assists=i+3) for i in range(10)]
    signals = [dict(map_id=200, player_id=i+1, hero_id_valve=i+90,
                    fetched_at=end+timedelta(minutes=1), lane_role=2, is_radiant=i<5,
                    gold_10=2800+i, lh_10=None) for i in range(10)]
    results = [[{k: lanes for k in data.NEW_TABLES}],
               [{"table_name": k} for k in data.TIMED_TABLES] if lanes else [], games]
    if lanes and not too_many:
        results.append(signals)
    calls = []

    class Connection:
        closed = False

        def cursor(self, cursor_factory):
            assert cursor_factory is expected
            return self

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def close(self):
            self.closed = True

        def execute(self, sql, args=None):
            calls.append((sql, args))
            rows = results.pop(0)
            if expected is RealDictCursor or not rows:
                self.batch = [RealDictRow(r) for r in rows]
                return
            columns = tuple(rows[0])
            self.description = columns
            self.index = OrderedDict((k, i) for i, k in enumerate(columns))
            self.batch = []
            for row in rows:
                packed = DictRow(self)
                packed[:] = row.values()
                self.batch.append(packed)

        def fetchone(self):
            return self.batch[0]

        def fetchall(self):
            return self.batch

    con = Connection()
    monkeypatch.setattr(worker.cap, "ro_connect", lambda: con)
    if too_many:
        monkeypatch.setattr(worker, "MAP_ROWS_LIMIT", 9)
        with pytest.raises(ValueError, match="exceeds row budget"):
            worker.read_maps()
        assert con.closed and not results
        return
    maps = worker.read_maps()
    assert con.closed and not results and len(maps) == 1
    assert maps[0]["timing_verified"] is lanes
    assert len(maps[0]["players"]) == 10 and maps[0]["players"][0]["kills"] == 0
    if lanes:
        assert maps[0]["lanes"][10]["gold_10"] == 2809
    else:
        assert "lanes" not in maps[0]
    return calls, json.dumps(maps, separators=(",", ":"), allow_nan=False)


@pytest.mark.parametrize("lanes", [True, False])
def test_named_row_index_preserves_both_exports_and_exact_queries(monkeypatch, lanes):
    monkeypatch.delenv("SCOUT_DOTA_ROW_INDEX", raising=False)
    monkeypatch.delenv("SCOUT_DOTA_FIT_BOUNDED", raising=False)
    indexed = read_rows(monkeypatch, lanes, DictCursor)
    monkeypatch.setenv("SCOUT_DOTA_ROW_INDEX", "0")
    assert read_rows(monkeypatch, lanes, RealDictCursor) == indexed
    monkeypatch.delenv("SCOUT_DOTA_ROW_INDEX")
    monkeypatch.setenv("SCOUT_DOTA_FIT_BOUNDED", "0")
    assert read_rows(monkeypatch, lanes, RealDictCursor) == indexed


def test_named_row_index_still_closes_over_limit_export(monkeypatch):
    monkeypatch.setenv("SCOUT_DOTA_ROW_INDEX", "1")
    read_rows(monkeypatch, True, DictCursor, too_many=True)
