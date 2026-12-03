"""fa-1 (Codex decision E, 2026-12-03): confirmed_at advances ONLY when a model-forward run successfully re-evaluated the
SAME forecast identity (same input key) against fresh upstream sources. Required cases: unchanged inputs + fresh sources
-> advances; a stale source -> does not; a failed run -> does not; restart / new connection / migration of an older store
-> no loss and no false advance. Plus: records / hashes / forecast_keys / replay untouched, the snapshot carries
confirmed_at only when later, and the member surfaces read it (board cap, card 'Projected'). ctx-rec-1 ('Injury
report since this projection') stays keyed on forecast_at, as on main (main-session decision 2026-12-03).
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
    p = Path(scon.execute("PRAGMA database_list").fetchall()[0][2])
    for ro in (False, True):                            # a REAL new connection (store.opened is the shared test one)
        c2 = store.connect(p, read_only=ro)             # = a restarted worker / the web reader
        try:
            assert store.confirmations(c2, [fc.forecast_id]) == {}
        finally:
            c2.close()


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
    assert "cnf" not in c0 and c1 == dict(c0, cnf="2026-01-31T21:30:00Z") and c1["at"] == fc.forecast_at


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
    assert fcs[fc.forecast_id]["at"] == AT and "cnf" not in fcs[fc.forecast_id]
    assert "confirmed_at" not in card["forecasts"][fc.forecast_id]
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    fcs2, card2 = build("after")
    assert fcs2[fc.forecast_id] == dict(fcs[fc.forecast_id], cnf="2026-01-31T21:30:00Z")   # one key added, nothing else
    v = card2["forecasts"][fc.forecast_id]
    assert v["confirmed_at"] == "2026-01-31T21:30:00Z" and v["forecast_at"] == AT and v["confirmed_rule"] == "fa-1"
    assert v["source_as_of"]["injury_report"] == "2026-01-31T21:25:00Z"
    # chances, grade, stake, letters: identical
    for k in ("p_over", "p_under", "p_push", "grade", "stake_units", "projection_mean", "reason_codes"):
        assert v[k] == card["forecasts"][fc.forecast_id][k], k
    assert [q for r in card2["markets"] for q in r["quotes"]] == [q for r in card["markets"] for q in r["quotes"]]


def test_ctx_rec_stays_keyed_on_the_first_made_time(fa, tmp_path, monkeypatch):
    """Main-session decision 2026-12-03: 'Injury report since this projection' compares from forecast_at (when the
    forecast was first made), exactly as on main - never from confirmed_at, which is its own label on the card."""
    scon, fc = fa
    monkeypatch.setenv("SPORTS_CONTEXT_RECONCILE", "1")
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    assert fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)["leagues"]["nba"]["confirmed"]["confirmed"] == 1
    snap = tmp_path / "ctx"
    snapshots.build(scon, "nba", now="2026-01-31T21:35:00Z", base=snap, history=False)
    card = json.loads((snap / "nba" / "players" / f"{snapshots.safe_name(fc.player_id)}.json").read_text(
        encoding="utf-8"))
    assert card["forecasts"][fc.forecast_id]["confirmed_at"] == "2026-01-31T21:30:00Z"
    blk = card.get("context_check")
    assert blk and list(blk["by_forecast_at"]) == [AT]                                  # first made 21:00, not 21:30


def _status(scon, pid, status, at, present="yes"):
    """A changed ESPN injury entry for `pid` read at `at` (a new revision of that player's injury record)."""
    c = ContextSnapshot(league="nba", kind="injury", subject_id=pid, event_id=None, status=status, present=present,
                        detail="Ankle", as_of=None, observed_at=at, known_at=at, source_updated_at=None,
                        source_time_unknown=True)
    return store.put(scon, c)["status"]


def test_an_injury_change_between_first_made_and_confirmed_still_appears(fa, tmp_path, monkeypatch):
    """An injury change the model does not use (an opponent Questionable -> Doubtful, a teammate newly Questionable)
    re-derives the SAME forecast, so the next run confirms it. The change happened after the forecast was first made
    and before it was confirmed: it must still be listed under 'Injury report since this projection'."""
    scon, fc = fa
    monkeypatch.setenv("SPORTS_CONTEXT_RECONCILE", "1")
    opp, mate = "nba:player:espn:105", "nba:player:espn:3"         # fc is P00 (espn:0): 1xx = opponent, 3 = teammate
    assert fc.player_id == "nba:player:espn:0" and fc.forecast_at == AT
    assert _status(scon, opp, "doubtful", "2026-01-31T21:10:00Z") == "revision"          # Questionable since 20:50
    assert _status(scon, mate, "questionable", "2026-01-31T21:12:00Z") == "inserted"     # not listed at 21:00
    # 21:25: the injury report is read again (the new statuses, unchanged: duplicates) and the event re-read
    assert _status(scon, opp, "doubtful", "2026-01-31T21:25:00Z") == "duplicate"
    assert _status(scon, mate, "questionable", "2026-01-31T21:25:00Z") == "duplicate"
    _read(scon, ev_at="2026-01-31T21:26:00Z")
    out = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    lg = out["leagues"]["nba"]
    # precondition: neither change is a model input - the same forecast was re-derived and confirmed
    assert out["forecasts_added"] == 0 and lg["unchanged"]["sm-1"] == 1
    assert lg["confirmed"]["confirmed"] == 1 and lg["confirmed"]["not_confirmed"] == {}
    snap = tmp_path / "ctx2"
    snapshots.build(scon, "nba", now="2026-01-31T21:35:00Z", base=snap, history=False)
    card = json.loads((snap / "nba" / "players" / f"{snapshots.safe_name(fc.player_id)}.json").read_text(
        encoding="utf-8"))
    v = card["forecasts"][fc.forecast_id]
    assert v["forecast_at"] == AT and v["confirmed_at"] == "2026-01-31T21:30:00Z"   # both times, separately
    by = card["context_check"]["by_forecast_at"]
    assert AT in by and v["confirmed_at"] not in by
    x = by[AT]
    assert x["state"] == "changed"
    got = {c["player_id"]: (c["before"], c["after"], c["role"]) for c in x["changes"]}
    assert got[opp] == ("questionable", "doubtful", "opponent")
    assert got[mate] == (None, "questionable", "teammate")
    # the page looks the block up by the card's forecast_at (app.js), so the list is drawn
    app = (WEB / "app.js").read_text(encoding="utf-8")
    assert 'contextCheckHtml(P.context_check, fc && fc.forecast_at, "Injury report since this projection"' in app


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


# ------------------------------------------------------------------------------------- review fixes (2026-12-03 round 2)
def test_a_books_job_re_seeing_the_event_during_the_pass_still_confirms(fa, monkeypatch):
    """The light books job runs BESIDE model-forward and rebuilds the ESPN resolver: it re-puts the unchanged event,
    so the row's last_seen_at moves past this pass's forecast_at before note() reads it. That read is capped at
    forecast_at (as availability.seen_at caps the injury read): the row was known before forecast_at and re-seen
    unchanged after it."""
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    real, bumped = confirm.note, []

    def note_after_books(fa1, s, res, f):
        if not bumped:                                  # the books job's resolver build, mid-pass, after forecast_at
            _read(s, ev_at="2026-01-31T21:33:00Z")
            bumped.append(1)
        real(fa1, s, res, f)
    monkeypatch.setattr(confirm, "note", note_after_books)
    out = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    c = out["leagues"]["nba"]["confirmed"]
    assert bumped and c["confirmed"] == 1 and c["not_confirmed"] == {}
    assert c["schedule"]["fresh"] == c["schedule"]["events"] == 1
    got = store.confirmations(scon, [fc.forecast_id])[fc.forecast_id]
    assert got["confirmed_at"] == "2026-01-31T21:30:00Z"
    assert confirm._dt(got["sources"]["schedule"]) <= confirm._dt(got["confirmed_at"])   # never after the check


def test_event_seen_is_capped_at_forecast_at_and_an_old_read_stays_old(fa):
    scon, fc = fa
    eid = fc.event_id
    _read(scon, ev_at="2026-01-31T23:40:00Z")           # re-seen after the pass's forecast_at (+00:00 vs Z mixed)
    assert confirm._dt(confirm.event_seen(scon, eid, "2026-01-31T23:30:00+00:00")) == confirm._dt("2026-01-31T23:30:00Z")
    # a read hours before forecast_at, never re-seen since, keeps its own (old) time -> the bound holds it
    old = confirm.event_seen(scon, eid, "2026-02-01T06:00:00Z")
    assert confirm._dt(old) == confirm._dt("2026-01-31T23:40:00Z")
    fa1 = dict(confirm.start("nba", "2026-02-01T06:00:00Z"), ids=[(fc.forecast_id, eid, "market")], events={eid: old})
    assert confirm.plan("nba", fa1, {"state": "ok"})[1]["not_confirmed"] == {"schedule": 1}
    # an event first known AFTER forecast_at is still not a source of that pass
    assert confirm.event_seen(scon, eid, "2020-01-01T00:00:00Z") is None


def test_an_nba8_pass_that_raised_confirms_none_of_its_forecasts(fa, monkeypatch):
    """NBA_STATS8: nba8-1 'unchanged' notes collected before the nba8 pass raised are dropped (forward.py rollback);
    the sm-1 confirmation of the same league pass still commits."""
    from types import SimpleNamespace
    from sports import capabilities
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    fake = SimpleNamespace(data_version="ds-1:test", event_id=fc.event_id)

    def nba8(s, hcon, forecast_at, up, idmap, events, out, icon, log):
        confirm.note(out.get("fa1"), s, {"status": "unchanged", "record_id": "nba8-fake-id"}, fake)
        raise RuntimeError("nba8 pass died")
    monkeypatch.setattr(capabilities, "nba_stats8_markets", lambda: True)
    monkeypatch.setattr(capabilities, "nba_stats8_shadow_on", lambda: False)
    monkeypatch.setattr(forward, "_nba8_league", nba8)
    out = fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    lg = out["leagues"]["nba"]
    assert "nba8 pass died" in lg["nba8_error"]
    assert lg["confirmed"]["re_evaluated"] == 1 and lg["confirmed"]["confirmed"] == 1
    got = store.confirmations(scon, [fc.forecast_id, "nba8-fake-id"])
    assert list(got) == [fc.forecast_id]


def test_a_failed_run_record_publish_commits_nothing(fa, monkeypatch):
    """E: job failure -> no advance. The commit runs only after the run record is written and published."""
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    monkeypatch.setattr(pipeline, "publish_run", lambda s: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    assert store.confirmations(scon, [fc.forecast_id]) == {}


def test_a_later_league_that_raises_commits_nothing_for_an_earlier_one(fa, monkeypatch):
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    real = forward.forecast_league

    def league(scon_, hcon, lg, *a, **k):
        if lg == "nfl":
            raise RuntimeError("nfl pass died")
        return real(scon_, hcon, lg, *a, **k)
    monkeypatch.setattr(fwd, "league_order", lambda leagues, stamps=None: list(leagues))   # NBA first, then NFL
    monkeypatch.setattr(fwd, "refresh_nfl", lambda *a, **k: {"state": "off"})
    monkeypatch.setattr(forward, "forecast_league", league)
    with pytest.raises(RuntimeError, match="nfl pass died"):
        fwd.run(["nba", "nfl"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    assert store.confirmations(scon, [fc.forecast_id]) == {}


@pytest.mark.parametrize("raw_h,ok", [(1.9, True), (2.1, False)])
def test_injury_bound_includes_the_cache_life(raw_h, ok):
    """age = raw read age + 0.5 h cache; bound 2.5 h -> a 2.1 h raw read is held, 1.9 h confirms."""
    from datetime import timedelta
    at = confirm._dt("2026-01-31T21:00:00Z")
    fa1 = dict(confirm.start("nba", "2026-01-31T21:00:00Z"), history_through="2026-01-30T00:00:00Z",
               injury_read_at=(at - timedelta(hours=raw_h)).isoformat(), events={"e1": "2026-01-31T20:59:00Z"},
               ids=[("f1", "e1", "model")])
    rows, s = confirm.plan("nba", fa1, {"state": "ok"})
    assert bool(rows) is ok and (s["not_confirmed"] == ({} if ok else {"injury_report": 1}))


@pytest.mark.parametrize("raw_min,ok", [(114, True), (116, False)])
def test_schedule_bound_includes_the_cache_life(raw_min, ok):
    """age = raw read age + 5 min cache; bound 2 h -> 1h56 raw is held, 1h54 confirms."""
    from datetime import timedelta
    at = confirm._dt("2026-01-31T21:00:00Z")
    fa1 = dict(confirm.start("nba", "2026-01-31T21:00:00Z"), events={"e1": (at - timedelta(minutes=raw_min)).isoformat()},
               ids=[("f1", "e1", "market")])
    rows, s = confirm.plan("nba", fa1, {"state": "ok"})
    assert bool(rows) is ok and (s["not_confirmed"] == ({} if ok else {"schedule": 1}))


FA1_KEYS = {"cnf", "confirmed_at", "confirmed_rule", "source_as_of"}


def _snap_files(base):
    """{relative path: parsed JSON (or raw bytes)} of one snapshot build."""
    out = {}
    for p in sorted(Path(base).rglob("*")):
        if p.is_file():
            raw = p.read_bytes()
            try:
                out[p.relative_to(base).as_posix()] = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                out[p.relative_to(base).as_posix()] = raw
    return out


def _strip(o, drop):
    if isinstance(o, dict):
        return {k: _strip(v, drop) for k, v in o.items() if k not in drop}
    if isinstance(o, list):
        return [_strip(v, drop) for v in o]
    return o


def test_a_confirmation_changes_no_snapshot_byte_except_the_fa1_keys(fa, tmp_path):
    """Same store, same `now`: build with the confirmation row, delete it, build again. Every file is identical once the
    fa-1 keys and the build's own wall-clock / size bookkeeping are left out - grades, chances, stakes, letters, quotes,
    marks, results and every other file byte for byte."""
    scon, fc = fa
    _read(scon, inj_at="2026-01-31T21:25:00Z", ev_at="2026-01-31T21:26:00Z")
    fwd.run(["nba"], forecast_at="2026-01-31T21:30:00Z", **LOG)
    assert store.confirmations(scon, [fc.forecast_id])
    now = "2026-01-31T21:35:00Z"
    snapshots.build(scon, "nba", now=now, base=tmp_path / "with", history=False)
    scon.execute("DELETE FROM forecast_confirmations")
    scon.commit()
    snapshots.build(scon, "nba", now=now, base=tmp_path / "without", history=False)
    a, b = _snap_files(tmp_path / "with"), _snap_files(tmp_path / "without")
    assert sorted(a) == sorted(b)
    wall = {"build_s", "build_stage_s", "build_rss_mb"}  # the build's own timing / memory log (manifest.json)
    differs = sorted(k for k in a if a[k] != b[k])
    assert differs, "the confirmation reached no file"
    sa, sb = a["nba/manifest.json"].pop("sizes"), b["nba/manifest.json"].pop("sizes")   # file sizes: checked here
    assert sorted(sa) == sorted(sb) and {k for k in sa if sa[k] != sb[k]} <= {"board", "forecasts"}, (sa, sb)
    for k in a:
        if isinstance(a[k], bytes):
            assert a[k] == b[k], k
            continue
        assert _strip(a[k], FA1_KEYS | wall) == _strip(b[k], FA1_KEYS | wall), k
    # the fa-1 keys appear only in the 'with' build
    assert "confirmed_at" not in json.dumps(b) and '"cnf"' not in json.dumps(b)
