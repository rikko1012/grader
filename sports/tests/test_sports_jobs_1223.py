"""jobs-1223: the heavy jobs beside the boards stop repeating work whose inputs did not change, and write what a full run
writes. Every "same" below compares the kept way with the old way on the same store, after each change."""
import json
import os
import random
import time

import pytest

from sports import event_marks, ledger_incr, prebuilt, results_cache as rc, results_public as rp, store, web, without
from sports.contracts import Membership, Player
from sports.tests import helpers as h
from sports.tests import season_world as sw
from sports.tests.test_results_cache_1210 import _event, _fids, _shown_rows, season  # noqa: F401
from sports.tests.test_sheets import BRUNSON, KAT, _without_world


# ------------------------------------------------------------------------------------------------- which games changed
def _old_sigs(monkeypatch, con, lg):
    monkeypatch.setenv("SPORTS_EVENT_MARKS", "0")
    out = ledger_incr.event_sigs(con, lg)
    monkeypatch.delenv("SPORTS_EVENT_MARKS")
    return out


def _marks_same(monkeypatch, con, full=None):
    for lg in ("nba", "nfl"):
        st = {}
        got = event_marks.read(con, lg, st)
        assert {e: f"{s}|{f}" for e, (s, f) in got.items()} == ledger_incr.event_sigs(con, lg) == _old_sigs(monkeypatch, con, lg)
        assert list(got) == [e for part in rp.event_batches(con, lg) for e in part]
        assert ["|".join(x for ev in got for x in got[ev])] == [rc._sig(con, list(got))]
        if full is not None and lg == "nba":
            assert bool(st.get("full")) is full, st
    return got


def test_event_marks_equal_a_full_count_after_every_kind_of_change(season, monkeypatch):
    with store.opened() as con:
        _marks_same(monkeypatch, con, full=True)
        _marks_same(monkeypatch, con, full=False)
        o = store.get(con, con.execute("SELECT record_id FROM records WHERE kind='offer' AND event_id='nba:espn:901' "
                                       "AND platform='prizepicks' ORDER BY rid DESC LIMIT 1").fetchone()[0])
        store.put_many(con, sw._settle(o, 40.0, "decided", "2026-11-01T09:00:00Z", rev=2))      # a correction
        _marks_same(monkeypatch, con, full=False)
        _event(con, "nba", "nba:espn:9005", 22)                                              # a new game in the middle
        _event(con, "nfl", "nfl:espn:9999", 25, seed=3)
        got = _marks_same(monkeypatch, con, full=False)
        assert "nfl:espn:9999" in got
        # a game settled before it has any forecast, then forecast rows for it
        n = sw._offer("nba", "nba:espn:77", "nba:player:espn:1", "points", "prizepicks", "pp:x", 9.5, 0, sw._ts(23, 23))
        rid = store.put(con, n)["record_id"]
        store.put_many(con, sw._settle(n, 12.0, "decided", sw._ts(24, 6)))
        assert "nba:espn:77" not in event_marks.read(con, "nba")
        _marks_same(monkeypatch, con)
        store.put(con, sw._fc(n, rid, "sm-1", random.Random(1), 0))
        assert "nba:espn:77" in event_marks.read(con, "nba")
        _marks_same(monkeypatch, con, full=False)


def test_event_marks_count_again_when_they_cannot_be_trusted(season, monkeypatch):
    import sqlite3
    with store.opened() as con:
        _marks_same(monkeypatch, con, full=True)

        def edit(sql):
            c = sqlite3.connect(str(event_marks.path()))
            c.execute(sql)
            c.commit()
            c.close()
        for sql in ("UPDATE meta SET v='em-0' WHERE k='version'", "UPDATE meta SET v='1' WHERE k='full_at'",
                    "UPDATE meta SET v='99999999' WHERE k='top'", "UPDATE meta SET v='x' WHERE k='top'",
                    "DELETE FROM meta WHERE k='top'"):
            edit(sql)
            _marks_same(monkeypatch, con, full=True)
        edit("UPDATE mark SET n = n + 1")               # wrong counts: the run's own check finds them
        _marks_same(monkeypatch, con, full=True)
        event_marks.path().write_bytes(b"not a database" * 100)
        _marks_same(monkeypatch, con, full=True)
        con.execute("INSERT OR REPLACE INTO meta VALUES ('archived_kinds', 'forecast')")
        assert event_marks.read(con, "nba") is None     # rows of the kind may leave the store: read as before


def test_a_quiet_run_reads_no_settled_game_again(season, monkeypatch):
    with store.opened() as con:
        event_marks.read(con, "nba")
        seen = []
        real = event_marks.Marks._count
        monkeypatch.setattr(event_marks.Marks, "_count", lambda s, k, ev, t: seen.append(ev) or real(s, k, ev, t))
        assert len(event_marks.read(con, "nba")) >= 10
        assert len(seen) == event_marks.CHECK_EVENTS     # only the few games of its own check


# ------------------------------------------------------------------------------------------------------ public Results
def _run(con, **kw):
    return rp.build(con, **kw)


def test_results_file_stays_while_nothing_it_is_made_of_changed(season, monkeypatch):
    now = ["2026-11-05T12:00:00Z"]
    monkeypatch.setattr(rp, "now_utc", lambda: now[0])
    with store.opened() as con:
        # as in production: the comparison read is complete (its own failure rule is checked below)
        monkeypatch.setattr("sports.auto_build_results.Reliability.result", lambda self, con, until=None: {})
        assert not _run(con).get("unchanged")
        first = rp.path().read_bytes()
        now[0] = "2026-11-05T12:30:00Z"
        with monkeypatch.context() as m:
            m.setattr(rp, "league_block", lambda *a, **k: pytest.fail("assembled although nothing changed"))
            out = _run(con)
        assert out["ok"] and out["unchanged"] and out["results_cache"]["chunks_read"] == 0
        assert rp.path().read_bytes() == first


def _built(con, monkeypatch, keep):
    monkeypatch.setenv("SPORTS_RESULTS_KEEP", keep)
    out = _run(con)
    monkeypatch.delenv("SPORTS_RESULTS_KEEP")
    return out


def test_any_change_builds_the_results_file_again(season, monkeypatch):
    now = ["2026-11-05T12:00:00Z"]
    monkeypatch.setattr(rp, "now_utc", lambda: now[0])
    monkeypatch.setattr("sports.auto_build_results.Reliability.result", lambda self, con, until=None: {})
    with store.opened() as con:
        def rebuilt():
            """This run builds, and the file it writes is the one a run without the rule writes."""
            assert not _run(con).get("unchanged")
            got = rp.path().read_bytes()
            assert not _built(con, monkeypatch, "0").get("unchanged")
            assert rp.path().read_bytes() == got
            assert _run(con).get("unchanged")
        rebuilt()
        o = store.get(con, con.execute("SELECT record_id FROM records WHERE kind='offer' AND event_id='nba:espn:901' "
                                       "AND platform='prizepicks' ORDER BY rid DESC LIMIT 1").fetchone()[0])
        store.put_many(con, sw._settle(o, 40.0, "decided", "2026-11-01T09:00:00Z", rev=2))
        rebuilt()
        _event(con, "nba", "nba:espn:9005", 22)
        rebuilt()
        _shown_rows(con, "nfl", _fids(con, "nfl", 10, offset=200), at="2026-10-30T12:00:00Z")   # a first-shown grade
        rebuilt()
        monkeypatch.setenv("SPORTS_UI_MODELS", "mi-1,sm-1")                                      # a setting
        rebuilt()
        rp.path().write_bytes(rp.path().read_bytes() + b" ")                                     # not our file
        rebuilt()
        now[0] = "2026-11-06T06:30:00Z"                                                          # the next Central day
        rebuilt()
        real = time.time
        monkeypatch.setattr(rp.time, "time", lambda: real() + rp.KEEP_S + 1)                     # never older than this
        assert not _run(con).get("unchanged")


def test_new_picks_and_names_do_not_assemble_the_season_again(season, monkeypatch):
    """Members save picks all day (their totals are in the file) and a name can be corrected: both are written into the kept
    file, exactly as a full build writes them, and the season keeps its own age."""
    now = ["2026-11-05T12:00:00Z"]
    monkeypatch.setattr(rp, "now_utc", lambda: now[0])
    monkeypatch.setattr("sports.auto_build_results.Reliability.result", lambda self, con, until=None: {})
    with store.opened() as con:
        _run(con)
        at = json.loads(rp._keep_path().read_text(encoding="utf-8"))["at"]
        who = next(r for r in json.loads(rp.path().read_text(encoding="utf-8"))["leagues"]["nba"]["recent"])

        def touched():
            with monkeypatch.context() as m:
                m.setattr(rp, "_league", lambda *a, **k: pytest.fail("assembled although only picks or names changed"))
                out = _run(con)
                assert out["unchanged"] and out["touched_up"]
                got = rp.path().read_bytes()
                assert "touched_up" not in _run(con)                                             # and only once
            assert json.loads(rp._keep_path().read_text(encoding="utf-8"))["at"] == at
            assert not _built(con, monkeypatch, "0").get("unchanged")
            assert rp.path().read_bytes() == got
        monkeypatch.setattr(rp, "tracked_picks", lambda: {"leagues": {"nba": {"picks": 3, "pending": 1}}})
        touched()
        store.put(con, Player(who["player_id"], "nba", "Corrected Name"), known_at="2026-11-05T11:00:00Z")
        touched()
        assert b"Corrected Name" in rp.path().read_bytes()
        monkeypatch.setattr(rp, "tracked_picks", lambda: 1 / 0)                                  # cannot be told: built
        monkeypatch.setattr(rp, "_league", lambda *a, **k: (_ for _ in ()).throw(LookupError("built")))
        with pytest.raises(LookupError):
            _run(con)


def test_a_restart_or_another_release_note_is_not_a_change(season, monkeypatch):
    monkeypatch.setattr("sports.auto_build_results.Reliability.result", lambda self, con, until=None: {})
    with store.opened() as con:
        _run(con)
        for k in ("HOSTNAME", "RENDER_INSTANCE_ID", "RENDER_GIT_COMMIT"):
            monkeypatch.setenv(k, "another")
            assert _run(con).get("unchanged"), k
        monkeypatch.setenv("SPORTS_ANYTHING", "1")
        assert not _run(con).get("unchanged")


def test_an_incomplete_comparison_is_tried_again_sooner(season, monkeypatch):
    monkeypatch.setattr("sports.auto_build_results.Reliability.result", lambda self, con, until=None: {
        "auto_build": {"audit": {"failure": {"type": "timeout"}}}})
    with store.opened() as con:
        _run(con)
        assert _run(con)["unchanged"]
        real = time.time
        monkeypatch.setattr(rp.time, "time", lambda: real() + rp.KEEP_FAILED_S + 1)
        assert not _run(con).get("unchanged")


def test_new_shown_rows_are_found_without_reading_the_old_ones(season, monkeypatch):
    monkeypatch.setattr(rc, "_code", lambda: "fixed")   # the code hash would see the replaced _fps
    with store.opened() as con:
        rc.fill(con)
        rc._PLANS.clear()
        with monkeypatch.context() as m:
            m.setattr(rc, "_fps", lambda *a: pytest.fail("read every shown row"))
            assert rc.fill(con)["results_cache"]["chunks_read"] == 0
            _shown_rows(con, "nfl", _fids(con, "nfl", 40, offset=200), at="2026-10-30T12:00:00Z")
            assert rc.fill(con)["results_cache"]["chunks_read"] > 0
            assert rc.fill(con)["results_cache"]["chunks_read"] == 0
        seen = []
        real = rc._fps
        monkeypatch.setattr(rc, "_fps", lambda *a: seen.append(1) or real(*a))
        monkeypatch.setattr(rc, "FPS_FULL_S", 0)
        rc.fill(con)
        assert len(seen) == 2                           # the full read still happens


def test_an_edited_old_shown_row_is_found_by_the_next_full_read(season, monkeypatch):
    """No job edits a shown row; a hand edit is found at the next full read, at once with the switch off."""
    import sqlite3

    from sports.model import shown
    with store.opened() as con:
        rc.fill(con)
        for n, setting in enumerate((("FPS_FULL_S", 0), None)):
            c = sqlite3.connect(str(shown.path()))
            c.execute("UPDATE shown SET p_over = p_over - 0.05 WHERE rowid = (SELECT MIN(rowid) FROM shown)")
            c.commit()
            c.close()
            assert rc.fill(con)["results_cache"]["chunks_read"] == 0
            with monkeypatch.context() as m:
                if setting:
                    m.setattr(rc, *setting)
                else:
                    m.setenv("SPORTS_RESULTS_FPS_NEW", "0")
                assert rc.fill(con)["results_cache"]["chunks_read"] == 1


# ------------------------------------------------------------------------------------------------------ games without
def _same_without(con, monkeypatch, full):
    """The kept build = a build that reads everything, for both leagues."""
    for lg in ("nba", "nfl"):
        got = without.build(con, lg)
        a = without.load(lg)
        monkeypatch.setenv("SPORTS_WITHOUT_KEPT", "0")
        without.build(con, lg)
        monkeypatch.delenv("SPORTS_WITHOUT_KEPT")
        assert a == without.load(lg)
        assert bool(got["history"].get("full")) is full, got
    return a


def test_games_without_from_new_rows_equals_a_full_read(monkeypatch):
    con = _without_world()
    now = ["2026-10-24T12:00:00Z"]
    monkeypatch.setattr(without, "now_utc", lambda: now[0])
    t = "2026-10-24T09:00:00Z"
    _same_without(con, monkeypatch, True)
    _same_without(con, monkeypatch, False)
    out = lambda e: without.load("nba")["teams"][h.NY]["games"][f"nba:espn:{e}"]["out"]     # noqa: E731
    without.build(con, "nba")
    assert out(601) == {BRUNSON: "absent"}
    steps = [
        # an explicit did-not-play line, then its correction to played, then back
        lambda: store.put(con, h.stat(pid=BRUNSON, part="min", value=0.0, participation="did_not_play", eid="nba:espn:601",
                                      observed_at=t)),
        lambda: store.put(con, h.stat(pid=BRUNSON, part="min", value=9.0, eid="nba:espn:601", observed_at="2026-10-24T09:10:00Z")),
        lambda: store.put(con, h.stat(pid=BRUNSON, part="min", value=0.0, participation="did_not_play", eid="nba:espn:601",
                                      observed_at="2026-10-24T09:20:00Z")),
        # a stat that is not minutes changes nothing
        lambda: store.put(con, h.stat(pid=BRUNSON, part="pts", value=9.0, eid="nba:espn:601", observed_at=t)),
        # a new final game one of them missed
        lambda: (store.put(con, h.event(eid="nba:espn:603", home=h.NY, away=h.BOS, start="2026-10-23T23:30:00Z",
                                        status="final")),
                 store.put(con, h.stat(pid=KAT, part="min", value=30.0, eid="nba:espn:603", observed_at=t))),
        # a roster membership, then its end
        lambda: store.put(con, Membership(player_id=BRUNSON, team_id=h.NY, valid_from="2026-07-01T00:00:00Z", valid_to=None,
                                          source="espn", observed_at=t, known_at=t)),
        lambda: store.put(con, Membership(player_id=BRUNSON, team_id=h.NY, valid_from="2026-07-01T00:00:00Z",
                                          valid_to="2026-10-22T00:00:00Z", source="espn",
                                          observed_at="2026-10-24T09:30:00Z", known_at="2026-10-24T09:30:00Z")),
        # a renamed player
        lambda: store.put(con, Player(player_id=BRUNSON, league="nba", name="J. Brunson", position="G", status="active",
                                      observed_at=t, known_at=t)),
    ]
    seen = [json.dumps(without.load("nba")["teams"], sort_keys=True)]
    for step in steps:
        step()
        _same_without(con, monkeypatch, False)
        seen.append(json.dumps(without.load("nba")["teams"], sort_keys=True))
    assert seen[1] != seen[0] and seen[2] != seen[1] and seen[3] == seen[1] and seen[4] == seen[3]
    assert seen[5] != seen[4] and seen[7] != seen[6]
    assert without.load("nba")["players"][BRUNSON] == "J. Brunson"
    con.close()


def test_games_without_reads_everything_when_it_must(monkeypatch):
    con = _without_world()
    monkeypatch.setattr(without, "now_utc", lambda: "2026-10-24T12:00:00Z")
    _same_without(con, monkeypatch, True)
    _same_without(con, monkeypatch, False)
    without.kept_path("nba").write_bytes(b"damaged")
    without.kept_path("nfl").unlink()
    _same_without(con, monkeypatch, True)
    with monkeypatch.context() as m:
        m.setattr(without, "KEPT_FULL_S", 0)
        _same_without(con, m, True)
    with monkeypatch.context() as m:
        m.setattr(without, "_code", lambda: "another version")
        _same_without(con, m, True)
    _same_without(con, monkeypatch, True)               # and back
    # a membership known only after the build's clock is not kept as read
    store.put(con, Membership(player_id=BRUNSON, team_id=h.BOS, valid_from="2026-10-19T23:00:00Z",
                              valid_to="2026-10-19T23:00:00Z", source="espn_gamelog", observed_at="2026-10-25T00:00:00Z",
                              known_at="2026-10-25T00:00:00Z"))
    without.build(con, "nba")
    monkeypatch.setattr(without, "now_utc", lambda: "2026-10-25T12:00:00Z")
    for lg in ("nba",):
        without.build(con, lg)
        a = without.load(lg)
        monkeypatch.setenv("SPORTS_WITHOUT_KEPT", "0")
        without.build(con, lg)
        assert a == without.load(lg)
    con.close()


# ----------------------------------------------------------------------------------------------------------- slip pool
def test_the_slip_pool_is_built_only_while_something_asks_for_it(monkeypatch):
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "x" * 40)
    built = []
    monkeypatch.setitem(web.SNAPSHOTS, "slips_pool", ("sports.tests.test_sports_jobs_1223:_fake_pool", 600, 1200))
    monkeypatch.setattr(prebuilt, "_ASKED", {})
    monkeypatch.delenv("SPORTS_UI", raising=False)
    globals()["_fake_pool"] = lambda con: built.append(1) or {("slips_pool", "nba", "underdog", "member"): {"legs": []}}
    store.connect().close()
    key = ("slips_pool", "nba", "underdog", "member")
    rep = prebuilt.build()
    assert rep == {"slips_pool": {"ok": True, "idle": "no page reads it"}} and not built
    assert "slips_pool" not in prebuilt.state()["snapshots"] and "slips_pool" in prebuilt.state()["idle"]
    for v, research in (("1", False), ("0", True)):     # is the run still needed for the research pages (live: no)
        monkeypatch.setenv("SCOUT_NEW_SPORTS_IMPORT", v)
        assert prebuilt.state()["idle"]["slips_pool"]["research"] is research
    assert prebuilt.lookup(key) is prebuilt.MISS        # the first request: from now on it is built again
    assert prebuilt.build()["slips_pool"]["keys"] == 1 and built == [1]
    assert prebuilt.lookup(key) == {"legs": []} and "slips_pool" in prebuilt.state()["snapshots"]
    old = time.time() - prebuilt.WANTED_S - 60
    os.utime(prebuilt._wanted_file("slips_pool"), (old, old))
    assert "idle" in prebuilt.build()["slips_pool"] and built == [1]
    monkeypatch.setenv("SPORTS_UI", "owner")            # the page is on: always kept built
    assert prebuilt.build()["slips_pool"]["keys"] == 1
    monkeypatch.delenv("SPORTS_UI")
    monkeypatch.setenv("SPORTS_PREBUILT_ON_DEMAND", "0")
    assert prebuilt.build()["slips_pool"]["keys"] == 1
    monkeypatch.delenv("SPORTS_PREBUILT_ON_DEMAND")
    assert prebuilt.build(["slips_pool"])["slips_pool"]["keys"] == 1     # by name: always


def test_an_idle_slip_pool_raises_no_alert_and_the_research_pass_still_runs(monkeypatch, capsys):
    from sports import research_publish, service
    monkeypatch.setenv("SPORTS_TOKEN_SECRET", "x" * 40)
    monkeypatch.delenv("SPORTS_UI", raising=False)
    monkeypatch.setenv("_SCOUT_RESEARCH_WINDOW", f"{time.monotonic() + 600}|288")
    ran = []
    monkeypatch.setattr(research_publish, "after_snapshots", lambda: ran.append(1))
    monkeypatch.setattr(service, "apply_default_flags", lambda: None)      # it sets os.environ for the whole process
    with pytest.raises(SystemExit) as e:
        service.main(["snapshots"])
    assert e.value.code == 0 and ran == [1]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["slips_pool"]["idle"]
