"""R1 x R5 integration (2026-12-04): one card, one 'Teammates out' list.

R5 (av-1204) leaves a listed Out out of the card's Overview teammates list for a game ESPN expects him back by (or whose
designation is not a ruling); R1 made the factor engine's 'Teammates out' row name every definite out "as on the
card's Overview list". Combined, the engine row (and its vacated minutes / targets) still named the player the Overview
row left out. The snapshot build now passes the engine the ESPN ids the Overview row leaves out for that game, and an
engine section computed with another set is embedded without its teammate rows. Every name is a TEST FIXTURE."""
import json
from datetime import datetime, timezone

from sports import snapshots, store
from sports.games import factors
from sports.tests.test_injury_ids_1204 import (gdb, nfl, nba, _collect, _body, _entry, NFL, NBA, JAX, CLE,  # noqa: F401
                                               AFTER_NBA)
from sports.tests import test_availability_av1 as base
from sports.tests.test_availability_av1 import KAT, MATE, inj, desig

MATE_ID = MATE.rsplit(":", 1)[-1]


def test_nfl_engine_leaves_out_a_teammate_the_overview_does_not_list(gdb, nfl, monkeypatch):
    _collect(gdb, monkeypatch, NFL, _body(JAX, [_entry("4432620", "Receiver Eleven", "Out")]))
    data = factors.LeagueData(gdb, "nfl", datetime(2026, 10, 20, tzinfo=timezone.utc))
    args = (gdb, data, "4360310", JAX, nfl["away_id"], "x", "2026-10-25T17:00:00Z", "pass_yds")
    assert factors.compute(*args, home=True)["factors"]["teammates_out"] == "Receiver Eleven"     # R1 unchanged
    f = factors.compute(*args, home=True, not_out=["4432620"])["factors"]
    assert f["teammates_out"] == "none" and f["vacated_tgt_share"] == 0


def test_nba_engine_leaves_out_his_name_and_his_minutes(gdb, nba, monkeypatch):
    _collect(gdb, monkeypatch, NBA, _body(CLE, [_entry("3908809", "Donovan Mitchell", "Out")]))
    data = factors.LeagueData(gdb, "nba", AFTER_NBA)
    args = (gdb, data, "4066328", CLE, nba["home_id"], "next", "2025-10-24T23:00:00Z", "rebounds")
    full = factors.compute(*args, home=False)["factors"]
    assert "Donovan Mitchell" in full["teammates_out"] and full["vacated_min"] > 0
    f = factors.compute(*args, home=False, not_out=["3908809"])
    assert f["factors"]["teammates_out"] == "none" and f["factors"]["vacated_min"] == 0
    assert f["factors"]["vacated_usage"] == 0 and "with_without_delta" not in f["factors"]


def test_a_section_computed_with_another_set_drops_only_the_teammate_rows():
    rows = [{"key": k, "label": k, "value": 1} for k in snapshots.ENGINE_MATE_KEYS + ("rest_days",)]
    sec = {"label": "x", "by_stat": {"points": rows}}
    assert snapshots.engine_matches_overview(sec, None) is sec and snapshots.engine_matches_overview(sec, []) is sec
    assert snapshots.engine_matches_overview(dict(sec, not_out=["1"]), ["1"])["by_stat"]["points"] == rows
    for stamp, cur in ((None, ["1"]), (["1"], None), (["1"], ["2"])):
        got = snapshots.engine_matches_overview(dict(sec, **({"not_out": stamp} if stamp else {})), cur)
        assert [r["key"] for r in got["by_stat"]["points"]] == ["rest_days"]
    assert [r["key"] for r in rows] == list(snapshots.ENGINE_MATE_KEYS) + ["rest_days"]      # never mutated


def _setup(tmp_path, monkeypatch, mate_rd):
    con = store.connect()
    base._world(con)
    store.put(con, inj(KAT, "questionable", "2026-10-23T20:30:00Z"))
    store.put(con, inj(MATE, "out", "2026-10-23T20:30:00Z", as_of="2026-10-23T17:00:00Z"))
    base._news(tmp_path, monkeypatch, {MATE: desig("GTD", mate_rd, "2026-10-23T17:00Z")})
    return con


def _wanted(root):
    return json.loads((root / "context_wanted.json").read_text(encoding="utf-8"))["wanted"]


def _mates(pf):
    return [i["player_id"] for c in pf["factors"]["context"] if c["key"] == "teammates_out" for i in c["items"]]


def test_build_passes_the_engine_the_teammates_the_overview_leaves_out(tmp_path, monkeypatch):
    """Production path (context job, not inline): the wanted file names the left-out teammate, and a context result
    computed without that set is embedded without its teammate rows until the job catches up."""
    monkeypatch.delenv("SPORTS_CONTEXT_INLINE", raising=False)
    con = _setup(tmp_path, monkeypatch, "2026-10-23")             # MATE expected back by the 10-23 game
    b = tmp_path / "b"
    _, pf, _, _ = base._build(con, b)
    root = snapshots.snap_root(b) / "nba"
    assert _mates(pf) == [] and _wanted(root)[KAT]["not_out"] == [MATE_ID]
    # an older context-job result (computed before the board's read: no stamp) names him -> his rows are left out
    rows = [{"key": "teammates_out", "label": "Teammates out", "group": "Role & rest", "value": "Mate Name"},
            {"key": "vacated_min", "label": "Minutes per game of teammates out", "group": "Role & rest", "value": 30.0},
            {"key": "rest_days", "label": "Rest days", "group": "Role & rest", "value": 2.0}]
    (root / "context").mkdir(parents=True, exist_ok=True)
    sec = {"label": "c", "as_of": base.NOW, "by_stat": {"points": rows}, "missing": {}, "not_held": []}
    (root / "context" / f"{snapshots.safe_name(KAT)}.json").write_text(json.dumps(sec), encoding="utf-8")
    (root / "player_context.json").write_text(json.dumps({"as_of": base.NOW, "summary": {}, "pids": [KAT]}),
                                              encoding="utf-8")
    _, pf, _, _ = base._build(con, b)
    assert [r["key"] for r in pf["factors"]["engine"]["by_stat"]["points"]] == ["rest_days"]
    # the same result stamped with the board's set is embedded whole
    (root / "context" / f"{snapshots.safe_name(KAT)}.json").write_text(json.dumps(dict(sec, not_out=[MATE_ID])),
                                                                       encoding="utf-8")
    _, pf, _, _ = base._build(con, b)
    assert pf["factors"]["engine"]["by_stat"]["points"] == rows
    con.close()


def test_build_shown_teammate_leaves_nothing_out(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTS_CONTEXT_INLINE", raising=False)
    con = _setup(tmp_path, monkeypatch, "2026-11-02")             # MATE out past the game: shown -> nothing left out
    _, pf, _, _ = base._build(con, tmp_path / "b")
    assert _mates(pf) == [MATE] and "not_out" not in _wanted(snapshots.snap_root(tmp_path / "b") / "nba")[KAT]
    con.close()


def test_build_rollback_leaves_the_engine_as_r1(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTS_CONTEXT_INLINE", raising=False)
    con = _setup(tmp_path, monkeypatch, "2026-10-23")
    monkeypatch.setenv("SPORTS_AVAIL_DATES_1204", "0")            # av-1: every listed record shown -> R1 exactly
    _, pf, _, _ = base._build(con, tmp_path / "c")
    assert _mates(pf) == [MATE] and "not_out" not in _wanted(snapshots.snap_root(tmp_path / "c") / "nba")[KAT]
    con.close()


def test_context_job_passes_the_set_to_the_engine_and_stamps_the_section(gdb, nba, monkeypatch):
    from sports import player_context
    _collect(gdb, monkeypatch, NBA, _body(CLE, [_entry("3908809", "Donovan Mitchell", "Out")]))

    class Keep:                                                   # build() closes its store; the fixture owns it
        def __getattr__(self, k):
            return getattr(gdb, k)

        def close(self):
            pass
    monkeypatch.setattr(player_context, "_games_db", lambda: Keep())
    w = {"team_id": f"nba:team:espn:{CLE}", "opp_id": f"nba:team:espn:{nba['home_id']}", "event_id": "nba:espn:next",
         "start_utc": "2025-10-24T23:00:00Z", "home": False, "stats": ["rebounds"]}
    pid = "nba:player:espn:4066328"

    def mates(sec):
        return {r["key"]: r["value"] for r in sec["by_stat"]["rebounds"] if r["key"] in snapshots.ENGINE_MATE_KEYS}
    full, _ = player_context.build("nba", "basketball", "2025-10-23T02:00:00Z", {pid: w})
    left, _ = player_context.build("nba", "basketball", "2025-10-23T02:00:00Z", {pid: dict(w, not_out=["3908809"])})
    assert "not_out" not in full[pid] and "Donovan Mitchell" in mates(full[pid])["teammates_out"]
    assert left[pid]["not_out"] == ["3908809"] and mates(left[pid])["teammates_out"] == "none"
    assert mates(left[pid])["vacated_min"] == 0
