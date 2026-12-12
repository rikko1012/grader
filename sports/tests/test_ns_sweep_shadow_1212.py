"""ns-sweep-1212: the shadow run no longer spends its budget warming (shadow_population.RunPopulations).

Live 2026-12-12 (f08a9ae3): warming took 81.6 s of an 88.8 s capture, 77 forecasts, 1,923 offers not_attempted_budget. Each run
paid the full as-of population load and every prior again (and reloaded the population whenever history.db's mtime moved during
the run). Now one population per sport per run is pinned, and priors are reused across runs under an EXACT key (the as-of
population's ordered revisions after forecast()'s own as-of filter). These tests prove (1) every forecast output is identical to
forecast_from_history's over the same store and time - cold, warm, and after each kind of history change - and (2) a warm run
does no population load, a history write mid-run never reloads it."""
import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from sports.new_sports import forecast as fc, shadow, shadow_population as sp, source_archive as sa
from sports.tests import source_archive_fixtures as fx
from sports.tests.test_new_sports_forecast_ns3_1211 import PLAYERS, STATS, ident, offer
from sports.tests.test_new_sports_shadow_1211 import NOW as S_NOW, ON, build, iso, offer as s_offer, receipts


def outputs(root, at, pops=None):
    """Observed-mode forecasts of the ns-base-3 golden cases at `at`: through a RunPopulations (pops) as the shadow runs them,
    or plain forecast_from_history (pops=None, the reference)."""
    start = fx.iso(at + timedelta(days=1))
    at = fx.iso(at)
    out = {}
    fc._POP_CACHE.clear()
    for pid in PLAYERS:
        for stat in STATS:
            if pops is not None:
                pops.warm(fx.SPORT)
            r = fc.forecast_from_history(root, offer(stat, 14.5 if stat != "threes" else 1.5, at, start), ident(pid, at, start),
                                         forecast_at=at)
            out[f"{pid}|{stat}"] = json.dumps(r, sort_keys=True, separators=(",", ":"))
    if pops is not None:
        pops.close()
    fc._POP_CACHE.clear()
    return out


def cached(root, at):
    pops = sp.RunPopulations(root, fx.iso(at))
    got = outputs(root, at, pops)
    return got, pops.stats[fx.SPORT]


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    fx.build_history(r / fx.SPORT / "history.db")
    return r


def append(root, rows):
    from contextlib import closing
    from sports.new_sports import store
    with closing(store.open_store(root / fx.SPORT / "history.db")) as con, con:
        con.executemany("INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?)", rows)


def test_warm_run_is_identical_and_loads_nothing(root):
    at1, at2 = fx.NOW - timedelta(hours=2), fx.NOW - timedelta(hours=1)
    got, st = cached(root, at1)
    assert got == outputs(root, at1) and st["loads"] == 1 and st["priors_computed"] > 0, st
    assert any(json.loads(v)["status"] == "ok" for v in got.values())
    got, st = cached(root, at2)                                         # a later run, store unchanged: every prior reused
    assert got == outputs(root, at2), "warm run differs from forecast_from_history"
    assert st["cache"] == "hit" and st["loads"] == 0 and st["priors_computed"] == 0 and st["priors_seeded"] > 0, st


@pytest.mark.parametrize("change", ["new_game", "correction", "past_the_400_day_bound", "archive_rotation", "import_stamped"])
def test_every_history_change_between_runs_stays_exact(root, change):
    at1 = fx.NOW - timedelta(hours=2)
    at2 = fx.NOW - timedelta(hours=1)
    cached(root, at1)
    if change == "new_game":                                            # a new completed game of a population player
        append(root, [fx.obs("q3", "fresh1", "full_game", at1 - timedelta(hours=30), at1 + timedelta(minutes=10), 21)])
    elif change == "correction":                                        # a corrected revision of an existing game
        with sa.view(root / fx.SPORT / "history.db", "history", "player=?", ("wnba:espn:q7",)) as con:
            ev, st = con.execute("SELECT event, start FROM observations WHERE player=? ORDER BY start DESC LIMIT 1",
                                 ("wnba:espn:q7",)).fetchone()
        append(root, [fx.obs("q7", ev.split(":")[-1], "full_game", datetime.fromisoformat(st), at1 + timedelta(minutes=5), 2)])
    elif change == "past_the_400_day_bound":                            # the window moves: its oldest rows leave
        at2 = fx.NOW + timedelta(days=40)
    elif change == "archive_rotation":                                  # rows move into sealed segments, same population
        d = root / fx.SPORT
        n = 0
        while sa.rotate(d, "history", now=fx.NOW, max_rows=700, archive_imported=True)["status"] == "archived":
            n += 1
        assert n >= 1 and sa.verify(d) == []
    elif change == "import_stamped":                                    # an imported row becomes available between runs
        at1b = fx.NOW - timedelta(days=500)
        cached(root, at1b)
        at2 = at1b + timedelta(days=3)
    got, st = cached(root, at2)
    assert got == outputs(root, at2), (change, st)
    if change == "archive_rotation":
        assert st["cache"] == "hit" and st["loads"] == 0, st                # the same revisions: still reused


def test_unknown_or_broken_cache_is_a_miss_never_a_failure(root):
    at = fx.NOW - timedelta(hours=1)
    cached(root, at)
    (root / sp.CACHE_DB).write_bytes(b"not a database at all" * 50)
    got, st = cached(root, at)
    assert got == outputs(root, at) and st["loads"] == 1 and "cache_error" in st, st


def test_a_history_write_during_the_run_never_reloads_the_population(tmp_path, monkeypatch):
    """f08a9ae3: warm() keyed the population on history.db's mtime, so every write by the history worker during a run made
    the next forecast reload the whole population (live: warming 81.6 of 88.8 s)."""
    build(tmp_path, [s_offer(f"o{i}", 10.5 + i) for i in range(12)])
    path = tmp_path / "wnba" / "history.db"
    loads = []
    real_stream, real_pop, real_fh = sp.stream_rows, fc.population_rows, fc.forecast_from_history

    def stream(*a, **k):
        loads.append("stream")
        return real_stream(*a, **k)

    def pop(*a, **k):
        loads.append("population_rows")
        return real_pop(*a, **k)

    def touched(*a, **k):
        out = real_fh(*a, **k)
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))   # the history worker wrote (checkpoint)
        return out
    monkeypatch.setattr(sp, "stream_rows", stream)
    monkeypatch.setattr(fc, "population_rows", pop)
    monkeypatch.setattr(fc, "forecast_from_history", touched)
    out = shadow.run(tmp_path, env=ON, now=iso(S_NOW), rss=lambda: 50.0)
    assert out["forecasts_attempted"] == 12 and out["capture"] == {"inserted:ok": 12}, out["capture"]
    assert len(loads) == 1, loads


def test_shadow_receipts_with_a_warm_cache_are_byte_identical(tmp_path):
    """Two roots with the same store and offers: one runs cold, the other after an earlier run filled the cache. Same time,
    same receipts (payload bytes), and the warm one loaded no population."""
    a, b = tmp_path / "a", tmp_path / "b"
    offers = [s_offer(f"o{i}", 10.5 + i) for i in range(6)] + [s_offer(f"r{i}", 8.5 + i, stat="rebounds") for i in range(3)]
    build(a, offers)
    shutil.copytree(a, b)
    earlier = shadow.run(b, env=ON, now=iso(S_NOW), rss=lambda: 50.0)
    assert earlier["population"]["wnba"]["loads"] == 1
    for p in list(b.glob("forecast-receipts.db*")) + list(b.glob(shadow.LEDGER + "*")):
        p.unlink()
    later = iso(S_NOW + timedelta(minutes=5))
    cold = shadow.run(a, env=ON, now=later, rss=lambda: 50.0)
    warm = shadow.run(b, env=ON, now=later, rss=lambda: 50.0)
    assert cold["capture"] == warm["capture"] == {"inserted:ok": 9}, (cold["capture"], warm["capture"])
    assert warm["population"]["wnba"]["loads"] == 0 and warm["population"]["wnba"]["cache"] == "hit", warm["population"]
    key = lambda r: (r["offer_id"], r["line"])                           # noqa: E731
    ra = sorted(receipts(a), key=key)
    rb = sorted(receipts(b), key=key)
    assert [json.dumps(x, sort_keys=True) for x in ra] == [json.dumps(x, sort_keys=True) for x in rb]
    assert Path(b / sp.CACHE_DB).exists() and warm["prior_cache_mb"] < 5
