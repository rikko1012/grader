"""NFL season refresh never replaces good rows with a partial read (audit 2026-11-28, datasets.nfl_build):
- default ON: one transaction per season - a kill while the snap counts load leaves the previous season rows (main
  committed the stats first, so every row lost its snap share and the zero-participation rows were gone);
- sk-1 (SPORTS_NFL_SNAPS_KEEP, default ON since unpark-2 2026-12-20, =0 rolls back): a snap / play-by-play file that cannot be fetched is read from its last
  saved copy; with no copy the season is kept as it was and the refresh retries next run. Off = old behaviour.
No network. Every team, player and number is a TEST FIXTURE."""
import io

import pytest

from sports import net
from sports.model import datasets, fwd

G = ("season,game_id,gameday,gametime,game_type,week,home_team,away_team,home_score,away_score,spread_line,"
     "total_line,location,stadium_id,roof,temp,wind,espn\n")
S = ("game_id,player_id,player_display_name,position,position_group,team,opponent_team,week,season_type,"
     "receptions,receiving_yards,targets\n")
SN = "game_id,pfr_player_id,team,position,offense_snaps,offense_pct\n"
PBP = "game_id,posteam,play_type,yardline_100,receiver_player_id,rusher_player_id\n"


def _files(weeks):
    games, stats, snaps, pbp = G, S, SN, PBP
    for wk in weeks:
        gid = f"2026_{wk:02d}_KC_BAL"
        games += f"2026,{gid},2026-10-{10 + wk:02d},13:00,REG,{wk},BAL,KC,24,21,2.5,47.5,Home,S2,dome,,,{900 + wk}\n"
        stats += f"{gid},P1,Test Receiver,WR,WR,BAL,KC,{wk},REG,{wk},{10 * wk},{wk + 2}\n"
        snaps += f"{gid},PFR1,BAL,WR,{40 + wk},0.{60 + wk}\n{gid},PFR2,BAL,TE,20,0.30\n"   # P2 played, no stats
        pbp += f"{gid},BAL,pass,15,P1,NA\n"
    return {"games.csv": games, "players.csv": "gsis_id,espn_id,pfr_id\nP1,E1,PFR1\nP2,E2,PFR2\n",
            "stats_player_week_2026.csv": stats, "snap_counts_2026.csv": snaps, "play_by_play_2026.csv.gz": pbp}


def _state(con):
    return [tuple(r) for r in con.execute("SELECT game_id, player_id, rec, offense_snaps, offense_pct, rz_targets "
                                          "FROM nfl_pg ORDER BY game_id, player_id")]


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_SNAPS_KEEP", "0")
    c = datasets.connect(tmp_path / "h.db")
    datasets.nfl_build(c, seasons=(2026,), files=_files([7]))
    yield c
    c.close()


class Killed(BaseException):
    pass


class _DiesMidway:
    """A snap file whose read is killed after its header (the scheduler's 900 s SIGKILL mid-season)."""
    def __iter__(self):
        yield SN
        raise Killed()


def test_a_kill_while_snaps_load_keeps_the_previous_season(con):
    before = _state(con)
    assert any(r[1] == "P2" for r in before) and all(r[4] is not None for r in before)   # zero row + snap share
    f = _files([7, 8])
    f["snap_counts_2026.csv"] = _DiesMidway()
    with pytest.raises(Killed):
        datasets.nfl_build(con, seasons=(2026,), files=f)
    con.rollback()                                       # the process is gone: nothing uncommitted survives
    assert _state(con) == before


def _fail_optional(monkeypatch, saved):
    """snap counts + play-by-play answer 404; `saved` = their last downloaded copies on disk (any age)."""
    real = datasets._download
    d = datasets.db_path().parent / "files"
    d.mkdir(parents=True, exist_ok=True)
    if saved:
        import gzip
        (d / "snap_counts_2026.csv").write_text(saved["snap_counts_2026.csv"], encoding="utf-8")
        (d / "play_by_play_2026.csv.gz").write_bytes(gzip.compress(saved["play_by_play_2026.csv.gz"].encode()))

    def fake(c, name, url, gz=False):
        if name.startswith(("snap_counts", "play_by_play")):
            raise net.HttpError(404, url)
        return real(c, name, url, gz)
    monkeypatch.setattr(datasets, "_download", fake)


def _new_week_without_optional(weeks):
    f = _files(weeks)
    del f["snap_counts_2026.csv"], f["play_by_play_2026.csv.gz"]
    return f


def test_off_a_missing_snap_file_still_reloads_the_season_without_it(con, monkeypatch):
    _fail_optional(monkeypatch, _files([7]))
    out = datasets.nfl_build(con, seasons=(2026,), files=_new_week_without_optional([7, 8]))
    assert "unavailable" in out["snaps_2026"] and "unavailable" in out["pbp_2026"]
    st = _state(con)
    assert [r[1] for r in st] == ["P1", "P1"] and all(r[4] is None and r[5] is None for r in st)   # the old defect


def test_sk1_reads_the_saved_copy_when_the_fetch_fails(con, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_SNAPS_KEEP", "1")
    _fail_optional(monkeypatch, _files([7]))             # the saved copy predates week 8
    out = datasets.nfl_build(con, seasons=(2026,), files=_new_week_without_optional([7, 8]))
    assert out["snaps_2026"] == 2 and out["zero_rows_2026"] == 1 and "saved_copy_snap_counts_2026.csv" in out
    st = {(r[0], r[1]): r for r in _state(con)}
    assert st[("2026_07_KC_BAL", "P1")][4] == pytest.approx(0.67) and st[("2026_07_KC_BAL", "P1")][5] == 1
    assert ("2026_07_KC_BAL", "P2") in st                # the zero-participation row is still there
    assert st[("2026_08_KC_BAL", "P1")][2] == 8 and st[("2026_08_KC_BAL", "P1")][4] is None   # week 8: no data made up


def test_sk1_with_no_saved_copy_keeps_the_season_and_retries(tmp_path, con, monkeypatch):
    monkeypatch.setenv("SPORTS_NFL_SNAPS_KEEP", "1")
    before = _state(con)
    _fail_optional(monkeypatch, None)
    out = datasets.nfl_build(con, seasons=(2026,), files=_new_week_without_optional([7, 8]))
    assert out["kept_previous"] and _state(con) == before
    con.close()
    res = fwd.refresh_nfl("2026-10-27T12:00:00Z", path=tmp_path / "h.db", files=_new_week_without_optional([7, 8]))
    assert res["state"] == "partial"
    c = datasets.connect(tmp_path / "h.db")
    assert c.execute("SELECT v FROM meta WHERE k = 'nfl_refresh_at'").fetchone() is None    # tried again next run
    c.close()


def test_with_every_file_present_sk1_changes_nothing(tmp_path, monkeypatch):
    out = {}
    for flag in ("0", "1"):
        monkeypatch.setenv("SPORTS_NFL_SNAPS_KEEP", flag)
        c = datasets.connect(tmp_path / f"h{flag}.db")
        datasets.nfl_build(c, seasons=(2026,), files=_files([7]))
        datasets.nfl_build(c, seasons=(2026,), files=_files([7, 8]))
        out[flag] = (_state(c), [tuple(r) for r in c.execute("SELECT * FROM nfl_tg ORDER BY 1, 2")])
        c.close()
    assert out["0"] == out["1"] and len(out["0"][0]) == 4
