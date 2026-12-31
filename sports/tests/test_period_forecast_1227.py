"""The sports service sends what a period projection needs: the tested-player mark and the same games' full, half and quarter totals."""
import time

import pytest

from sports import board_view, listed_research as research, snapshots
from sports.tests.test_nfl_period_gaps_1220 import NOW, GOOD_61, ZERO, build, row
from types import SimpleNamespace

FLAG = "SPORTS_PROJ_PERIOD_1227"


def forecast(**kw):
    return dict(dict(model_version="sm-1", projection_mean=21.4, p_over=.5, p_under=.5, p_push=0., forecast_at="2026-12-27T10:00:00Z", research_only=True,
                     for_revision=False, line=20.5, league="nba", stat="points", scope="full_game", reason_codes=[]), **kw)


def mark(**kw):
    return snapshots.compact_forecasts({"f": forecast(**kw)}, [{"quotes": [{"forecast_id": "f"}], "kalshi_near": []}])["f"]


def test_mark(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    assert mark()["tp"] == 1
    for kw in (dict(reason_codes=[board_view.OVP_CODE]), dict(stat="pra"), dict(scope="q1"), dict(model_version="mc-1"), dict(league="nfl")):
        assert "tp" not in mark(**kw)
    on = mark()
    nfl = dict(league="nfl", stat="rec")
    assert mark(**nfl)["tp"] == 1 and "tp" not in mark(league="nfl", stat="rush_yds")
    monkeypatch.setenv(FLAG, "nba")
    assert mark() == on and "tp" not in mark(**nfl)
    monkeypatch.setenv(FLAG, "nfl")
    assert "tp" not in mark() and mark(**nfl)["tp"] == 1
    monkeypatch.setenv(FLAG, "0")
    off = mark()
    assert "tp" not in off and off == {k: v for k, v in on.items() if k != "tp"}


def test_sums_are_the_same_games(monkeypatch):
    # the shared plays are carries; which stats are open is the fitted file's matter, not that of the counting
    monkeypatch.setitem(research.period_forecast.STATS, "nfl", ("rec", "rec_yds", "rush_yds"))
    db, logs = build([GOOD_61, ZERO, GOOD_61, ZERO])
    monkeypatch.setattr(research, "store", SimpleNamespace(plays=lambda _r, _lg, eid: [dict(p) for p in logs[eid]]))
    rows = [row("first_half"), row("full_game")]
    plain = research.compute(db, "nfl", rows, NOW, time.monotonic() + 30)
    sums = {}
    assert research.compute(db, "nfl", rows, NOW, time.monotonic() + 30, sums=sums) == plain
    key = research.binding("nfl", rows[0])
    assert sums[key] == [122, 102, 80] and research.binding("nfl", rows[1]) not in sums
    assert sum(v for _, _, v in plain[key][1]) == sums[key][1]


def test_the_file_carries_the_sums_only_when_they_fit(tmp_path, monkeypatch):
    import json
    from sports import listed
    from sports.tests.test_period_inventory_1213 import game_db
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    root = tmp_path / "new_sports"
    root.mkdir()
    game_db(tmp_path / "games.db").close()
    r = listed.make_row("line", NOW + 200, "game", "1", "One Player", "GSW", "SAS", "G", "points", "Points", "full_game", 5.5, True, True)
    listed.write(root, "nba", "prizepicks", dict(v=1, league="nba", book="prizepicks", at=NOW, rows=[r]))
    key, real = research.binding("nba", r), research.compute

    def compute(*a, sums=None, **kw):
        out = real(*a, **kw)
        if sums is not None:
            sums.update({key: [60, 31, 14], "not published": [1, 1, 1]})
        return out
    monkeypatch.setattr(research, "compute", compute)

    def written(flag):
        monkeypatch.setenv(FLAG, flag)
        final = root / "listed-nba-stats.json"
        final.unlink(missing_ok=True)
        assert research.run(root, at=NOW) == {"nba": 1}
        return final.read_bytes()
    off, on = written("0"), written("1")
    assert json.loads(on) == dict(json.loads(off), period_sums={key: [60, 31, 14]})
    days = json.loads(off).pop("game_days")                    # the games' own days come last and take only what is left (PC-08)
    pack = len(b',"game_days":' + json.dumps(days, separators=(",", ":")).encode())
    monkeypatch.setattr(research, "WIRE_LIMIT", len(on) - pack - 1)
    tight, plain = json.loads(written("1")), json.loads(off)
    assert "period_sums" not in tight
    assert dict(tight, game_days=0) == dict(plain, game_days=0)
    monkeypatch.setattr(research, "WIRE_LIMIT", len(on) - 1)
    assert json.loads(written("1")) == {k: v for k, v in json.loads(on).items() if k != "game_days"}
