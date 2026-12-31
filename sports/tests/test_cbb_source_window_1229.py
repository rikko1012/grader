"""Synthetic CBB read-through checks, including authoritative fallback and current-time corrections."""
from contextlib import closing, contextmanager
from datetime import timedelta
import json

import pytest

from sports.new_sports import cbb_sources, college_refresh, member, nhl_sources, store
from sports.tests.test_college_quote_history_1229 import prepared
from sports.tests.test_cbb_finish_1229 import Clock, slate  # noqa: F401
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401
from sports.tests.test_new_sports_shadow_1211 import game

SWITCH = "SPORTS_CBB_WINDOW_REUSE"
PID = "cbb:espn:5313548"


def _at(sec):
    return fx.iso(fx.NOW + timedelta(seconds=sec))


def _artifact(path):
    return path.with_name(cbb_sources.NAME)


def _read(path, sec):
    with store.history_batch() as history:
        pages = cbb_sources.Pages(path.parent, history, _at(sec))
        result = pages.read(PID)
        pages.finish({}, True)
    pages.flush()
    return result


def _compare(path, sec):
    source = store.history(path, "cbb", PID, 40, as_of=_at(sec))
    assert _read(path, sec) == source
    return source


def _next(path, sec, pts=89):
    box = store.history(path, "cbb", PID, 1, as_of=_at(sec))[0]
    box.pop("_revision")
    box.update(stats=dict(box["stats"], pts=pts), observed_at=_at(sec), known_at=_at(sec))
    store.append(path, [box])


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    prepared(tmp_path, "cbb", "underdog")
    return tmp_path / "cbb/history.db"


@pytest.mark.parametrize("enabled", [None, "0", "1"])
def test_member_switch_and_identity_recheck(tmp_path, monkeypatch, enabled):
    o = prepared(tmp_path, "cbb", "prizepicks")
    offers = [dict(o, offer_id=str(100000+i)) for i in range(400)]
    if enabled is None:
        monkeypatch.delenv(SWITCH, raising=False)
    else:
        monkeypatch.setenv(SWITCH, enabled)
    artifact = _artifact(tmp_path / "cbb/history.db")
    for sec in (0, 8, 16):
        put(tmp_path, offers, sec, "prizepicks", "cbb")
        if sec == 16:
            roster = tmp_path / "cbb/rosters/58.json"
            member.write(roster, dict(observed_at=_at(sec), players=[]))
        report = member.run(tmp_path, sports=["cbb"], env=fx.on("cbb"), now=fx.NOW+timedelta(seconds=sec))
        assert report["status"] == "ok"
        row = read(tmp_path, sec+1, fx.on("cbb"), "cbb")["rows"][0]
        assert artifact.exists() is (enabled != "0")
        if sec == 16:
            assert "research_log" not in row
        else:
            assert row["research_log"]["games"][0][-1] == (10 if not sec else 60)
        assert "forecast" not in row


def test_retains_every_revision_for_forward_and_backward_clocks(db, monkeypatch):
    seen = []
    single = cbb_sources.Pages._page

    def count(self, player):
        result = single(self, player)
        seen.append((self.loaded, self.hits))
        return result

    monkeypatch.setattr(cbb_sources.Pages, "_page", count)
    for sec, pts in [(0,10), (1,60), (8,60), (0,10), (-1,10)]:
        assert _compare(db, sec)[0]["stats"]["pts"] == pts
    assert seen == [(1,0)] + [(0,1)] * 4


def test_import_visibility_and_rowid_tie_are_ranked_at_each_cutoff(db):
    _next(db, 1, pts=83)
    rev = store.history(db, "cbb", PID, 1, as_of=_at(1))[0]["_revision"]
    with closing(store.open_store(db)) as con, con:
        con.execute("CREATE TABLE import_availability(revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL)")
        con.execute("INSERT INTO import_availability VALUES (?, ?)", (rev, _at(9)))
    for sec, pts in [(0,10), (1,60), (8,60), (9,83), (8,60)]:
        assert _compare(db, sec)[0]["stats"]["pts"] == pts


def test_rotated_history_bypasses_both_page_readers_and_keeps_revision_order(db):
    # Warm a real page before sealing. The fixture has a correction at +1s.
    before = {s: _compare(db, s) for s in (0, 1)}
    assert [before[s][0]["stats"]["pts"] for s in (0, 1)] == [10, 60]
    assert len(before[1]) == 12
    page = _artifact(db).read_bytes()
    report = store.source_archive.rotate(db.parent, "history", now=fx.NOW + timedelta(days=600),
                                         max_rows=40, reserve_bytes=0)
    assert report["status"] == "archived", report
    with closing(store.open_store(db)) as con:
        assert not con.execute("SELECT 1 FROM observations WHERE player=?", (PID,)).fetchone()

    # A live correction with the same timestamp as the archived one wins the
    # revision tie. Rewinding the as-of cutoff must still find the old game.
    _next(db, 1, pts=83)
    for reader in (cbb_sources.Pages, cbb_sources._PricePages):
        for sec in (1, 0):
            with store.history_batch() as history:
                pages = reader(db.parent, history, _at(sec))
                games = pages.read(PID)
                assert pages.pin is None and pages.hits == pages.loaded == 0
                pages.finish({}, True)
            pages.flush()
            assert _artifact(db).read_bytes() == page
            assert games == store.history(db, "cbb", PID, 40, as_of=_at(sec))
            assert games[1:] == before[sec][1:]
            if sec == 1:
                assert games[0]["stats"]["pts"] == 83
            else:
                assert games == before[0]


def test_dnp_correction_never_resurrects_an_earlier_value(db):
    box = _compare(db, 10)[0]
    box.pop("_revision")
    box.update(observed_at=_at(11), known_at=_at(11), stats={}, context={
        "completed":True, "did_not_play":True, "participation":"did_not_play",
        "participation_source":"boxscore.players.statistics.athletes.didNotPlay"})
    store.append(db, [box])
    assert _compare(db, 10)[0]["stats"]["pts"] == 60
    assert _compare(db, 11)[0]["stats"] == {}


def test_new_writer_never_replaces_the_pinned_view_and_old_fill_is_discarded(db):
    with store.history_batch() as history:
        pages = cbb_sources.Pages(db.parent, history, _at(8))
        first = pages.read(PID)
        _next(db, 3)
        assert first == pages.read(PID) == history(db, "cbb", PID, 40, as_of=_at(8))
        pages.finish({}, True)
    pages.flush()
    assert not _artifact(db).exists()
    assert _compare(db, 8)[0]["stats"]["pts"] == 89


@pytest.mark.parametrize("failure", ["bad_hash", "past_life", "future_file", "changed_db", "over_limit"])
def test_ineligible_files_are_cold_misses(db, monkeypatch, failure):
    _compare(db, 8)
    artifact = _artifact(db)
    if failure == "bad_hash":
        artifact.write_bytes(b"x"*32 + artifact.read_bytes()[32:])
    elif failure == "over_limit":
        artifact.write_bytes(b"x"*(nhl_sources.FILE_LIMIT+1))
    elif failure == "changed_db":
        _next(db, 3)
    else:
        created = json.loads(artifact.read_bytes()[32:])[1]
        monkeypatch.setattr(cbb_sources.time, "time",
                            lambda: created + (nhl_sources.MAX_SECONDS if failure == "past_life" else -1))
    misses = []
    original = cbb_sources.Pages._page

    def spy(self, pid):
        misses.append(pid not in self.slots)
        return original(self, pid)

    monkeypatch.setattr(cbb_sources.Pages, "_page", spy)
    assert _compare(db, 8)[0]["stats"]["pts"] == (89 if failure == "changed_db" else 60)
    assert misses == [True]


@pytest.mark.parametrize("reason", ["too_many", "payload", "segmented", "missing_stamp", "ended_tx"])
def test_only_complete_pinned_40_game_source_can_hit(db, monkeypatch, reason):
    if reason in ("too_many", "payload"):
        count = 260 if reason == "too_many" else 12
        rows = [game("5313548", i, sport="cbb", event=f"cbb:espn:{8100+i}",
                     start=fx.NOW-timedelta(days=32+i)) for i in range(count)]
        if reason == "payload":
            for row in rows:
                row["context"]["extra"] = "x"*22000
        store.append(db, rows)
    elif reason == "segmented":
        monkeypatch.setattr(store.source_archive, "FORCE_COPY", True)
    elif reason == "missing_stamp":
        monkeypatch.setattr(nhl_sources, "_stamp", lambda path: None)
    elif reason == "ended_tx":
        original = cbb_sources.Pages._open

        def ended(self):
            original(self)
            self.pin.rollback()
        monkeypatch.setattr(cbb_sources.Pages, "_open", ended)
    with store.history_batch() as ordinary:
        expected = ordinary(db, "cbb", PID, 40, as_of=_at(8))
    seen = []
    history = store.history

    def canonical(*args, **kwargs):
        seen.append(args[2])
        return history(*args, **kwargs)

    monkeypatch.setattr(store, "history", canonical)
    assert _read(db, 8) == expected
    assert seen == [PID]
    assert not _artifact(db).exists()


def test_slow_current_pass_uses_only_newly_eligible_source_rows(slate, monkeypatch):
    original = store.source_archive.history_snapshot
    path = slate / "cbb" / "history.db"

    def build(enabled, sec, delay):
        with monkeypatch.context() as patch:
            patch.setenv(SWITCH, str(int(enabled)))
            tick = Clock(patch, after=-1)
            calls = []

            def trace(sql):
                if "FROM observations" in sql and "player=" in sql:
                    calls.append(1)
                    tick.t += delay

            @contextmanager
            def snapshot(db):
                with original(db) as con:
                    con.set_trace_callback(trace)
                    yield con

            patch.setattr(store.source_archive, "history_snapshot", snapshot)
            doc = member.build(slate, "cbb", now=fx.NOW + timedelta(seconds=sec),
                               clock=tick.monotonic, form_deadline=36.699,
                               college_proofs=college_refresh.Proofs(slate / "cbb"),
                               env=dict(fx.on("cbb"), SCOUT_MEMBER_WORKLOAD="0"))
            assert not doc["counts"].get("research_unavailable"), doc["counts"]
            return doc["rows"], doc["counts"], len(calls)

    # The first pass delays each player SELECT. It cannot save a late file.
    slow, metrics, n = build(True, 0, .131)
    assert n == 59 and metrics["cbb_time_deferred"] and not _artifact(path).exists()
    first, metrics, n = build(True, 0, 0)
    assert n == metrics["cbb_source_loaded"] == 81 and _artifact(path).is_file()
    control, _, n = build(False, 8, 0)
    assert n == 81 and first != control
    ordinary, metrics, n = build(False, 8, .131)
    assert n == 59 and metrics["cbb_pending_time_deferred"] == 1 and len(ordinary) == 400
    warm, metrics, n = build(True, 8, .131)
    assert n == metrics["cbb_source_loaded"] == metrics["cbb_time_deferred"] == 0
    assert metrics["cbb_source_hits"] == 81 and len(warm) == 401 and warm == control
    assert first[-1]["research_log"]["games"][0][-1] == 10
    assert warm[-1]["research_log"]["games"][0][-1] == 60
    assert warm[-1]["quote"]["missing_reason"] == "refresh_pending"
    assert warm[-1]["offer"] == first[-1]["offer"] and not any("forecast" in r for r in warm)


def test_disabling_proof_generation_does_not_open_a_second_reader(slate, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    env = dict(fx.on("cbb"), SPORTS_COLLEGE_QUOTE_HISTORY_1229="0")
    report = member.run(slate, sports=["cbb"], env=env, now=fx.NOW)
    assert report["status"] == "ok"
    counts = report["sports"]["cbb"]["counts"]
    assert "cbb_source_hits" not in counts and not _artifact(slate / "cbb/history.db").exists()
    assert counts["research_logs"] == 401
