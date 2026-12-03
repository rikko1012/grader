"""dota_release_export: read-only rows for the DOTA-REL-1 check; optional tables fall back to zero rows."""
import csv
import gzip
import json
import sqlite3

import pytest

import dota_release_export as X
from gradecore import dota_release as dr

START = "2026-12-05T11:00:00+00:00"


def body(fid="f1", stat="MAPS 1-2 Kills", scope="MAPS 1-2", player="pp-77", made="2026-12-05T09:00:00+00:00", as_of=None):
    return {"id": fid, "made_at": made, "p_over": 0.55, "p_under": 0.40, "p_push": 0.05, "p_void": 0.02,
            "model_version": "dota-lane-2", "artifact_id": "a1", "source_series_id": 900, "source_player_id": 11,
            "offer_observed_at": "2026-12-05T08:59:00+00:00",
            "identity": {"sport": "dota", "offer_id": "e-1", "revision": "r1", "event_id": "pp-208164", "player_id": player,
                         "stat": stat, "scope": scope, "line": 14.5, "sides": ["over", "under"]},
            "facts": {"as_of": as_of or made, "values": {"recent_kills": 7.0, "recent_assists": 9.0},
                      "team_layer": {"forecast": {"p_over": 0.5, "p_under": 0.45, "p_push": 0.05}}}}


def journal(tmp_path, bodies, extra=None):
    p = tmp_path / "journal.db"
    with sqlite3.connect(p) as con:
        con.execute("CREATE TABLE dota_candidates(id TEXT PRIMARY KEY, made_at TEXT NOT NULL, body TEXT NOT NULL)")
        for b in bodies:
            con.execute("INSERT INTO dota_candidates VALUES(?,?,?)", (b["id"], b["made_at"], json.dumps(b)))
        for table, rows in (extra or {}).items():
            con.execute(f"CREATE TABLE {table}(observed_at TEXT, body TEXT)")
            for at, b in rows:
                con.execute(f"INSERT INTO {table} VALUES(?,?)", (at, json.dumps(b)))
    return p


def export(tmp_path, tables):
    d = tmp_path / "export"
    d.mkdir()
    for name, rows in tables.items():
        with gzip.open(d / f"{name}.csv.gz", "wt", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["x"])
            w.writeheader()
            w.writerows(rows)
    return X.ExportSource(d)


def snapshot(line="14.5", observed="2026-12-05T08:30:00+00"):
    raw = {"relationships": {"game": {"data": {"id": "208164"}}, "new_player": {"data": {"id": "77"}}}}
    return {"projection_id": "17", "observed_at": observed, "pp_player_id": "77", "player_name": "x",
            "stat_type": "MAPS 1-2 Kills", "period": "MAPS 1-2", "line": line, "odds_type": "standard",
            "start_time": "2026-12-05 11:00:00+00", "game_id": "OGDK1.0", "status": "pre_game", "raw": json.dumps(raw)}


def series(status="finished", score=("2", "0"), best_of="3"):
    return {"series_id": "900", "status": status, "started_at": "2026-12-05 11:02:00+00", "ended_at": "2026-12-05 13:00:00+00",
            "best_of": best_of, "score1": score[0], "score2": score[1]}


def games(numbers=(1, 2)):
    return [{"map_id": str(100 + n), "series_id": "900", "number": str(n), "winner_team_id": "1"} for n in numbers]


def players(kills=(8, 9), absent=(), others=False):
    out = [{"map_id": str(100 + n), "player_id": "11", "kills": str(k), "assists": "3", "deaths": "2"}
           for n, k in zip((1, 2), kills) if n not in absent]
    if others:                                   # the other nine players of each map (a complete ten-player map)
        out += [{"map_id": str(100 + n), "player_id": str(p), "kills": "1", "assists": "1", "deaths": "1"}
                for n in (1, 2) for p in (12, 13, 14, 15, 21, 22, 23, 24, 25)]
        out += [{"map_id": str(100 + n), "player_id": "16", "kills": "1", "assists": "1", "deaths": "1"} for n in absent]  # stand-in
    return out


def test_missing_journal_and_tables_give_zero_rows(tmp_path):
    rows, info = X.build(tmp_path / "absent.db", export(tmp_path, {}))
    assert rows == [] and info["forecasts"] == 0 and info["missing"]


def test_forecast_row_uses_frozen_values_and_platform_from_ids(tmp_path):
    f = X.forecast_row(body(player="ud-abc", stat="MAPS 1-2 Kills"))
    assert f["platform"] == "underdog" and f["stat"] == "kills" and f["scope"] == "maps_1_2"
    assert f["c1_mean"] == 14.0 and f["team"]["p_over"] == 0.5 and f["inputs_ok"] is True
    assert f["cohort"] == "dota-lane-2+unregistered" and f["cohort_registered"] is False
    assert X.forecast_row(body(stat="MAPS 1-2 Fantasy Points")) is None            # unsupported stat: no forecast row
    late = X.forecast_row(body(as_of="2026-12-05T09:30:00+00:00"))
    assert late["inputs_ok"] is False                                              # inputs after the forecast time


def test_build_end_to_end_with_results_and_start_from_capture(tmp_path):
    src = export(tmp_path, {"prop_line_snapshots": [snapshot()], "series": [series()], "games": games(),
                            "game_players": players()})
    rows, info = X.build(journal(tmp_path, [body()]), src)
    f = next(r for r in rows if r["kind"] == "forecast")
    assert f["start_at"] == START and f["series_start_at"] == "2026-12-05T11:02:00+00:00"
    res = next(r for r in rows if r["kind"] == "result")
    assert res["state"] == "observed" and res["actual"] == 17
    legs, excl = dr.select(rows)
    assert excl == {} and len(legs) == 1


@pytest.mark.parametrize("kw,state", [({"series": series(status="upcoming")}, "pending"),
                                      ({"absent": (2,), "others": True}, "dnp_or_standin"),
                                      # identity lens minor 5: a map without its ten player rows is a data gap, not a void
                                      ({"absent": (2,)}, "unknown")])
def test_result_states(tmp_path, kw, state):
    src = export(tmp_path, {"series": [kw.get("series", series())], "games": games(),
                            "game_players": players(absent=kw.get("absent", ()), others=kw.get("others", False))})
    out, _ = X.result_rows(src, [X.forecast_row(body())])
    assert out[0]["state"] == state and out[0]["actual"] is None


def test_scoped_map_not_played_is_a_void(tmp_path):
    b = body(stat="MAP 3 Kills", scope="MAP 3")
    src = export(tmp_path, {"series": [series(score=("2", "0"))], "games": games(), "game_players": players()})
    out, _ = X.result_rows(src, [X.forecast_row(b)])
    assert out[0]["state"] == "void_map_not_played"


def test_capture_lane_tables_are_read_when_present(tmp_path):
    obs = {"platform": "underdog", "offer_id": "u1", "revision": "r", "event_id": "ud-9", "player_id": "ud-abc",
           "stat": "Kills on Maps 1+2", "scope": "MAPS 1-2", "line": 12.5, "offered_sides": ["over"],
           "start_at": START, "variant": "standard"}
    j = journal(tmp_path, [], {"dota_offer_captures": [("2026-12-05T08:00:00+00:00", obs)],
                               "dota_board_captures": [("2026-12-05T08:00:00+00:00", {"platform": "underdog"})]})
    rows, info = X.journal_rows(j)
    kinds = sorted(r["kind"] for r in rows)
    assert kinds == ["capture", "observation"] and info["dota_offer_captures"] == 1
    assert next(r for r in rows if r["kind"] == "observation")["scope"] == "maps_1_2"


def test_journal_is_opened_read_only(tmp_path):
    j = journal(tmp_path, [body()])
    before = j.read_bytes()
    X.journal_rows(j)
    assert j.read_bytes() == before
    src = X.journal_rows.__code__.co_consts
    assert any("mode=ro" in str(c) for c in src)


def test_db_source_forces_a_read_only_session(monkeypatch):
    seen = {}

    class Con:
        def set_session(self, **kw):
            seen["session"] = kw

    import types
    fake = types.SimpleNamespace(connect=lambda dsn, **kw: seen.update(kw) or Con())
    monkeypatch.setitem(__import__("sys").modules, "psycopg2", fake)
    monkeypatch.setitem(__import__("sys").modules, "psycopg2.extras", types.SimpleNamespace(RealDictCursor=object))
    X.DbSource("postgresql://reader@x/db")
    assert seen["options"] == "-c default_transaction_read_only=on -c statement_timeout=60000"
    assert seen["session"] == {"readonly": True}
    assert all("INSERT" not in q.upper() and "UPDATE" not in q.upper() and "DELETE" not in q.upper()
               for q in X.DbSource.QUERIES.values())


def test_adjusted_odds_snapshot_sides_are_unknown(tmp_path):
    adj = snapshot()
    raw = json.loads(adj["raw"]); raw["attributes"] = {"adjusted_odds": True}; adj["raw"] = json.dumps(raw)
    rows = X.snapshot_rows(export(tmp_path, {"prop_line_snapshots": [snapshot(), adj]}))
    assert [r["offered_sides"] for r in rows] == [["over", "under"], None]
