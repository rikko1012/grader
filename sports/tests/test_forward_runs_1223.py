"""sports-fast-1223: a day of forecast runs that skip repeated work leaves EXACTLY what runs without the skips leave.

Two stores live the same day: a line and a price move, a player is out, a game is added, the history gets a game, the
artifact changes, an offer goes, a start passes. After every run every stored row, input key, saved input and published
file is compared. No network; test fixtures only."""
import json
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from sports import config, store
from sports.contracts import ContextSnapshot, SideQuote
from sports.model import featurize, forward, forward_frames, forward_known, forward_slate, pipeline
from sports.tests import helpers as h
from sports.tests.test_model import _hist, _store_world

SWITCHES = ("SPORTS_FORWARD_SLATE_KEEP", "SPORTS_FORWARD_KNOWN", "SPORTS_FORWARD_FRAMES_ONCE", "SPORTS_SNAPSHOT_SHOWN")
START, START2 = "2026-02-01T00:00:00Z", "2026-02-02T00:00:00Z"
FILES = ("forecasts_nba.json", "pmf_nba.json", "forecasts_nfl.json", "pmf_nfl.json")


def target(j, line, at, plat="prizepicks", stat="points", eid="nba:espn:1", start=START, **kw):
    return h.offer(platform=plat, oid=f"{plat}:{eid}:{stat}:{j}", line=line, stat=stat, event_id=eid, observed_at=at,
                   player_id=f"nba:player:espn:{j}", listed_start_utc=start, **kw)


def poly(j, line, at, bid, ask, eid="nba:espn:1", start=START):
    return target(j, line, at, "polymarket", eid=eid, start=start, liquidity=(("liquidity", 500.0),), sides=(
        SideQuote("over", True, "exchange_yes_no", bid=bid, ask=ask),
        SideQuote("under", True, "exchange_yes_no", bid=round(1 - ask, 4), ask=round(1 - bid, 4))))


def injury(j, status, at):
    return ContextSnapshot(league="nba", kind="injury", subject_id=f"nba:player:espn:{j}", event_id=None, status=status,
                           present="yes", observed_at=at, known_at=at)


class Side:
    def __init__(self, root, mp, on):
        self.root, self.mp, self.on = root, mp, on
        root.mkdir()
        with self.here(START):
            with closing(store.connect()) as con:
                _store_world(con)

    def here(self, now):
        mp = self.mp.context()
        m = mp.__enter__()
        m.setattr(config, "DATA_DIR", self.root)
        for k in SWITCHES:
            m.setenv(k, "1" if self.on else "0")
        for mod in (store, forward, pipeline):
            m.setattr(mod, "now_utc", lambda: now)

        class Ctx:
            def __enter__(s):
                return m

            def __exit__(s, *exc):
                return mp.__exit__(*exc)
        return Ctx()

    def run(self, hcon, now, recs):
        with self.here(now):
            with closing(store.connect()) as con:
                for r in recs:
                    store.put(con, r)
                res = forward.forecast_league(con, hcon, "nba", now, log=lambda *x: None)
            pipeline.write_snapshot(now=now, include_reports=False)
            files = {f: json.loads((pipeline.api_dir() / f).read_text(encoding="utf-8")) for f in FILES}
            raw = {f: (pipeline.api_dir() / f).read_bytes() for f in FILES}
            with closing(sqlite3.connect(self.root / "canonical.db")) as con:
                rows = con.execute("SELECT * FROM records ORDER BY rid").fetchall()
                keys = con.execute("SELECT rowid, * FROM forecast_keys ORDER BY rowid").fetchall()
            with closing(sqlite3.connect(self.root / "model" / "forecasts.db")) as con:
                inputs = con.execute("SELECT * FROM inputs ORDER BY rowid").fetchall()
        keep = {k: res.get(k) for k in ("written", "unchanged", "no_forecast", "why_none", "skipped", "upcoming_rows",
                                        "injury_report", "graded_or_staked", "put_commits")}
        return dict(rows=rows, keys=keys, inputs=inputs, raw=raw, out=keep), res, files


@pytest.fixture
def day(tmp_path, monkeypatch):
    hcon = _hist(tmp_path)
    art = tmp_path / "artifacts"
    art.mkdir()
    monkeypatch.setattr(forward, "ART_DIR", art)
    for k in ("SPORTS_FIX_PRIOR_GAMES", "SPORTS_FIX_PROJ_MEAN", "SPORTS_FIX_POS_ORDER", "SPORTS_AUDIT1215_INPUTS_HEAL"):
        monkeypatch.setenv(k, "1")                                       # as live

    def fit(cal):
        cfg = {"markets": {mk: {"market": mk, "half_lives": hl, "features": ["nba.home"], "family": fam, "cal": [1.0, cal]}
                           for mk, fam, hl in (("points", "negbin", [3, 10]), ("rebounds", "mixture", [3, 20]),
                                               ("assists", "poisson", [3, 10]), ("threes", "ratio", [5, 20]))}}
        (art / "model_config_nba.json").write_text(json.dumps(cfg))
        forward.fit("nba", hcon, as_of="2026-01-31T06:00:00Z")
    fit(1.05)
    return hcon, fit, Side(tmp_path / "fast", monkeypatch, True), Side(tmp_path / "full", monkeypatch, False)


def test_every_row_and_file_of_a_day_is_the_same(day, monkeypatch):
    hcon, fit, fast, slow = day
    t = lambda hhmm, d="2026-01-31": f"{d}T{hhmm}:00Z"                   # noqa: E731

    def both(now, recs=()):
        a, res, files = fast.run(hcon, now, recs)
        b, _, _ = slow.run(hcon, now, recs)
        for k in a:
            assert a[k] == b[k], (now, k)
        return res, files

    at = t("12:00")
    players = (0, 1, 2, 100, 101)
    first = [target(j, 15.5, at, p) for j in players for p in ("prizepicks", "underdog")]
    first += [target(j, 5.5, at, stat=s) for j in players for s in ("rebounds", "assists", "threes")]
    first += [poly(j, 15.5, at, .47, .51) for j in players]
    res, files = both(t("12:05"), first)
    n = sum(res["written"].values())
    assert n > 40 and res["slate_read"]["full"] == 1 and res["known_forecasts"] == 0 and files["pmf_nba.json"]["pmf"]

    again = [replace(o, observed_at=t("12:30"), known_at=t("12:30")) for o in first]    # listed again, nothing changed
    res, _ = both(t("12:35"), again)
    assert not sum(res["written"].values()) and res["slate_read"] == {"kept": 1, "full": 0, "checked": 0, "mismatch": 0}
    assert res["known_forecasts"] == sum(res["unchanged"].values()) == n        # not one lookup by hash

    res, _ = both(t("13:05"), [target(0, 16.5, t("13:00"))] + again[1:])               # a line moved
    assert res["written"]["sm-1"] == 1 and res["known_forecasts"] == sum(res["unchanged"].values()) > 20
    res, _ = both(t("13:35"), [poly(1, 15.5, t("13:30"), .40, .44)])                   # a price moved
    assert res["written"]["mc-1"] and not res["written"]["sm-1"]
    res, _ = both(t("14:05"), [injury(2, "out", t("14:00")), injury(5, "questionable", t("14:00"))])   # a player is out
    assert res["injury_report"] == "fresh ESPN report" and res["written"]["sm-1"]
    second = [target(j, 14.5, t("14:30"), eid="nba:espn:2", start=START2) for j in players]
    res, _ = both(t("14:35"), [h.event("nba:espn:2", start=START2, observed_at=t("14:20"), known_at=t("14:20"))] + second)
    assert res["upcoming_rows"] == 10 and res["slate_read_why"] == "wider slate"        # a game was added
    both(t("15:05"), [replace(target(1, 15.5, t("15:00")), availability="removed")])   # an offer went
    both(t("15:35"), [target(1, 15.5, t("15:30"))])                                    # ... and came back
    hcon.execute("INSERT INTO games (league, game_id, season, season_type, start_utc, home, away, status, source, observed_at, "
                 "known_at) SELECT league, 'nba:espn:9900', season, season_type, '2026-01-30T00:00:00Z', home, away, status, "
                 "source, '2026-01-30T00:00:00Z', '2026-01-30T00:00:00Z' FROM games WHERE game_id = 'nba:espn:9038'")
    for tbl in ("nba_pg", "nba_tg"):
        cols = [r[1] for r in hcon.execute(f"PRAGMA table_info({tbl})") if r[1] != "game_id"]
        hcon.execute(f"INSERT INTO {tbl} (game_id, {','.join(cols)}) SELECT 'nba:espn:9900', {','.join(cols)} FROM {tbl} "
                     "WHERE game_id = 'nba:espn:9038'")
    hcon.commit()
    res, _ = both(t("16:05"))                                                          # the history was refreshed
    assert res["written"]["sm-1"] > 20 and res["known_forecasts"] < 40
    fit(1.10)
    res, _ = both(t("16:35"))                                                          # another artifact
    assert res["written"]["sm-1"] > 20
    both(t("16:35"))                                                                   # the same clock again
    late = "2026-02-01"
    res, files = both(t("00:05", late), [replace(o, observed_at=t("00:01", late), known_at=t("00:01", late)) for o in second])
    assert res["upcoming_rows"] == 5 and {f["event_id"] for f in files["forecasts_nba.json"]["forecasts"]} == {"nba:espn:2"}
    clock = forward_slate.time.time()                                                  # the safety net: everything again
    monkeypatch.setattr(forward_slate.time, "time", lambda: clock + 5 * 3600)
    res, _ = both(t("05:05", late))
    assert res["slate_read"] == {"kept": 0, "full": 1, "checked": 1, "mismatch": 0} and res["known_forecasts"] == 0


def test_a_snapshot_reads_no_payload_or_saved_input_of_a_forecast_it_showed(day, monkeypatch):
    hcon, _, fast, _ = day
    now, at = "2026-01-31T12:05:00Z", "2026-01-31T12:00:00Z"
    _, res, _ = fast.run(hcon, now, [target(j, 15.5, at) for j in (0, 1, 2)])
    n = sum(res["written"].values())
    assert n
    with fast.here(now):
        read, real = [], pipeline._payload_forecasts
        monkeypatch.setattr(pipeline, "_payload_forecasts", lambda con, rids: read.append(len(rids)) or real(con, rids))
        want = {f: (pipeline.api_dir() / f).read_bytes() for f in FILES}
        pipeline.write_snapshot(now=now, include_reports=False)
        assert read == [0, 0] and want == {f: (pipeline.api_dir() / f).read_bytes() for f in FILES}
        (pipeline.api_dir() / "pmf_nba.json").write_text("{}", encoding="utf-8")        # not the file it wrote: read again
        read.clear()
        pipeline.write_snapshot(now=now, include_reports=False)
        assert read == [n, 0] and want == {f: (pipeline.api_dir() / f).read_bytes() for f in FILES}


def test_a_remembered_row_is_checked_where_it_stands(day):
    hcon, _, fast, _ = day
    at = "2026-01-31T12:00:00Z"
    first, _, _ = fast.run(hcon, "2026-01-31T12:05:00Z", [target(j, 15.5, at) for j in (0, 1, 2)])
    with fast.here(at):
        p = forward_known.path("nba")
        d = json.loads(p.read_text(encoding="utf-8"))
        rows = [e[0] for e in d["keys"].values()]
        for e, r in zip(d["keys"].values(), rows[1:] + rows[:1]):       # a rebuilt table: every row number is another's
            e[0] = r
        p.write_text(json.dumps(d), encoding="utf-8")
    got, res, _ = fast.run(hcon, "2026-01-31T12:35:00Z", [])
    assert res["known_forecasts"] == 0 and got["rows"] == first["rows"]
    assert {k[-1] for k in got["keys"]} == {"2026-01-31T12:35:00Z"}      # each confirmed on its own row


def test_two_half_lives_and_layers_are_one_build(day, monkeypatch):
    hcon = day[0]
    up = [dict(game_id=f"nba:espn:{g}", player_id=f"nba:player:espn:{s * 100 + j}", team=("NY", "BOS")[s], opp=("BOS", "NY")[s],
               home=s, start_utc=start, position="G", season=2026, season_type="regular", prev_started_utc=None,
               opp_prev_started_utc=None) for g, start in ((1, START), (2, START2)) for s in (0, 1) for j in range(4)]
    reads, real = [], featurize.Frame.from_sql.__func__
    monkeypatch.setattr(featurize.Frame, "from_sql", classmethod(lambda c, con, sql, *a, **k: reads.append(sql) or real(c, con, sql, *a, **k)))
    pairs = [(3, 10), (3, 20), (5, 20)]

    def frames():
        reads.clear()
        fr = forward_frames.Frames("nba", hcon, "2026-01-31T12:00:00Z", up, {}, pairs)
        return [fr.get(hl) for hl in pairs], len(reads)
    fast, n = frames()
    monkeypatch.setenv("SPORTS_FORWARD_FRAMES_ONCE", "0")
    full, m = frames()
    assert (n, m) == (4, 12)                                            # 2 tables x 2 minutes half-lives; was x 3 pairs x 2 layers
    for a, b in zip(fast, full):
        assert list(a.cols) == list(b.cols) and a.attrs.keys() == b.attrs.keys()
        for c in a.cols:
            assert a.cols[c].dtype == b.cols[c].dtype and a.cols[c].tolist() == b.cols[c].tolist() or \
                all(x == y or (x != x and y != y) for x, y in zip(a.cols[c].tolist(), b.cols[c].tolist())), c
