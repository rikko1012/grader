"""No production store, settings, external connection or environment changes."""

from copy import deepcopy
from datetime import UTC, date, datetime

import pytest

import perf_live as perf
from scripts import cs2_n0_archive as archives
from scripts import cs2_n0_preview as preview


def sample():
    return {
        "revision": "N0",
        "rule": "n0-r4",
        "old_top_n": 200,
        "backfill_from": perf.BACKFILL_FROM,
        "new_from": perf.NEW_FROM,
        "matches_in_n0": preview.PRE + preview.LATE,
        "counts": {"in": preview.LATE},
        "stale": True,
        "resume_switch": False,
        "pinned": f"N0/n0-r4:pre={preview.PRE};late_in={preview.LATE};sha={preview.BASE};STALE evaluated 2026-12-04T19:20:24Z",
        "carried": {"pre": [], "in": []},
        "evaluated_at": 1796412024.744191,
        "last_refused": {
            "old_sha": preview.BASE,
            "new_sha": "a763e9f9c574",
            "seed_n": 0,
            "seed": [],
            "in_n": 1,
            "in": [{"matchid": preview.MATCH, "now": "outside_top"}],
            "at": 1797277994.4953778,
        },
    }


def test_exact_incident():
    s = sample()
    assert preview.status({"perf_input": s}) == s
    assert preview._hash([s["last_refused"]["new_sha"], [], [preview.MATCH]]) == "213faa2a5c29"
    assert preview._dated_sql().count("l.fetched") == 1


@pytest.mark.parametrize(
    "change",
    ["seed", "other", "count", "why", "absent", "clock", "switch", "matches", "carried", "sha", "not_stale"],
)
def test_blocks_other_loss(change):
    s = sample()
    r = s["last_refused"]
    if change == "seed":
        r["seed_n"] = 1
    if change == "other":
        r["in"][0]["matchid"] = 2401065
    if change == "count":
        r["in_n"] = 2
    if change == "why":
        r["in"][0]["now"] = "history"
    if change == "absent":
        r["in"] = []
    if change == "clock":
        r["at"] = 1
    if change == "switch":
        s["resume_switch"] = True
    if change == "matches":
        s["matches_in_n0"] += 1
    if change == "carried":
        s["carried"]["pre"] = [5]
    if change == "sha":
        r["old_sha"] = "wrong"
    if change == "not_stale":
        s["stale"] = False
    with pytest.raises(preview.Stop):
        preview.status(s)


def _small(monkeypatch):
    monkeypatch.setattr(preview, "PRE", 2)
    monkeypatch.setattr(preview, "LATE", 2)
    dt = datetime.fromtimestamp(1796412024, UTC)
    day = dt.date()
    rows = [(10, "in", day, dt), (preview.MATCH, "outside_top", day, dt), (11, "in", day, dt.replace(day=11))]
    base = preview._evaluation({1, 2}, [(10, "in"), (preview.MATCH, "in")])
    monkeypatch.setattr(preview, "BASE", base["sha"])
    return base, rows


def test_prior_membership_preserved_and_no_side_effects(monkeypatch):
    base, rows = _small(monkeypatch)
    s = sample()
    fresh = preview._evaluation({1, 2}, rows)
    assert preview._reconstruct(s, {1, 2}, rows) == base
    before = deepcopy((base, fresh, perf._IN))
    merged = preview.compare(base, fresh, {preview.MATCH: "outside_top"})
    assert merged["pre"] == base["pre"] and merged["late_in"] == {10, 11, preview.MATCH}
    assert merged["carried_in"] == {preview.MATCH} and not perf._shrunk(base, merged)
    assert before == (base, fresh, perf._IN)
    assert preview._reconstruct(s, {1, 2}, rows[1:]) is None


@pytest.mark.parametrize("why", ["no_snapshot", "history", "absent", "no_teams", "no_raw_page"])
def test_other_verdict_never_carried(monkeypatch, why):
    base, rows = _small(monkeypatch)
    with pytest.raises(preview.Stop):
        preview.compare(base, preview._evaluation({1, 2}, rows), {preview.MATCH: why})


def test_refuse_seed_reclassification_even_if_general_switch_would_carry(monkeypatch):
    base, rows = _small(monkeypatch)
    fresh = preview._evaluation({1}, rows)
    why = {preview.MATCH: "outside_top", 2: "history"}
    assert not perf._shrunk(base, perf._carry(base, fresh, why))
    with pytest.raises(preview.Stop):
        preview.compare(base, fresh, why)


class Fake:
    autocommit = True

    def __init__(self, rows):
        self.rows = rows
        self.log = []
        self.seeds = [(1,), (2,)]
        self.ranks = [
            ("2026-12-03", 8536, 148),
            ("2026-12-03", 12152, 198),
            ("2026-12-04", 8536, 146),
            ("2026-12-04", 12152, 201),
        ]
        self.maps = [
            (date(2026, 12, 4), num, t, other, a, b, 5, 5, 5, 0)
            for num in (1, 2)
            for t, other, a, b in ((8536, 12152, 13, 5 + num), (12152, 8536, 5 + num, 13))
        ]

    def get_transaction_status(self):
        return 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.log.append(sql)
        if sql == perf._PRE_SQL:
            self.data = self.seeds
        elif sql == preview._dated_sql():
            self.data = self.rows
        elif "SELECT date,teamid,rank" in sql:
            self.data = self.ranks
        elif sql == preview._TARGET_SQL:
            self.data = self.maps
        else:
            assert sql.startswith(("BEGIN TRANSACTION", "SET LOCAL", "ROLLBACK"))

    def fetchmany(self, n):
        return self.data[:n]


def test_bounded_read_only_no_cache(monkeypatch):
    _, rows = _small(monkeypatch)
    con = Fake(rows)
    monkeypatch.setattr(perf, "n0", lambda: pytest.fail("must not run live N0"))
    monkeypatch.setattr(perf.hltv_store, "save", lambda *a: pytest.fail("must not save cache"))
    original = deepcopy((rows, perf._IN))
    result = preview.inspect(con, sample())
    assert result["verified_digest_reconstructed"] and result["dropped"] == 0
    assert result["added"] == 1 and result["candidate_matches"] == 5 and result["carried"] == [preview.MATCH]
    assert con.log[0].endswith("REPEATABLE READ READ ONLY") and con.log[-1] == "ROLLBACK"
    assert "SET LOCAL lock_timeout = '200ms'" in con.log
    assert "SET LOCAL statement_timeout = '5s'" in con.log
    assert original == (rows, perf._IN)


@pytest.mark.parametrize(
    "issue",
    [
        "lost_seed",
        "wrong_clubs",
        "partial",
        "score",
        "rank",
        "wrong_date",
        "duplicate",
        "timeout",
        "no_snapshot",
        "unsafe",
    ],
)
def test_every_failure_rolls_back(monkeypatch, issue):
    _, rows = _small(monkeypatch)
    con = Fake(rows)
    if issue == "lost_seed":
        con.seeds.pop()
    if issue == "wrong_clubs":
        con.maps[0] = (date(2026, 12, 4), 1, 1, 2, 13, 6, 5, 5, 5, 0)
    if issue == "partial":
        con.maps.pop()
    if issue == "score":
        con.maps[0] = (date(2026, 12, 4), 1, 8536, 12152, 12, 6, 5, 5, 5, 0)
    if issue == "rank":
        con.ranks.pop()
    if issue == "wrong_date":
        con.maps[0] = (date(2026, 12, 3), *con.maps[0][1:])
    if issue == "duplicate":
        con.rows.append(con.rows[0])
    if issue == "unsafe":
        con.autocommit = False
    if issue == "no_snapshot":
        con.rows[1] = (preview.MATCH, "no_snapshot", *con.rows[1][2:])
    clock = iter([0, 15 if issue == "timeout" else 0, 0, 0, 0])
    with pytest.raises(preview.Stop):
        preview.inspect(con, sample(), clock=lambda: next(clock))
    assert not con.log if issue == "unsafe" else con.log[-1] == "ROLLBACK"


def test_new_snapshot_without_reconstruction_cannot_impersonate_old(monkeypatch):
    _, rows = _small(monkeypatch)
    rows[0] = (*rows[0][:3], rows[-1][-1])
    s = sample()
    r = preview.inspect(Fake(rows), s)
    assert r["state"] == "blocked" and "candidate_sha" not in r
    s["last_refused"]["new_sha"] = r["db_sha"]
    r = preview.inspect(Fake(rows), s)
    assert r["state"] == "membership_preview_only" and r["exact_refusal_replayed"]
    assert r["candidate_matches"] == 5 and not r["verified_digest_reconstructed"]


def test_coverage_excludes_duplicate_and_missing():
    rows = [
        {"team": t, "opp": other, "own": a, "opp_score": b, "k": 9, "hs": 3, "player": i + t}
        for t, other, a, b in ((8536, 12152, 13, 6), (12152, 8536, 6, 13))
        for i in range(5)
    ]
    assert archives._map(rows) == {8536: (13, 6), 12152: (6, 13)}
    rows[-1]["player"] = rows[-2]["player"]
    assert archives._map(rows) is None and archives._map(rows[:-1]) is None
