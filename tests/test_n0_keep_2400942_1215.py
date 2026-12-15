"""Opt-in N0 branch under a temporary data root, no real database or process setting."""

import json
import sqlite3
from copy import deepcopy
from datetime import datetime

import pytest

import hltv
import hltv_store
import perf_live as live
import perf_n0_2400942 as incident


def _empty():
    return {
        "val": None,
        "next": 0.0,
        "loading": False,
        "error": None,
        "loaded_at": None,
        "stale_since": None,
        "refused": None,
    }


def _evaluation(inside, sha="raw", seeds=(1, 2), why=None):
    inside = frozenset(inside)
    reason = why if why is not None else {incident.MATCH: "outside_top"}
    return {
        "pre": frozenset(seeds),
        "late_in": inside,
        "sha": sha,
        "counts": {"in": len(inside)},
        "rule": live.INPUT_RULE,
        "snapshots": [],
        "snapshots_used": [],
        "_why": reason,
        "_incident_proof": incident._proof(),
    }


@pytest.fixture
def branch(monkeypatch, tmp_path):
    monkeypatch.setattr(hltv_store, "DB_PATH", tmp_path / "hltv_store.db")
    monkeypatch.setattr(incident, "ACTIVE", True)
    monkeypatch.setattr(live, "_IN", _empty())
    monkeypatch.delenv("CS2_N0_RESUME_1210", raising=False)
    root = _evaluation({10, incident.MATCH}, incident.BASE, why={})
    root.pop("_why")
    root.pop("_incident_proof")
    root["verified_at"] = incident.VERIFIED_AT
    monkeypatch.setattr(incident, "BASE_IDS", incident.members(root))
    monkeypatch.setattr(hltv_store, "load", lambda *a, **k: (0, root))
    monkeypatch.setattr(hltv_store, "save", lambda *a, **k: pytest.fail("active branch touched standard store"))
    queue = []
    monkeypatch.setattr(live, "_load_n0", lambda: deepcopy(queue.pop(0)))
    return root, queue


def _refresh():
    live._IN["next"] = 0
    return live.n0()


def test_carry_survives_refresh_additions_restart_and_rollback(branch, monkeypatch):
    root, queue = branch
    before = deepcopy(root)
    queue.extend([_evaluation({10, 11}, "a7a653fc923b"), _evaluation({10, 11, 12}, "other")])
    monkeypatch.setattr(live, "_carry", lambda *_: pytest.fail("broad carry must never run"))
    first = _refresh()
    assert first["sha"] == "6a530c9b5bda" and first["carried_in"] == {incident.MATCH}
    key = live.player_key("X", "T", "2025-10-01")
    assert incident.CASE in live.input_revision() and live.input_status()["named_2400942"]["enabled"]
    second = _refresh()
    assert second["late_in"] == {10, 11, 12, incident.MATCH} and second["sha"] != first["sha"]
    assert key != live.player_key("X", "T", "2025-10-01")
    assert hltv_store.loose(key) != hltv_store.loose(live.player_key("X", "T", "2025-10-01"))
    assert not live.input_status()["stale"] and root == before
    frozen, active = incident.read_branch()
    assert frozen == before and active == second
    monkeypatch.setattr(live, "_IN", _empty())
    monkeypatch.setattr(hltv_store, "load", lambda *a, **k: None)
    queue.append(_evaluation({10, 11, 12, 13}, "third"))
    assert _refresh()["late_in"] == {10, 11, 12, 13, incident.MATCH}
    with sqlite3.connect(incident._path()) as con:
        audit = con.execute("SELECT receipt,checksum FROM audit ORDER BY id").fetchall()
    assert len(audit) == 3
    prev = incident.BASE_IDS
    for idx, (body, sha) in enumerate(audit):
        obj = json.loads(body)
        assert sha == incident.digest(obj) and obj["previous"] == prev and obj["additions"] == [idx + 11]
        prev = sha
    # Restart in original mode, even if the ordinary cache was pruned.
    monkeypatch.setattr(live, "_IN", _empty())
    monkeypatch.setattr(incident, "ACTIVE", False)
    saved = []
    monkeypatch.setattr(hltv_store, "save", lambda k, v: saved.append((k, v)))
    queue.append(_evaluation({10, 11, 12, 13}, "third"))
    assert _refresh() == before and live.input_status()["stale"]
    assert live.input_status()["evaluated_at"] == incident.VERIFIED_AT
    assert saved == [(live.STORE_KEY, before)]
    assert incident.CASE not in live.player_key("X", "T", "2025-10-01")
    assert incident.read_branch()[1]["late_in"] == {10, 11, 12, 13, incident.MATCH}


@pytest.mark.parametrize(
    "case",
    [
        "history",
        "no_snapshot",
        "no_teams",
        "no_raw_page",
        "absent",
        "other_loss",
        "seed_disappears",
        "seed_moves",
        "missing_proof",
        "different_proof",
        "broad",
        "unwritable",
    ],
)
def test_unreviewed_change_keeps_last_good_and_clock(branch, monkeypatch, case):
    root, queue = branch
    queue.append(_evaluation({10, 11}, "a"))
    last = _refresh()
    assert last["incident"] == incident.CASE
    fresh = _evaluation({10, 11, 12}, "b")
    if case in ("history", "no_snapshot", "no_teams", "no_raw_page"):
        fresh["_why"][incident.MATCH] = case
    if case == "absent":
        fresh["_why"].clear()
    if case == "other_loss":
        fresh["late_in"] = frozenset({10, 12})
        fresh["_why"][11] = "outside_top"
    if case in ("seed_disappears", "seed_moves"):
        fresh["pre"] = frozenset({1})
        if case == "seed_moves":
            fresh["late_in"] |= {2}
    if case == "missing_proof":
        fresh.pop("_incident_proof")
    if case == "different_proof":
        fresh["_incident_proof"] = "wrong"
    if case == "broad":
        monkeypatch.setenv("CS2_N0_RESUME_1210", "1")
    if case == "unwritable":

        def fail(*args):
            raise sqlite3.OperationalError("test")

        monkeypatch.setattr(incident, "commit", fail)
    queue.append(fresh)
    assert _refresh() == last and live.input_status()["stale"]
    assert live.input_status()["evaluated_at"] == last["verified_at"]
    assert incident.read_branch() == (root, last)


@pytest.mark.parametrize("case", ["sha", "population", "clock", "no_baseline", "other_rule"])
def test_only_exact_baseline_may_start(branch, monkeypatch, case):
    root, queue = branch
    queue.append(_evaluation({10, 11}, "c"))
    if case == "sha":
        root["sha"] = "other"
    if case == "clock":
        root["verified_at"] += 1
    if case == "population":
        root["late_in"] = frozenset({11, incident.MATCH})
    if case == "no_baseline":
        monkeypatch.setattr(hltv_store, "load", lambda *a, **k: None)
    if case == "other_rule":
        root["rule"] = "other"
    with pytest.raises(hltv.Unavailable):
        _refresh()
    assert live._IN["loading"] is False and incident.read_branch() is None


def test_recovery_into_native_in_and_cas_rejects_stale_writer(branch):
    root, queue = branch
    queue.extend([_evaluation({10, 11}, "a"), _evaluation({10, 11, 12, incident.MATCH}, "b", why={})])
    v1 = _refresh()
    v2 = _refresh()
    assert not v2.get("carried_in") and v2["sha"] == "b" and not live.input_status()["stale"]
    with pytest.raises(incident.Refusal):
        incident.commit(root, v1, v1)
    assert incident.read_branch()[1] == v2


def test_bad_disk_cannot_silently_rebootstrap(branch, monkeypatch):
    _, queue = branch
    queue.append(_evaluation({10, 11}, "a"))
    _refresh()
    with sqlite3.connect(incident._path()) as con:
        con.execute("UPDATE state SET checksum='changed' WHERE name='active'")
    monkeypatch.setattr(live, "_IN", _empty())
    queue.append(_evaluation({10, 12}, "b"))
    with pytest.raises(hltv.Unavailable):
        _refresh()
    assert len(queue) == 1


def test_consistent_revision_during_projection(branch):
    _, queue = branch
    queue.extend([_evaluation({10, 11}, "a"), _evaluation({10, 11, 12}, "b")])
    with incident.pin(live.n0):
        key = live.opponent_key("ABC", "2025-10-01")
        old = live.input_revision()
        assert _refresh()["late_in"] == {10, 11, incident.MATCH}
        assert live.opponent_key("ABC", "2025-10-01") == key and live.input_revision() == old
    assert live.opponent_key("ABC", "2025-10-01") != key and live.input_revision() != old


class Source:
    def __init__(self):
        self.log = []
        self.retained = datetime.fromisoformat(incident.RETAINED)
        self.ranks = [(day, t, rank) for (day, t), rank in incident.RANKS.items()]
        self.rows = [
            (incident.DAY, m, t, opp, a, b, t * 10 + i, 17)
            for (m, t), (opp, a, b) in incident.SCORES.items()
            for i in range(5)
        ]

    def execute(self, sql, args=None):
        self.log.append(sql)
        if sql == incident._MAPS:
            self.data = self.rows
        elif "FROM team_rankings" in sql:
            self.data = self.ranks
        elif "FROM raw_pages" in sql:
            self.data = [(self.retained,)]
        else:
            assert sql.startswith(("BEGIN TRANSACTION", "SET LOCAL", "ROLLBACK"))

    def fetchone(self):
        return self.data[0]

    def fetchall(self):
        return self.data


@pytest.mark.parametrize(
    "case", ["valid", "date", "rank", "fetch", "duplicate", "score", "wrong_day", "missing", "same_player"]
)
def test_independent_proof_and_bounded_transaction(monkeypatch, case):
    monkeypatch.setattr(incident, "ACTIVE", True)
    q = Source()
    verdict = [(incident.MATCH, "outside_top", incident.DAY)]
    if case == "date":
        verdict = [(incident.MATCH, "outside_top", "2026-12-05")]
    if case == "rank":
        q.ranks[-1] = (*q.ranks[-1][:2], 220)
    if case == "fetch":
        q.retained = q.retained.replace(day=5)
    if case == "duplicate":
        q.rows[0] = q.rows[1]
    if case == "score":
        q.rows[0] = (*q.rows[0][:4], 15, *q.rows[0][5:])
    if case == "wrong_day":
        q.rows[0] = ("2026-12-05", *q.rows[0][1:])
    if case == "missing":
        q.rows.pop()
    if case == "same_player":
        q.rows[0] = (*q.rows[0][:6], q.rows[5][6], 14)

    def run():
        with incident.snapshot(q):
            return incident.evidence(q, verdict)

    if case == "valid":
        assert run() == incident._proof()
    elif case == "date":
        assert run() is None
    else:
        with pytest.raises(incident.Refusal):
            run()
    assert "REPEATABLE READ READ ONLY" in q.log[0] and q.log[-1] == "ROLLBACK"
    assert "SET LOCAL lock_timeout = '200ms'" in q.log


@pytest.mark.parametrize("mode", ["host", "cli", "unknown", "wrong", "broad", "disabled", "restart"])
def test_only_reviewed_web_disk_enables_repair(branch, monkeypatch, mode):
    import os

    root, queue = branch
    monkeypatch.setattr(incident, "ACTIVE", False)
    monkeypatch.setenv(incident.SWITCH, "0")
    monkeypatch.delenv(incident.SWITCH)
    monkeypatch.setenv("RENDER", "false" if mode == "cli" else "true")
    if mode == "broad":
        monkeypatch.setenv("CS2_N0_RESUME_1210", "1")
    if mode == "disabled":
        monkeypatch.setenv(incident.SWITCH, "0")
    if mode == "wrong":
        root["sha"] = "different"
    if mode == "restart":
        monkeypatch.setattr(incident, "ACTIVE", True)
        queue.append(_evaluation({10, 11}, "c"))
        _refresh()
        monkeypatch.setattr(incident, "ACTIVE", False)
    if mode in ("unknown", "restart"):
        monkeypatch.setattr(hltv_store, "load", lambda *a, **k: None)
    incident.start_render()
    assert incident.ACTIVE == (mode in ("host", "restart"))
    assert (os.environ.get(incident.SWITCH) == "1") == incident.ACTIVE


def test_enablement_changes_model_version():
    import picklog

    assert picklog._model_version({incident.SWITCH: "1"}) != picklog._model_version({incident.SWITCH: "0"})


def test_same_snapshot_readonly_check_matches_runtime(branch, monkeypatch):
    from scripts import cs2_n0_preview as preview

    base, _ = branch
    first = datetime.fromisoformat(incident.RETAINED)
    later = first.replace(day=12)
    rows = [
        (10, "in", first.date(), first),
        (incident.MATCH, "outside_top", first.date(), first),
        (11, "in", later.date(), later),
    ]
    native = preview._evaluation({1, 2}, [(10, "in"), (incident.MATCH, "in")])
    fresh = preview._evaluation({1, 2}, rows)
    monkeypatch.setattr(preview, "PRE", 2)
    monkeypatch.setattr(preview, "LATE", 2)
    monkeypatch.setattr(preview, "BASE", native["sha"])
    monkeypatch.setattr(incident, "BASE", native["sha"])
    monkeypatch.setattr(
        preview,
        "status",
        lambda _: {"evaluated_at": base["verified_at"], "last_refused": {"new_sha": fresh["sha"]}},
    )

    class Readonly(Source):
        autocommit = True

        def cursor(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_transaction_status(self):
            return 0

        def fetchmany(self, n):
            return self.data[:n]

        def execute(self, sql, args=None):
            if sql == live._PRE_SQL:
                self.data = [(1,), (2,)]
            elif sql == preview._dated_sql():
                self.data = rows
            elif sql == preview._TARGET_SQL:
                self.data = [
                    (incident.DAY, m, t, opp, a, b, 5, 5, 5, 0)
                    for (m, t), (opp, a, b) in incident.SCORES.items()
                ]
            else:
                return super().execute(sql, args)
            self.log.append(sql)

    con = Readonly()
    receipt = preview.inspect_runtime(con, {})
    assert receipt["runtime_proof"]["decision"] == incident._proof()
    assert receipt["runtime_proof"]["writes"] is False
    assert receipt["candidate_matches"] == 5 and receipt["dropped"] == 0
    assert not incident._path().exists() and con.log[-1] == "ROLLBACK"
    assert incident._MAPS in con.log
