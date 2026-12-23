"""Dec 23, 2026: the site ran out of memory at 14:15, 15:23 and 17:30 UTC, each time in the minute of the LoL worker's half-hourly
rebuild, which held whole source tables, and both of its passes at once (1,031 MB). A rebuild now reads row by row, keeps only the
fields it uses, frees the first pass before the second, and waits while the container has no room. Teams, players and numbers are
test data."""
import gc
import json
import tracemalloc
import weakref

import pytest

from lol.center import build, export, forecast, learning, match, slips, store, worker
from lol.tests.test_center import ROLES, con, load_world, roster  # noqa: F401


def both_sources(con):
    """load_world's series (2 games) also stands in the LoL Esports feed, with the same box scores."""
    load_world(con)
    put = lambda tbl, rows, key: store.put_rows(con, tbl, rows, key, lambda r: "2026-10-10 09:00:00", None, "2026-10-11T00:00:00Z")
    put("LE:Match", [{"match_id": "L1", "league_slug": "test", "league": "Test", "start": "2026-10-10T09:00:00Z", "best_of": 3, "extra": "x",
                      "teams": [{"id": "a", "name": "Alpha Esports", "code": "ALP", "game_wins": 2},
                                {"id": "b", "name": "Beta Gaming", "code": "BET", "game_wins": 0}],
                      "games": [{"number": n, "id": f"e{n}", "state": "completed"} for n in (1, 2)]}], lambda r: r["match_id"])
    for n, blue, red, kb, kr, at in ((1, "a", "b", (1, 2, 3, 4, 0), (0, 1, 1, 2, 0), "09:05"), (2, "b", "a", (0, 1, 2, 1, 0), (3, 1, 4, 2, 1), "09:50")):
        put("LE:Game", [{"game_id": f"e{n}", "match_id": "L1", "number": n, "start": f"2026-10-10T{at}:00Z", "duration_s": 1890, "patch": "16.20",
                         "blue_team_id": blue, "red_team_id": red, "blue_kills": sum(kb), "red_kills": sum(kr), "extra": "x",
                         "winner_side": "blue" if blue == "a" else "red", "winner_basis": "test"}], lambda r: r["game_id"])
        put("LE:PlayerGame", [{"game_id": f"e{n}", "match_id": "L1", "number": n, "player_id": f"{t}{i}", "name": f"{t}{i}", "team_id": t, "side": side,
                               "role": ROLES[i].lower(), "champion": "x", "kills": k, "deaths": 1, "assists": 2, "cs": 200, "gold": 1, "extra": "x"}
                              for side, t, ks in (("blue", blue, kb), ("red", red, kr)) for i, k in enumerate(ks)],
            lambda r: f"{r['game_id']}|{r['player_id']}")
    con.commit()


class Row(dict):
    """A source row that tells when the build reads a field it does not keep."""
    dropped = frozenset()

    def _see(self, k):
        assert k not in self.dropped, f"the build reads {k!r}, which build.KEEP leaves out"

    def get(self, k, d=None):
        self._see(k)
        return dict.get(self, k, d)

    def __getitem__(self, k):
        self._see(k)
        return dict.__getitem__(self, k)


@pytest.fixture
def rows_seen(monkeypatch):
    real, seen = store.each_row, []

    def each(con, tbl, keep=None, where="", args=()):
        for full in real(con, tbl, None, where, args):
            r = Row(full if keep is None else {k: full[k] for k in keep if k in full})
            r.dropped = frozenset(full) - frozenset(r)
            seen.append((tbl, weakref.ref(r)))
            yield r
    monkeypatch.setattr(store, "each_row", each)
    return seen


def test_every_field_the_build_reads_is_kept(con, rows_seen):  # noqa: F811
    both_sources(con)
    out = build.build(con)
    assert out["cross_source_links"] > 0 and out["games"] == 2 and out["crosscheck"]["series"] == 1       # both passes and the check ran
    assert {t for t, _ in rows_seen} >= set(build.KEEP) | {"PlayerRedirects", "TeamRedirects"} - {"TeamRedirects"}


def test_the_first_pass_is_gone_before_the_second_begins(con, rows_seen, monkeypatch):  # noqa: F811
    both_sources(con)
    real, alive = build._pass, []

    def one(con, at, again):
        gc.collect()
        alive.append(sum(r() is not None for _, r in rows_seen))
        return real(con, at, again)
    monkeypatch.setattr(build, "_pass", one)
    build.build(con)
    assert len(alive) == 2 and len(rows_seen) > 40 and alive == [0, 0]


def test_rows_come_one_by_one_in_the_same_order(con):  # noqa: F811
    load_world(con)
    it = store.each_row(con, "ScoreboardPlayers", ("Link", "Team", "not there"))
    assert iter(it) is it and list(it) == [{"Link": r["Link"], "Team": r["Team"]} for r in store.current_rows(con, "ScoreboardPlayers")]


def test_the_export_writes_players_in_id_order_and_tells_equal_names_apart(con):  # noqa: F811
    load_world(con)
    con.execute("UPDATE lp_rows SET data = json_set(data, '$.Name', 'Same') WHERE tbl = 'ScoreboardPlayers' AND "
                "json_extract(data, '$.Team') = 'Beta Gaming'")
    build.build(con)
    from lol import history
    games, players, counts = export.rows(con)
    i, k = history.PLAYER_COLS.index("player_id"), history.PLAYER_COLS.index("player_key")
    first = [p for p in players if p[0] == games[0]["game_key"]]
    assert len(first) == 10 and [p[i] for p in first] == sorted(p[i] for p in first) and len({p[k] for p in first}) == 10
    assert counts["player_key_from_id"] == 8


def _league(con, series=150):
    """A store of 450 games and 4,500 player rows as wide as the real ones, written without holding them."""
    wide = {f"Column{i}": f"some longer text number {i}" for i in range(25)}
    teams = [f"Team {i}" for i in range(20)]

    def put(tbl, rows):
        for key, r in rows:
            con.execute("INSERT INTO lp_rows VALUES (?, ?, 1, 'x', ?, NULL, 'x', 'x', NULL)", (tbl, key, json.dumps(dict(wide, **r))))
            con.execute("INSERT INTO lp_current VALUES (?, ?, 1, 'x', NULL, 'x', NULL)", (tbl, key))
    names = [n for t in teams for n in (f"{t}{r}" for r in ROLES)]
    put("Teams", ((t, {"OverviewPage": t, "Name": t}) for t in teams))
    put("Players", ((n, {"OverviewPage": n, "ID": n}) for n in names))
    put("PlayerRedirects", ((n, {"OverviewPage": n, "AllName": n}) for n in names))
    pairs = [(f"M{s:04d}", teams[s % 20], teams[(s + 1 + s // 20) % 20], f"2026-10-{1 + s % 28:02d} 10:00:00") for s in range(series)]
    put("MatchSchedule", ((m, {"MatchId": m, "Team1": a, "Team2": b, "BestOf": "3", "DateTime_UTC": d}) for m, a, b, d in pairs))
    games = [(f"{m}_{n}", m, a, b, d, n) for m, a, b, d in pairs for n in (1, 2, 3)]
    put("MatchScheduleGame", ((g, {"GameId": g, "MatchId": m, "N_GameInMatch": str(n)}) for g, m, a, b, d, n in games))
    put("ScoreboardGames", ((g, {"GameId": g, "MatchId": m, "Team1": a, "Team2": b, "DateTime_UTC": d, "Winner": "1", "N_GameInMatch": str(n)})
                            for g, m, a, b, d, n in games))
    put("ScoreboardPlayers", ((f"{g}{t}{r}", {"GameId": g, "Link": f"{t}{r}", "Name": f"{t}{r}", "Team": t, "TeamVs": o, "Role": r, "Side": s, "Kills": "2"})
                              for g, m, a, b, d, n in games for t, o, s in ((a, b, "1"), (b, a, "2")) for r in ROLES))
    con.commit()


def test_a_rebuild_and_its_export_need_little_memory(con):  # noqa: F811
    _league(con)
    for what, work, most in (("rebuild", lambda: build.build(con, "2026-12-23T18:00:00Z"), 9.0), ("export", lambda: export.rows(con), 6.0)):
        gc.collect()
        tracemalloc.start()
        try:
            work()
            peak = tracemalloc.get_traced_memory()[1] / 1e6
        finally:
            tracemalloc.stop()
        print(what, round(peak, 1), "MB")
        assert peak < most, what
    assert con.execute("SELECT COUNT(*) FROM c_player_games").fetchone()[0] == 4500


# ---------------------------------------------------------------- waiting for room
def _memory(monkeypatch, used, clean):
    import membudget
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295.0, "container_mb": used, "container_detail_mb": {"inactive_file": clean}})


def test_room_counts_only_file_pages_the_system_can_drop(monkeypatch):
    monkeypatch.delenv("LOL_BUILD_ROOM_MB", raising=False)
    monkeypatch.setattr(worker, "ROOM", {"waited": 0, "since": None})
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE))
    _memory(monkeypatch, 4290.0, 900.0)
    assert worker.room("build") and worker.ROOM["waited"] == 0
    _memory(monkeypatch, 4290.0, 300.0)
    assert not worker.room("build") and not worker.room("export")
    assert worker.ROOM["waited"] == 2 and worker.ROOM["last"]["job"] == "export" and worker.STATE["waiting_for_room"]["since"]
    monkeypatch.setenv("LOL_BUILD_ROOM_MB", "0")
    assert worker.room("build")
    monkeypatch.delenv("LOL_BUILD_ROOM_MB")
    import membudget
    monkeypatch.setattr(membudget, "process_memory", lambda: {})                       # not measured (this PC): as before
    assert worker.room("build")
    monkeypatch.setattr(membudget, "process_memory", lambda: 1 / 0)
    assert worker.room("build")


@pytest.mark.parametrize("clean, builds", [(100.0, 0), (1500.0, 1)])
def test_a_rebuild_without_room_stays_asked_for_and_the_board_goes_on(con, tmp_path, monkeypatch, clean, builds):  # noqa: F811
    _memory(monkeypatch, 4290.0, clean)
    monkeypatch.setattr(worker, "ROOM", {"waited": 0, "since": None})
    monkeypatch.setattr(worker, "OUT", tmp_path)
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE, errors=[]))
    store.set_meta(con, "built_at", "2026-10-20T00:00:00Z")
    store.set_meta(con, "last_export", {"at": "2026-10-20T00:00:00Z"})
    store.set_meta(con, "dirty", "2026-10-20T00:00:00Z")
    (store.db_path().parent / "rebuild.flag").write_text("x")                           # the admin's "build now": the window is open
    con.commit()
    done, naps = [], []
    monkeypatch.setattr(worker, "build_window", lambda c, *a: (done.append(1), store.set_meta(c, "dirty", None), c.commit()))
    monkeypatch.setattr(worker, "lc1_autofit", lambda c: None)
    for mod, name, value in ((match, "link_open_markets", {}), (forecast, "settle_all", {}), (slips, "member_summary", {}), (learning, "dashboard", {})):
        monkeypatch.setattr(mod, name, lambda c, v=value: v)
    monkeypatch.setattr(forecast, "run", lambda c, **k: {})
    monkeypatch.setattr(forecast, "board", lambda c: {"rows": []})
    monkeypatch.setattr(slips, "build", lambda *a, **k: {})

    class Stop(BaseException):
        pass

    def sleep(s):
        naps.append(s)
        raise Stop
    monkeypatch.setattr(worker.time, "sleep", sleep)
    with pytest.raises(Stop):
        worker.build_loop()
    assert len(done) == builds and (tmp_path / "board.json").exists()
    assert bool(store.get_meta(con, "dirty")) == (builds == 0) and worker.ROOM["waited"] == (0 if builds else 1)


# ---------------------------------------------------------------- one helper job at a time
def test_a_rebuild_waits_while_another_helper_job_runs_and_the_board_goes_on(con, tmp_path, monkeypatch):  # noqa: F811
    import membudget
    monkeypatch.setattr(membudget, "process_memory", lambda: {})
    other = membudget.take_turn("dota-pass", 350)
    done = []
    for how in ("busy", "free"):
        if how == "free":
            other.release()
        with worker.turn("lol-build") as mine:
            done.append(mine)
    assert done == [False, True] and membudget.jobs()["lol-build"]["state"] == "idle"
    export = type("E", (), {"export": staticmethod(lambda c: {"games": 1})})
    monkeypatch.setattr(worker, "STATE", dict(worker.STATE))
    store.set_meta(con, "export_pending", {"since": store.now_iso(), "tries": 0, "next": 0})
    other = membudget.take_turn("learning", 500)
    assert worker.export_step(con, export) is None and store.get_meta(con, "export_pending")["tries"] == 0      # still asked for
    other.release()
    assert worker.export_step(con, export) == {"games": 1} and store.get_meta(con, "export_pending") is None


def test_the_first_rebuild_after_a_start_comes_when_the_site_is_warm(con, monkeypatch):  # noqa: F811
    assert worker.first_build_s(con) == 300                                  # nothing built yet
    store.set_meta(con, "built_at", "2026-12-23T00:00:00Z")
    assert worker.first_build_s(con) == 900
    monkeypatch.setenv("SCOUT_QUIET_START", "0")
    assert worker.first_build_s(con) == 300
