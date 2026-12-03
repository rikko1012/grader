"""fa-1 (Codex decision E, 2026-12-03): confirmed_at advances ONLY when a model-forward run successfully re-evaluated the
SAME forecast identity (same input key) against fresh upstream sources. Required cases: unchanged inputs + fresh sources
-> advances; a stale source -> does not; a failed run -> does not; restart / new connection / migration of an older store
-> no loss and no false advance. Plus: records / hashes / forecast_keys / replay untouched, the snapshot carries
confirmed_at only when later, and the member surfaces read it (board cap, card 'Projected', ctx-rec-1).
Every name and number here is a TEST FIXTURE."""
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from sports import config, snapshots, store
from sports.contracts import ContextSnapshot
from sports.model import confirm, datasets, forward, fwd, pipeline
from sports.tests import helpers as h
from sports.tests.test_fwd import AT, fworld  # noqa: F401 (fixture)
from sports.tests.test_integration_books_e2e import START
from sports.tests.test_line_correctness_model import world  # noqa: F401 (fixture)

WEB = Path(__file__).resolve().parents[2] / "web" / "sports"
LOG = dict(log=lambda *x: None)


def _inj(at):
    """One ESPN injury entry (Questionable: no teammate Out, so the feature rows stay the same) read at `at`."""
    return ContextSnapshot(league="nba", kind="injury", subject_id="nba:player:espn:105", event_id=None,
                           status="questionable", present="yes", detail="Ankle", as_of=None, observed_at=at,
                           known_at=at, source_updated_at=None, source_time_unknown=True)


def _event(at):
    return h.event(start=START, observed_at=at, known_at=at)


def _read(scon, inj_at=None, ev_at=None):
    """An ingest cycle re-reading the sources (same content: duplicates, only last_seen_at moves)."""
    if inj_at:
        assert store.put(scon, _inj(inj_at))["status"] in ("inserted", "duplicate")
    if ev_at:
        assert store.put(scon, _event(ev_at))["status"] == "duplicate"


def _sm1(scon):
    (f,) = [f for _, f in store.forecasts(scon, model_version="sm-1")]
    return f


def _frozen(scon):
    """Everything fa-1 must never touch: every stored record row (payload bytes + hash) and the forecast_keys index."""
    recs = scon.execute("SELECT record_id, content_hash, payload, known_at, revision FROM records ORDER BY rid").fetchall()
    keys = scon.execute("SELECT input_key, forecast_id, league, known_at FROM forecast_keys ORDER BY input_key").fetchall()
    return [tuple(r) for r in recs], [tuple(r) for r in keys]


@pytest.fixture
def fa(fworld):                                         # noqa: F811
    scon, hcon, art, rid1 = fworld
    _read(scon, inj_at="2026-01-31T20:50:00Z", ev_at="2026-01-31T20:55:00Z")
    out = fwd.run(["nba"], forecast_at=AT, **LOG)       # 21:00: the forecast is made (inserted)
    assert out["leagues"]["nba"]["written"]["sm-1"] == 1
    c = out["leagues"]["nba"]["confirmed"]
    assert c["state"] == "applied" and c["re_evaluated"] == 0 and c["confirmed"] == 0
    return scon, _sm1(scon)


# ------------------------------------------------------------------------------------- 1. unchanged + fresh -> advances
def test_unchanged_inputs_and_fresh_sources_advance_confirmed_at_and_touch_nothing_else(fa):
    scon, fc = fa
    assert store.confirmations(scon, [fc.forecast_id]) == {}            # a new forecast: its forecast_at is its check
    before = _frozen(scon)
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    out = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    lg = out["leagues"]["nba"]
    assert out["forecasts_added"] == 0 and lg["unchanged"]["sm-1"] == 1
    c = lg["confirmed"]
    assert c["rule"] == "fa-1" and c["state"] == "applied" and c["confirmed_at"] == "2026-01-31T21:30:00Z"
    assert c["re_evaluated"] == 1 and c["confirmed"] == 1 and c["written"] == 1 and c["not_confirmed"] == {}
    assert c["sources"]["injury_report"]["ok"] and c["sources"]["injury_report"]["as_of"] == "2026-01-31T21:25:00Z"
    assert c["sources"]["history"]["ok"] and c["sources"]["history"]["refresh"] == "ok"
    assert c["schedule"] == {"events": 1, "fresh": 1, "max_h": confirm.SCHEDULE_MAX_H,
                             "oldest_as_of": "2026-01-31T21:26:00Z"}
    got = store.confirmations(scon, [fc.forecast_id])[fc.forecast_id]
    assert got["confirmed_at"] == "2026-01-31T21:30:00Z" and got["rule"] == "fa-1"
    assert got["sources"] == {"history": c["sources"]["history"]["through"], "injury_report": "2026-01-31T21:25:00Z",
                              "schedule": "2026-01-31T21:26:00Z"}
    # the four times stay distinct: forecast_at (creation) unchanged, quote time untouched, source as-ofs separate
    again = _sm1(scon)
    assert again.forecast_at == AT == fc.forecast_at and again.content_hash() == fc.content_hash()
    assert _frozen(scon) == before                                      # records, hashes, forecast_keys untouched
    orig, rep = forward.replay(fc.forecast_id, scon)
    assert rep == orig                                                  # replay unchanged
    # the admin run record (GET /api/sports/admin/model/learning -> forecast_run) carries the same block
    assert fwd.last_run()["leagues"]["nba"]["confirmed"]["confirmed"] == 1
    # a later run with fresh sources moves it again; the record still never changes
    _read(scon, inj_at="2026-01-31T22:00:00Z", ev_at="2026-01-31T22:01:00Z")
    fwd.run(["nba"], forecast_at="2026-01-31T22:05:00Z", **LOG)
    assert store.confirmations(scon, [fc.forecast_id])[fc.forecast_id]["confirmed_at"] == "2026-01-31T22:05:00Z"
    assert _frozen(scon) == before


def test_confirmed_at_never_moves_backward(fa):
    scon, fc = fa
    row = lambda t: (fc.forecast_id, "nba", t, "fa-1", "{}", None)  # noqa: E731
    assert store.confirm_forecasts(scon, [row("2026-01-31T22:00:00Z")]) == 1
    assert store.confirm_forecasts(scon, [row("2026-01-31T21:30:00Z")]) == 0
    assert store.confirm_forecasts(scon, [row("2026-01-31T22:00:00Z")]) == 0
    assert store.confirmations(scon, [fc.forecast_id])[fc.forecast_id]["confirmed_at"] == "2026-01-31T22:00:00Z"


# -------------------------------------------------------------------------------------- 2. a stale source -> no advance
@pytest.mark.parametrize("stale", ["injury_report", "schedule", "history"])
def test_a_successful_no_op_run_with_a_stale_source_does_not_advance(fa, stale, monkeypatch):
    scon, fc = fa
    # 23:30 run: every source re-read at 23:25 except the stale one
    _read(scon, inj_at=None if stale == "injury_report" else "2026-01-31T23:25:00Z",
          ev_at=None if stale == "schedule" else "2026-01-31T23:25:00Z")
    down, real_crawl = {"on": stale == "history"}, datasets.nba_crawl

    def crawl(*a, **k):                                 # this run's history refresh could not read its source
        if down["on"]:
            raise ConnectionError("espn down")
        return real_crawl(*a, **k)
    monkeypatch.setattr(datasets, "nba_crawl", crawl)
    out = fwd.run(["nba"], forecast_at="2026-01-31T23:30:00Z", **LOG)
    lg = out["leagues"]["nba"]
    assert lg["unchanged"]["sm-1"] == 1 and out["forecasts_added"] == 0          # the run itself succeeded (no-op)
    c = lg["confirmed"]
    assert c["state"] == "applied" and c["re_evaluated"] == 1 and c["confirmed"] == 0
    assert c["not_confirmed"] == {stale: 1}
    if stale == "injury_report":                        # read 20:50, 2.67 h + 0.5 h cache > 2.5 h
        assert c["sources"]["injury_report"]["ok"] is False and c["sources"]["injury_report"]["age_h"] > 2.5
    if stale == "history":
        assert c["sources"]["history"]["refresh"] == "failed"
    assert store.confirmations(scon, [fc.forecast_id]) == {}
    # the same no-op run once that source is read again: it advances (only the source held it)
    down["on"] = False
    _read(scon, inj_at="2026-01-31T23:31:00Z", ev_at="2026-01-31T23:31:00Z")
    out = fwd.run(["nba"], forecast_at="2026-01-31T23:35:00Z", **LOG)
    assert out["leagues"]["nba"]["confirmed"]["confirmed"] == 1
    assert store.confirmations(scon, [fc.forecast_id])[fc.forecast_id]["confirmed_at"] == "2026-01-31T23:35:00Z"


def test_judge_fails_closed_on_missing_future_or_unparseable_times():
    base = confirm.start("nba", "2026-01-31T21:00:00Z")
    base.update(history_through="2026-01-30T00:00:00Z", ids=[("f1", "e1", "model"), ("f2", "e1", "market"),
                                                               ("f3", "e1", "other")])
    ok = {"state": "ok"}
    for inj in (None, "garbage", "2026-01-31T21:00:01Z"):               # missing / unparseable / later than the run
        rows, s = confirm.plan("nba", dict(base, injury_read_at=inj, events={"e1": "2026-01-31T20:59:00Z"}), ok)
        assert [r[0] for r in rows] == ["f2"] and s["not_confirmed"] == {"injury_report": 1, "unknown inputs": 1}
    for seen in (None, "2026-01-31T21:00:01Z", "2026-01-31T18:00:00Z"):
        rows, s = confirm.plan("nba", dict(base, injury_read_at="2026-01-31T20:59:00Z", events={"e1": seen}), ok)
        assert rows == [] and s["not_confirmed"] == {"schedule": 2, "unknown inputs": 1}
    for st in ({"state": "failed"}, {"state": "off"}, None, {"state": "partial"}, {"state": "ok", "failed": 1}):
        rows, s = confirm.plan("nba", dict(base, injury_read_at="2026-01-31T20:59:00Z",
                                           events={"e1": "2026-01-31T20:59:00Z"}), st)
        assert [r[0] for r in rows] == ["f2"] and s["not_confirmed"]["history"] == 1
    # NFL: no injury report consumed; "fresh" (a reload within 12 h) passes, "partial" (kept previous) does not
    nfl = dict(base, league="nfl", injury_read_at=None, events={"e1": "2026-01-31T20:59:00Z"})
    assert [r[0] for r in confirm.plan("nfl", nfl, {"state": "fresh"})[0]] == ["f1", "f2"]
    assert [r[0] for r in confirm.plan("nfl", nfl, {"state": "partial"})[0]] == ["f2"]
    # history gap: a final game 3 days back is missing from the history -> no advance
    gap = dict(base, injury_read_at="2026-01-31T20:59:00Z", events={"e1": "2026-01-31T20:59:00Z"},
               history_through="2026-01-25T00:00:00Z", history_expected="2026-01-28T00:00:00Z")
    assert [r[0] for r in confirm.plan("nba", gap, ok)[0]] == ["f2"]
    assert [r[0] for r in confirm.plan("nba", dict(gap, history_through="2026-01-27T20:00:00Z"), ok)[0]] == ["f1", "f2"]


def test_history_expected_is_the_newest_final_game_past_the_refresh_lag():
    E = lambda s, st: type("E", (), {"start_utc": s, "status": st})()  # noqa: E731
    evs = [E("2026-01-27T00:00:00Z", "final"), E("2026-01-29T00:00:00Z", "final"), E("2026-01-30T00:00:00Z", "final"),
           E("2026-01-28T12:00:00Z", "postponed"), E("2026-02-01T00:00:00Z", "scheduled")]
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE games (league TEXT, start_utc TEXT, status TEXT)")
    con.execute("INSERT INTO games VALUES ('nba', '2026-01-29T00:00:00Z', 'final')")
    thr, exp = confirm.history_state(con, "nba", evs, "2026-01-31T21:00:00Z")    # lag 56 h -> <= Jan 29 13:00
    assert thr == "2026-01-29T00:00:00Z" and exp == "2026-01-29T00:00:00Z"


# ------------------------------------------------------------------------------------------ 3. a failed run -> no advance
def test_an_exception_mid_pass_commits_nothing(fa, monkeypatch):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    real = confirm.note

    def note_then_die(fa1, s, res, f):
        real(fa1, s, res, f)
        if fa1 and fa1["ids"]:
            raise RuntimeError("killed mid-pass")
    monkeypatch.setattr(confirm, "note", note_then_die)
    with pytest.raises(RuntimeError):
        fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    assert store.confirmations(scon, [fc.forecast_id]) == {}


def test_a_job_failure_after_the_league_pass_commits_nothing(fa, monkeypatch):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    monkeypatch.setattr(pipeline, "write_snapshot", lambda **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    assert store.confirmations(scon, [fc.forecast_id]) == {}


def test_a_league_pass_that_returns_an_error_commits_nothing(fa):
    scon, fc = fa
    fa1 = dict(confirm.start("nba", "2026-01-31T21:30:00Z"), ids=[(fc.forecast_id, h.event().event_id, "model")])
    res = confirm.apply(scon, "nba", {"error": "no artifact"}, fa1, {"state": "ok"})
    assert res["state"] == "not run" and store.confirmations(scon, [fc.forecast_id]) == {}


def test_a_failed_commit_never_fails_the_job(fa, monkeypatch):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    monkeypatch.setattr(store, "confirm_forecasts", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
    out = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    c = out["leagues"]["nba"]["confirmed"]
    assert c["state"] == "failed" and "locked" in c["error"] and out["forecasts_added"] == 0


def test_a_store_that_cannot_open_for_the_commit_never_fails_the_job(fa, monkeypatch):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    real, calls = store.opened, []

    def opened(*a, **k):                                # the forecast pass opens fine; the fa-1 commit open fails
        calls.append(1)
        if len(calls) > 1:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    monkeypatch.setattr(store, "opened", opened)
    out = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    c = out["leagues"]["nba"]["confirmed"]
    assert c["state"] == "failed" and "locked" in c["error"]
    assert fwd.last_run()["leagues"]["nba"]["confirmed"]["state"] == "failed"      # the run record still written
    assert fwd.league_stamps()["_run"]["complete"] is True
    monkeypatch.setattr(store, "opened", real)
    assert store.confirmations(scon, [fc.forecast_id]) == {}


# ------------------------------------------------------------------------------- 4. restart: no loss, no false advance
def test_collected_but_uncommitted_confirmations_die_with_the_process(fa):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    hcon = fwd.open_history()
    try:                                                # a pass that ran but whose job never got to the commit
        r = forward.forecast_league(scon, hcon, "nba", "2026-01-31T21:30:00Z", **LOG)
    finally:
        hcon.close()
    assert [x[0] for x in r["fa1"]["ids"]] == [fc.forecast_id]
    with store.opened(store.db_path()) as c2:           # new connection (a restarted worker / the web reader)
        assert store.confirmations(c2, [fc.forecast_id]) == {}


def test_committed_confirmations_survive_a_new_connection(fa):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    p = Path(scon.execute("PRAGMA database_list").fetchall()[0][2])
    for ro in (False, True):
        c2 = store.connect(p, read_only=ro)
        try:
            assert store.confirmations(c2, [fc.forecast_id])[fc.forecast_id]["confirmed_at"] == "2026-01-31T21:30:00Z"
        finally:
            c2.close()


def test_migrating_an_older_store_adds_an_empty_table_and_changes_no_record(tmp_path, monkeypatch):
    p = tmp_path / "old.db"
    monkeypatch.setattr(store, "MIGRATIONS", store.MIGRATIONS[:-1])       # a level-8 store (before fa-1)
    con = store.connect(p)
    store.put(con, h.event())
    rid = store.put(con, h.offer())["record_id"]
    assert store._level(con) == 8
    assert con.execute("SELECT name FROM sqlite_master WHERE name='forecast_confirmations'").fetchone() is None
    rows = [tuple(r) for r in con.execute("SELECT * FROM records ORDER BY rid").fetchall()]
    con.close()
    monkeypatch.undo()
    ro = store.connect(p, read_only=True)               # the web reader on the unmigrated file: no table, no error
    assert store.confirmations(ro, ["anything", rid]) == {}
    ro.close()
    con = store.connect(p)                              # the worker restarts: additive migration to level 9
    assert store._level(con) == store.MIGRATIONS[-1][0] == 9
    assert con.execute("SELECT COUNT(*) FROM forecast_confirmations").fetchone()[0] == 0      # nothing invented
    assert [tuple(r) for r in con.execute("SELECT * FROM records ORDER BY rid").fetchall()] == rows
    assert store.confirmations(con, [rid]) == {}
    con.close()
    con = store.connect(p)                              # and again: idempotent
    assert store._level(con) == 9
    con.close()


def test_the_migration_is_additive_only():
    stmts = dict(store.MIGRATIONS)[9]
    for s in stmts:
        low = s.lower()
        assert low.lstrip().startswith("create ") and not any(w in low for w in store.FORBIDDEN_IN_MIGRATIONS), s


# ----------------------------------------------------------------------------------------- snapshot + member surfaces
def test_forecast_view_carries_confirmed_at_only_when_later(fa):
    scon, fc = fa
    base = snapshots.forecast_view(fc, "rid")
    assert "confirmed_at" not in base and "source_as_of" not in base
    assert snapshots.forecast_view(fc, "rid", None) == base
    same = {"confirmed_at": fc.forecast_at, "rule": "fa-1", "sources": {}}
    earlier = {"confirmed_at": "2026-01-31T20:00:00Z", "rule": "fa-1", "sources": {}}
    assert snapshots.forecast_view(fc, "rid", None, same) == base
    assert snapshots.forecast_view(fc, "rid", None, earlier) == base
    later = {"confirmed_at": "2026-01-31T21:30:00Z", "rule": "fa-1", "sources": {"schedule": "2026-01-31T21:26:00Z"}}
    v = snapshots.forecast_view(fc, "rid", None, later)
    assert v == {**base, "confirmed_at": "2026-01-31T21:30:00Z", "confirmed_rule": "fa-1",
                 "source_as_of": {"schedule": "2026-01-31T21:26:00Z"}}
    assert v["forecast_at"] == fc.forecast_at
    rows = [{"quotes": [{"forecast_id": fc.forecast_id}], "kalshi_near": []}]
    c0 = snapshots.compact_forecasts({fc.forecast_id: dict(base, detail={}, kind="scout")}, rows)[fc.forecast_id]
    c1 = snapshots.compact_forecasts({fc.forecast_id: dict(v, detail={}, kind="scout")}, rows)[fc.forecast_id]
    assert "cf" not in c0 and c1 == dict(c0, cf="2026-01-31T21:30:00Z") and c1["at"] == fc.forecast_at


def test_board_and_card_snapshots_carry_the_confirmed_time(fa, tmp_path, monkeypatch):
    scon, fc = fa
    now = "2026-01-31T21:35:00Z"

    def build(tag):
        snap = tmp_path / tag
        snapshots.build(scon, "nba", now=now, base=snap, history=False)
        b = json.loads((snap / "nba" / "board.json").read_text(encoding="utf-8"))
        m = json.loads((snap / "nba" / "board_more.json").read_text(encoding="utf-8"))
        card = json.loads((snap / "nba" / "players" / f"{snapshots.safe_name(fc.player_id)}.json").read_text(
            encoding="utf-8"))
        return {**b["fc"], **m["fc"]}, card
    fcs, card = build("before")
    assert fcs[fc.forecast_id]["at"] == AT and "cf" not in fcs[fc.forecast_id]
    assert "confirmed_at" not in card["forecasts"][fc.forecast_id]
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    fcs2, card2 = build("after")
    assert fcs2[fc.forecast_id] == dict(fcs[fc.forecast_id], cf="2026-01-31T21:30:00Z")   # one key added, nothing else
    v = card2["forecasts"][fc.forecast_id]
    assert v["confirmed_at"] == "2026-01-31T21:30:00Z" and v["forecast_at"] == AT and v["confirmed_rule"] == "fa-1"
    assert v["source_as_of"]["injury_report"] == "2026-01-31T21:25:00Z"
    # chances, grade, stake, letters: identical
    for k in ("p_over", "p_under", "p_push", "grade", "stake_units", "projection_mean", "reason_codes"):
        assert v[k] == card["forecasts"][fc.forecast_id][k], k
    assert [q for r in card2["markets"] for q in r["quotes"]] == [q for r in card["markets"] for q in r["quotes"]]


def test_ctx_rec_compares_from_the_confirmed_time(fa, tmp_path, monkeypatch):
    scon, fc = fa
    monkeypatch.setenv("SPORTS_CONTEXT_RECONCILE", "1")
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    snap = tmp_path / "ctx"
    snapshots.build(scon, "nba", now="2026-01-31T21:35:00Z", base=snap, history=False)
    card = json.loads((snap / "nba" / "players" / f"{snapshots.safe_name(fc.player_id)}.json").read_text(
        encoding="utf-8"))
    blk = card.get("context_check")
    assert blk and list(blk["by_forecast_at"]) == ["2026-01-31T21:30:00Z"]              # not the first-made 21:00


def test_card_text_uses_the_confirmed_time_and_keeps_the_first_made_time():
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert "'<div class=\"sw-small sw-muted\">Projected ' + esc(S.localTime(fc.confirmed_at || fc.forecast_at))" in app
    assert '(fc.confirmed_at ? "First made " + esc(S.localTime(fc.forecast_at))' in app
    assert '"made at (your time)": S.localTime(full ? f.forecast_at : f.at)' in app     # the record's own time
    for banned in ("stale", "unsure", "not confirmed", "outdated"):                     # owner rule: plain facts only
        i = app.index("First made")
        assert banned not in app[i - 300:i + 300].lower(), banned


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_board_cap_reads_cf_in_node():
    r = subprocess.run(["node", str(Path(__file__).resolve().parent / "ui_fa1_test.js"), str(WEB)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr


def test_sports_package_stays_isolated():
    src = (Path(__file__).resolve().parents[1] / "model" / "confirm.py").read_text(encoding="utf-8")
    assert "import gradecore" not in src and "from scout" not in src and "import app" not in src
    assert config.DATA_DIR is not None
