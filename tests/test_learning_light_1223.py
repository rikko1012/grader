"""Dec 23, 2026: the learning child read whole tables into memory (504 MB beside a full web process). It reads what it needs now;
SCOUT_LEARN_LIGHT=0 is the old reading. Every table of the learning store must come out the same, and a cycle with nothing new must
leave the same store a full cycle would."""
import json
import random
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import learning
from test_learning import T0, World, cycle, iso, mk_pf, truth_actual, write_picklog

LEAD = learning.EVAL_LEAD_MIN


def world(seed=5, n=30):
    """Ties at one second, several lines, sources and line types, a forecast exactly at the cut-off and after it, rows without a time,
    a start, a line or a pick, units under two slugs, void / open / held / corrected units."""
    rnd, w = random.Random(seed), World()
    for m in range(n):
        start = T0 + timedelta(hours=3 * m + 1)
        for k in range(3):
            pf = mk_pf(rnd, "kills", start)
            base = None
            for j, (book, lt) in enumerate([("underdog", "standard"), ("prizepicks", "standard"), ("prizepicks", "goblin")][:1 + rnd.randrange(3)]):
                times = sorted(rnd.sample([-300, -180, -180, -90, -LEAD - 1, -LEAD, -LEAD + 1, -5], 4))
                pid = w.line(f"p{m}_{k}", f"m-{m}" if j < 2 else f"hltv-{9000 + m}", start, pf, times=times, book=book, line_type=lt,
                             line=None if base is None else base + j, prop="kills", test=2 if rnd.random() < .8 else 0,
                             gi_extra={"identity": "unresolved"} if rnd.random() < .15 else {"outage": True} if rnd.random() < .1 else None)
                p = w.picks[pid - 1]
                base = base or p["line"]
                what = rnd.random()
                if what < .7:
                    w.settle(pid, truth_actual(rnd, pf, "kills", base), at=start + timedelta(hours=3))
                elif what < .8:
                    w.void(pid)
                elif what < .87:
                    p["result"] = json.dumps({"rule_pending": {"rule": "forfeit_in_scope", "platform": book, "status": "pending"}})
    for f in w.fc:
        r = rnd.random()
        if r < .03:
            f["logged_at"] = None
        elif r < .05:
            f["match_start"] = None
        elif r < .07:
            f["line"] = None
        elif r < .09:
            f["inputs"] = None
    return w


def tables(db):
    con = sqlite3.connect(db)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY 1")]
        return {t: con.execute(f"SELECT rowid, * FROM {t} ORDER BY rowid").fetchall() for t in names}
    finally:
        con.close()


def same(a, b):
    a, b = tables(a), tables(b)
    assert a.keys() == b.keys()
    for t in a:
        assert a[t] == b[t], t
    return a


@pytest.fixture(autouse=True)
def small(monkeypatch):
    monkeypatch.setattr(learning, "BOOT_B", 40)
    monkeypatch.setitem(learning.FAULTS, "audit_max", 10 ** 6)
    monkeypatch.setitem(learning.FAULTS, "identity_share", 2.0)
    learning.STATE["dashboard"] = None


@pytest.mark.parametrize("seed", [5, 6, 7])
def test_the_whole_store_is_the_same_as_with_everything_in_memory(tmp_path, monkeypatch, seed):
    full = world(seed)
    settled = [dict(p) for p in full.picks]
    dbs = {}
    for how in ("0", "1"):
        monkeypatch.setenv("SCOUT_LEARN_LIGHT", how)
        db = dbs[how] = str(tmp_path / f"l{how}" / "learning.db")
        w = World()
        w.fc = full.fc
        cycle(w, db, T0)                                   # the challengers are frozen before the first forecast
        w.picks = [dict(p, status="open", actual=None, hit=None, result=None, settled_at=None) for p in settled]
        cycle(w, db, T0 + timedelta(hours=20))
        w.picks = [dict(p) for p in settled]
        cycle(w, db, T0 + timedelta(hours=45))
        done = next(p for p in w.picks if p["status"] == "settled")          # a later correction
        done["actual"] += 3
        cycle(w, db, T0 + timedelta(days=9))
    got = same(dbs["0"], dbs["1"])
    assert len(got["ledger"]) > 40 and len(got["shadow"]) > 300 and len({r[1] for r in got["shadow"]}) >= 6


def test_ties_are_decided_as_before(tmp_path, monkeypatch):
    """Same second: a standard line before a goblin, the board before a member line, then the first logged."""
    con = learning.connect(str(tmp_path / "l.db"))
    rnd, w = random.Random(1), World()
    start = T0 + timedelta(days=1)
    pf = mk_pf(rnd, "kills", start)
    ids = [w.line("a", "m", start, pf, times=(-60, -60, -LEAD), line_type=lt, test=t) for lt, t in
           (("goblin", 2), ("standard", 0), ("standard", 2), ("standard", 2))]
    for i in ids:
        w.settle(i, 20)
    learning.tag_matches(w.picks)
    learning._copy_forecasts(con, w.picks, w.fc, T0)
    seen = []
    for how in ("0", "1"):
        monkeypatch.setenv("SCOUT_LEARN_LIGHT", how)
        con.execute("DELETE FROM ledger")
        assert learning._ingest(con, w.picks, start + timedelta(hours=5), {}, set())["added"] == 1
        r = con.execute("SELECT * FROM ledger").fetchone()
        seen.append((r["forecast_id"], r["fingerprint"], r["lines"]))
    con.close()
    assert seen[0] == seen[1] and seen[0][0] == 9            # the first board line's forecast exactly at the cut-off


def test_the_scan_never_reads_the_forecast_table(tmp_path):
    con = learning.connect(str(tmp_path / "l.db"))
    plan = " ".join(r[3] for r in con.execute(
        "EXPLAIN QUERY PLAN SELECT f.forecast_id FROM forecast_copy f INDEXED BY fc_logged WHERE f.logged_at > ? AND NOT EXISTS (SELECT 1 "
        "FROM shadow s WHERE s.challenger_id = ? AND s.forecast_id = f.forecast_id)", ("a", "b")))
    assert "COVERING INDEX fc_logged" in plan and "SCAN f" not in plan
    con.close()


def test_memory_does_not_grow_with_the_store(tmp_path, monkeypatch):
    """5,000 forecasts of 20 KB: reading them one unit at a time holds a small part of what the old reading held."""
    import tracemalloc
    monkeypatch.setitem(learning.FAULTS, "identity_share", .25)
    con = learning.connect(str(tmp_path / "l.db"))
    feat = json.dumps({"identity": "unresolved", "x": "y" * 20000})
    at = iso(T0 - timedelta(hours=1))
    con.executemany("INSERT INTO forecast_copy (forecast_id, pick_id, logged_at, line, features) VALUES (?,?,?,?,?)",
                    ((i, i // 5, at, 20.5, feat) for i in range(1, 5001)))
    con.commit()
    tracemalloc.start()
    fl = learning.faults(con, [], [], T0)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    con.close()
    assert [f["code"] for f in fl] == ["identity_spike"] and "(5000)" in fl[0]["message"] and peak < 5e6      # 100 MB before


# ------------------------------------------------------------------------------------------ nothing new = a short cycle
class Live:
    """run_cycle on a pick log file, as the child runs it."""

    def __init__(self, tmp_path, w):
        self.db, self.log, self.w = str(tmp_path / "learning.db"), tmp_path / "picks.db", w
        self.save()

    def save(self):
        self.log.unlink(missing_ok=True)
        write_picklog(self.w, str(self.log))

    def run(self, now):
        none = str(self.log.parent / "none.jsonl")
        return learning.run_cycle(now=now, db=self.db, picks_path=str(self.log), batches_path=none, corrections_path=none)


@pytest.fixture
def live(tmp_path, monkeypatch):
    w = World()
    full = world(9, 12)
    w.picks, w.fc = [p for p in full.picks if p["status"] != "open"], full.fc
    keep = {p["id"] for p in w.picks}
    w.fc = [dict(f, inputs=f["inputs"] or {}) for f in full.fc if f["pick_id"] in keep]
    calls = []
    real = learning._ingest
    monkeypatch.setattr(learning, "_ingest", lambda *a, **k: calls.append(1) or real(*a, **k))
    out = Live(tmp_path, w)
    out.heavy = calls
    return out


NOW = T0 + timedelta(days=5)


def test_a_cycle_with_nothing_new_is_short_and_leaves_the_same_store(live, monkeypatch):
    live.run(NOW)
    before = tables(live.db)
    log = live.run(NOW + timedelta(minutes=15))
    assert len(live.heavy) == 1 and log["unchanged_since"] == iso(NOW) and log["ingest"]["added"] == 0
    after = tables(live.db)
    assert {t: v for t, v in before.items() if t != "meta"} == {t: v for t, v in after.items() if t != "meta"}
    changed = {k for (_, k, v), (_, k2, v2) in zip(before["meta"], after["meta"]) if v != v2}
    assert changed <= {"last_cycle", "dashboard"}
    con = learning.connect(live.db)
    short, _ = learning._meta(con, "dashboard"), con.close()
    monkeypatch.setenv("SCOUT_LEARN_SKIP", "0")
    live.run(NOW + timedelta(minutes=15))                       # the same moment with every step
    con = learning.connect(live.db)
    full, _ = learning._meta(con, "dashboard"), con.close()
    for d in (short, full):
        d["status"].pop("last_cycle")
        d.pop("scorecard_at", None)
    for k in full:
        if k != "training":                                     # its list of runs has one more entry
            assert short[k] == full[k], k
    assert len(live.heavy) == 2


def test_everything_that_matters_brings_the_full_cycle(live):
    t = [NOW]

    def run():
        t[0] += timedelta(minutes=15)
        n = len(live.heavy)
        live.run(t[0])
        return len(live.heavy) > n
    assert run() and not run()
    done = next(p for p in live.w.picks if p["status"] == "settled")
    done["actual"] += 1                                         # a corrected total
    live.save()
    assert run() and not run()
    pf = mk_pf(random.Random(3), "kills", t[0])
    pid = max(p["id"] for p in live.w.picks) + 1
    row = dict(live.w.picks[0], id=pid, player="new", slug="new", status="open", actual=None, hit=None, result=None, settled_at=None,
               match_slug="m-new", match_start=iso(t[0] + timedelta(hours=5)))
    live.w.picks.append(row)
    fid = max(f["id"] for f in live.w.fc) + 1
    live.w.fc.append(dict(live.w.fc[0], id=fid, pick_id=pid, logged_at=iso(t[0]), match_start=row["match_start"], inputs={"perf": pf}))
    live.save()
    assert not run()                                            # an open line with its forecast: copied, no result to learn from yet
    con = learning.connect(live.db)
    assert con.execute("SELECT MAX(forecast_id) FROM forecast_copy").fetchone()[0] == fid
    assert learning._meta(con, "dashboard")["matches"]["forecasts_copied"] == len(live.w.fc)
    con.close()
    row.update(status="settled", actual=25, hit=1, settled_at=iso(t[0]))
    live.save()
    assert run() and not run()                                  # it settled
    live.w.fc.append(dict(live.w.fc[0], id=fid + 1, logged_at=iso(t[0])))
    live.save()
    assert run() and not run()                                  # a late forecast of a settled unit
    con = learning.connect(live.db)
    con.execute("INSERT INTO acks (item, reason) VALUES ('pick:1', 'x')")
    con.commit()
    con.close()
    assert run() and not run()                                  # an owner's acknowledgement
    t[0] += timedelta(seconds=learning.FULL_EVERY_S)
    assert run() and not run()                                  # and at least every six hours


def test_a_cycle_that_ended_early_is_done_in_full_next_time(live, monkeypatch):
    live.run(NOW)
    live.w.picks[0]["actual"] = (live.w.picks[0]["actual"] or 0) + 2
    live.save()
    real = learning.build_dashboard
    monkeypatch.setattr(learning, "build_dashboard", lambda *a: 1 / 0)             # stopped in the middle
    with pytest.raises(ZeroDivisionError):
        live.run(NOW + timedelta(minutes=15))
    monkeypatch.setattr(learning, "build_dashboard", real)
    assert "unchanged_since" not in live.run(NOW + timedelta(minutes=30)) and len(live.heavy) == 3


def test_live_tables_are_renewed_before_anything_heavy(live, monkeypatch):
    """cm-2 tables grade live kills: a learning cycle that has to end early must not leave them old."""
    order = []
    monkeypatch.setattr(learning, "_refresh_cm", lambda log: order.append("cm"))
    real = learning.read_picklog
    monkeypatch.setattr(learning, "read_picklog", lambda *a: order.append("picks") or real(*a))
    live.run(NOW)
    live.run(NOW + timedelta(minutes=15))
    assert order[0] == "cm" and order.count("cm") == 2


def batches_of(w):
    a, b = [p for p in w.picks if p["status"] == "settled"][:2]
    legs = [{"player": p["player"], "nick": p["player"], "prop": p["prop"], "scope": p.get("scope", "12"), "match_slug": p["match_slug"],
             "line": p["line"], "side": "More", "p": .6} for p in (a, b)]
    return [{"batch_id": "B1", "created_at": iso(T0), "slips": [{"kind": "diversified", "n": 2, "legs": legs}]}]


@pytest.mark.parametrize("paused", [False, True])
def test_slip_legs_are_recorded_as_before_also_while_learning_is_paused(tmp_path, monkeypatch, paused):
    """The slip step now runs before the picks are let go: the same legs, the same card, once."""
    w = world(5, 12)
    w.batches = batches_of(w)
    db = str(tmp_path / "learning.db")
    if paused:
        monkeypatch.setattr(learning, "faults", lambda *a: [{"code": "test", "detail": "x"}])
    first = cycle(w, db, NOW)
    again = cycle(w, db, NOW + timedelta(minutes=15))
    con = learning.connect(db)
    rows = [dict(r) for r in con.execute("SELECT * FROM slip_legs")]
    n = len(rows)
    assert n and first["slip_legs_added"] == n and again["slip_legs_added"] == 0
    assert learning._meta(con, "slips")["kinds"][0]["kind"] == "diversified"
    assert bool(learning._meta(con, "paused")) == paused and ("ingest" in first) != paused
    con.close()


def test_the_picks_are_gone_before_the_scorecards_and_the_ledger_is_read_once(live, monkeypatch):
    import gc
    import weakref

    class Picks(list):
        pass
    refs, seen, reads = [], [], []
    real_read, real_card, real_rows, real_review = learning.read_picklog, learning.scorecard, learning.latest_rows, learning.review_step

    def read(*a, **k):
        picks, fr = real_read(*a, **k)
        picks = Picks(picks)
        refs.append(weakref.ref(picks))
        return picks, fr

    def card(*a, **k):
        gc.collect()
        seen.append([r() is None for r in refs])
        return real_card(*a, **k)

    def review(*a, **k):
        n = len(reads)
        out = real_review(*a, **k)
        reads.append(("review", len(reads) - n))
        return out
    monkeypatch.setattr(learning, "read_picklog", read)
    monkeypatch.setattr(learning, "scorecard", card)
    monkeypatch.setattr(learning, "latest_rows", lambda *a, **k: reads.append("rows") or real_rows(*a, **k))
    monkeypatch.setattr(learning, "review_step", review)
    live.run(NOW)
    assert seen and all(seen[0])
    assert ("review", 1) in reads                              # one read for all challengers, not one each
