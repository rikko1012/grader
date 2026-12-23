"""The four parts of sports-fast-1223 together: what one of them writes or skips never misleads another."""
import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from sports import adapters, board_keep, config, event_marks, results_public as rp, scheduler, snapshots, store, without, worker
from sports.model import forward_slate
from sports.tests import helpers as h
from sports.tests import sched_sim as sim
from sports.tests.test_board_keep_1223 import clock  # noqa: F401
from sports.tests.test_results_cache_1210 import season  # noqa: F401
from sports.tests.test_sched_sweep_1212 import mini  # noqa: F401

E1, E2 = "nba:espn:1", "nba:espn:2"


# ------------------------------------------------------------------------------ the forecast run and the Results page
def test_a_forecast_run_does_not_make_the_results_page_again(season, monkeypatch):  # noqa: F811
    now = ["2026-11-05T12:00:00Z"]
    monkeypatch.setattr(rp, "now_utc", lambda: now[0])
    monkeypatch.setattr("sports.auto_build_results.Reliability.result", lambda self, con, until=None: {})
    from sports.model import forward_known, learning, pipeline
    model = config.DATA_DIR / "model"
    model.mkdir(parents=True, exist_ok=True)
    with store.opened() as con:
        assert not rp.build(con).get("unchanged")
        for f in (forward_known.path("nba"), pipeline._shown_path("nfl"), pipeline.keep_path("nba"), learning.state_path(),
                  model / "nba-rotation.json", model / "nba-starter-changes.json"):
            assert f.parent == model
            f.write_text(json.dumps({"at": f.name}), encoding="utf-8")
            assert rp.build(con).get("unchanged"), f.name
        (model / "cal_mi.json").write_text("{}", encoding="utf-8")             # a file grades are read from
        assert not rp.build(con).get("unchanged")


# ----------------------------------------------------------------------------- one read = its lines and its withdrawals
def _read(monkeypatch, tmp_path, flag):
    """PrizePicks listed a, b and c; the next read has a at a new line, a new d and a broken row. What another connection
    sees between the writes, the answer, and the rows at the end."""
    monkeypatch.setenv("SPORTS_OFFERS_ONE_TX_1223", flag)
    first, then = "2026-10-23T20:00:00Z", "2026-10-23T20:05:00Z"
    mk = lambda k, line, at, **kw: h.offer(oid=f"pp:{k}", event_id=E1, line=line, observed_at=at, **kw)     # noqa: E731
    between = []
    with closing(store.connect(tmp_path / f"{flag}.db")) as con, closing(store.connect(tmp_path / f"{flag}.db")) as other:
        worker._store_offers(con, "prizepicks", "nba", adapters.Batch(records=[mk(k, 20.5, first) for k in "abc"]), first, True)
        put, real = store.put_many, store.quarantine_many

        def look():
            between.append({o.offer_id[3:]: (o.line, o.availability) for _, o in store.offers(other, league="nba", limit=99)})
        monkeypatch.setattr(store, "put_many", lambda *a, **k: (put(*a, **k), look())[0])
        monkeypatch.setattr(store, "quarantine_many", lambda *a, **k: (real(*a, **k), look())[0])
        broken = replace(mk("e", 9.5, then), scope="nope")
        res = worker._store_offers(con, "prizepicks", "nba", adapters.Batch(records=[mk("a", 21.5, then), broken, mk("d", 7.5, then)]), then, True)
        monkeypatch.setattr(store, "put_many", put)
        monkeypatch.setattr(store, "quarantine_many", real)
        rows = [tuple(r) for r in con.execute("SELECT source_key, revision, known_at, content_hash, late FROM records ORDER BY source_key, revision")]
        bad = con.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0]
    return between, res, rows, bad


def test_nobody_sees_the_new_lines_beside_the_withdrawn_ones(monkeypatch, tmp_path):
    end = {"a": (21.5, "open"), "b": (20.5, "removed"), "c": (20.5, "removed"), "d": (7.5, "open")}
    seen, res, rows, bad = _read(monkeypatch, tmp_path, "1")
    before, res0, rows0, bad0 = _read(monkeypatch, tmp_path, "0")
    assert seen and all(x == end for x in seen)
    assert before[0]["b"] == (20.5, "open") and before[0]["a"] == (21.5, "open") and before[-1] == end      # as it was
    assert res == res0 and rows == rows0 and bad == bad0 == 1
    assert res["removed"] == 2 and res["invalid"] == 1 and res["revision"] == 1 and res["inserted"] == 1


# -------------------------------------------------------------------------------------------- what "unchanged" means
def _slates(con, folder, now):
    """The current offers as the board build and as the forecast run keep them: {identity: row}, and whether kept."""
    b = board_keep.Slate(con, "nba", [E1, E2], now, folder)
    b.read()
    b.save()
    w = forward_slate.open_window(con, "nba")
    w.read({E1, E2}, now)
    return ({k: r for k, r in b.heads.items() if k[0] not in forward_slate.UNUSED}, {k: v[1] for k, v in w.slate.heads.items()},
            (b.used, w.report["kept"], w.why))


def test_the_board_and_the_forecast_run_keep_the_same_offers(tmp_path):
    mk = lambda k, line, m, ev=E1, p="prizepicks", **kw: h.offer(oid=k, platform=p, event_id=ev, line=line,    # noqa: E731
                                                                 observed_at=f"2026-10-23T{18 + m // 60}:{m % 60:02d}:00Z", **kw)
    steps = [[mk("a", 20.5, 0), mk("b", 9.5, 0), mk("c", 3.5, 0, E2), mk("x", 1.5, 0, p="unibet_au"), mk("f", 21.5, 0, p="fanduel")],
             [mk("a", 21.5, 10), mk("b", 9.5, 10)], [mk("c", 3.5, 20, "nba:espn:9"), mk("b", 9.5, 20, availability="removed")],
             [mk("b", 9.5, 30), mk("c", 3.5, 30, E2), mk("a", 20.5, 30)]]
    with closing(store.connect(tmp_path / "s.db")) as con:
        for i, recs in enumerate(steps):
            store.put_many(con, recs)
            now = f"2026-10-23T18:{i * 10 + 5:02d}:00Z"
            board, forecast, how = _slates(con, tmp_path / "keep", now)
            assert board == forecast and len(board) >= 3, i
            assert how == (("kept", 1, None) if i else how), i


def test_another_store_with_more_rows_is_read_whole_by_everyone(season, tmp_path):  # noqa: F811
    """A restored copy that has grown past the kept row: the number alone says "nothing removed", the row's name does not."""
    now = "2026-11-05T12:00:00Z"
    with store.opened() as con:
        def state():
            marks = {}
            event_marks.read(con, "nba", marks)
            b = board_keep.Slate(con, "nba", ["nba:espn:901"], now, tmp_path)
            b.read()
            b.save()
            return bool(marks.get("full")), b.used, without._history(con, "nba", now, now)[2]
        state()
        assert state() == (False, "kept", {"games": 0})
        top = con.execute("SELECT MAX(rid) FROM records").fetchone()[0]
        con.execute("UPDATE records SET record_id = record_id || 'x' WHERE rid = ?", (top,))
        con.commit()
        assert state() == (True, "another store", {"full": True})
        assert state() == (False, "kept", {"games": 0})


# ---------------------------------------------------------------------------------------------- a read during a build
def test_a_sportsbook_price_does_not_start_a_board_build_again(clock, tmp_path, monkeypatch):  # noqa: F811
    from sports.tests.test_board_keep_1223 import KAT, _offer
    con, now = clock
    real, calls = snapshots.forecast_detail.enrich, []

    def during(*a, **k):
        calls.append(1)
        now["at"] = "2026-10-23T21:31:00Z"
        with closing(store.connect()) as c:
            store.put_many(c, [_offer("fanduel", KAT, 24.5 + len(calls), now["at"], variant="main")])
        return real(*a, **k)
    monkeypatch.setattr(snapshots.forecast_detail, "enrich", during)
    snapshots.build(con, "nba", base=tmp_path / "b")
    assert len(calls) == 1


@pytest.mark.parametrize("on", ["1", "0"])
def test_a_read_that_ends_during_a_build_brings_the_next_build_at_once(mini, on):  # noqa: F811
    m = mini(scheduler, {"ui-snapshots-nba", "ingest-nba"}, {"ui-snapshots-nba": 20, "ingest-nba": 5000},
             flags={"SPORTS_SCHED_BOARD_TURN": on})
    t = m.clock[0]
    scheduler.JOBS["ingest-nba"]["next_start"] = t + 1e6
    scheduler.JOBS["ui-snapshots-nba"]["next_start"] = t
    m.run_until(2)
    began = scheduler.JOBS["ui-snapshots-nba"]["last_start"]
    assert "ui-snapshots-nba" in m.sch.running
    m.sch.running["ingest-nba"] = (sim.FakeChild(m.clock, 5), m.clock[0])
    m.run_until(50)
    again = scheduler.JOBS["ui-snapshots-nba"]["last_start"]
    if on == "0":
        assert again == began                            # its own minute
        return
    assert 20 <= again - began <= 23
    m.run_until(75)                                      # nothing was read during the second one: the ordinary minute
    assert scheduler.JOBS["ui-snapshots-nba"]["last_start"] == again


# ------------------------------------------------------------------------------------------------------- the night again
def test_the_night_with_all_parts_brings_fresher_boards_and_leaves_nobody_out(tmp_path):
    """sched_sim.night: 6 h of 2026-12-23 with its ten restarts, before (that night's run times, switches off) and with the
    parts together (the cautious projection, the runs that use nothing kept, builds that start again)."""
    alone = json.loads((Path(__file__).parent / "fixtures" / "night_1223_alone_s.json").read_text(encoding="utf-8"))
    scaled = lambda n, v: alone[n] * v / sim.NIGHT_1223_RUN_S[n]                                             # noqa: E731
    work = {n: scaled(n, v) for n, v in sim.NIGHT_1223_CAUTIOUS.items()}
    full = {n: (scaled(n, v), every) for n, (v, every) in sim.NIGHT_1223_FULL.items()}
    off = {"SPORTS_SCHED_TABLE": "0", "SPORTS_SCHED_BOARD_TURN": "0"}
    kw = dict(hours=22000 / 3600, restarts=sim.NIGHT_1223_RESTARTS)
    old = [sim.night(scheduler, tmp_path / "o", seed=s, work=alone, env=off, **kw) for s in (1118, 2)]
    new = [sim.night(scheduler, tmp_path / "n", seed=s, work=work, full=full, again=True, **kw) for s in (1118, 2)]
    for lg in ("nba", "nfl"):
        for key in ("board", "age"):
            a, b = (sum(r[key][lg][0] for r in rs) / 2 for rs in (old, new))
            print(lg, key, round(a, 1), "->", round(b, 1))
            assert b < .9 * a
    for r in new:
        assert r["reserved_ok"] and r["heavy_ok"] and r["locks_ok"] and r["kills"] == 0 and r["peak_mb"] <= 1000
        assert set(r["starts"]) >= set(old[0]["starts"])
