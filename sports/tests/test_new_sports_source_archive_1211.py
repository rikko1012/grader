"""ns-src-archive-1 (sports/new_sports/source_archive.py): lossless archive of the new-seven SOURCE stores.

Exactness: every live reader (store.history, forecast.population_rows, settle.event_rows, facts.as_of, store.append's and
facts.append's previous-version lookups, import_history's revision checks, the upload cursor check) returns byte-identical
results on an archived store and on an untouched copy, before and after rotation, at version boundaries +-1 s.
Crash safety (receipt_archive primitives): a real process kill at every step, EIO / ENOSPC at every fsync point, two
processes, a nested rotate, a corrupt segment, the disk reserve. Rowid cursors keep working (never VACUUMed).
"""
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest

from scripts import upload_sport_history
from sports.new_sports import facts, forecast as fc, import_history, receipt_archive as ra, settle, source_archive as sa
from sports.new_sports import store
from sports.tests import source_archive_fixtures as fx

REPO = Path(__file__).resolve().parents[2]
SPORT = fx.SPORT
NOW = fx.NOW


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    d = tmp_path_factory.mktemp("src") / SPORT
    fx.build_history(d / "history.db")
    fx.build_pregame(d)
    return d


def fresh(prepared, tmp_path):
    d = tmp_path / "w" / SPORT
    shutil.copytree(prepared, d)
    return d


def H(d):
    return d / "history.db"


def instants(d):
    """Every distinct observed / imported_at boundary +-1 s of a sample, plus fixed instants (strings, UTC)."""
    with closing(sqlite3.connect(H(d))) as c:
        obs = [r[0] for r in c.execute("SELECT observed FROM observations WHERE rowid % 37 = 0")]
        imp = [r[0] for r in c.execute("SELECT imported_at FROM import_availability WHERE imported_at NOT LIKE '9999%'"
                                       " AND rowid % 5 = 0")]
    out = set()
    for v in obs + imp:
        t = ra._instant(v)
        out |= {fx.iso(t - timedelta(seconds=1)), fx.iso(t), fx.iso(t + timedelta(seconds=1))}
    out |= {fx.iso(NOW - timedelta(days=k)) for k in (0, 1, 29, 31, 200, 429, 431, 500, 700, 900, 1100)}
    return sorted(out)


def keys(d):
    with closing(sqlite3.connect(H(d))) as c:
        players = [r[0] for r in c.execute("SELECT DISTINCT player FROM observations ORDER BY player")]
        groups = c.execute("SELECT DISTINCT sport,player,event,scope FROM observations ORDER BY 1,2,3,4").fetchall()
        events = [r[0] for r in c.execute("SELECT DISTINCT event FROM observations ORDER BY event")]
        revs = [r[0] for r in c.execute("SELECT revision FROM observations ORDER BY rowid")]
    with closing(sqlite3.connect(d / "pregame.db")) as c:
        objects = c.execute("SELECT DISTINCT sport,kind,object_id FROM facts ORDER BY 1,2,3").fetchall()
        fact_times = {}
        for sp, kind, oid, k in c.execute("SELECT sport,kind,object_id,known_at FROM facts"):
            fact_times.setdefault((sp, kind, oid), set()).add(k)
    return {"players": players, "groups": groups, "events": events, "revs": revs, "objects": objects,
            "fact_times": fact_times, "instants": instants(d)}


def battery(d, ks, full=False, light=False):
    """sha256 of every reader's canonical JSON output, keyed by call (byte comparison, bounded memory). light: a sample
    of every reader (crash tests; their lossless check is the full row multiset)."""
    out = {}
    if light:
        ks = {**ks, "players": ks["players"][:: 6], "groups": ks["groups"][:: 10], "revs": ks["revs"][:: 10],
              "objects": ks["objects"][:: 6], "events": ks["events"][:: 4]}

    def put(k, v):
        out[k] = hashlib.sha256(json.dumps(v, separators=(",", ":")).encode()).hexdigest()
    ins = ks["instants"]
    few = ins[:: max(1, len(ins) // (60 if full else 12))]
    for p in ks["players"]:
        put(f"history|{p}|none|500", store.history(H(d), SPORT, p, 500))
        put(f"history|{p}|none|37", store.history(H(d), SPORT, p, 37))
        for t in (few if p.endswith("big") else few[::4]):
            put(f"history|{p}|{t}|500", store.history(H(d), SPORT, p, 500, as_of=t))
    for t in few[:: (2 if full else 3)]:
        for mode in fc.MODES:
            put(f"population|{mode}|{t}", fc.population_rows(H(d), SPORT, t, mode=mode))
    for e in ks["events"][:: (5 if full else 25)]:
        for t in few[::6]:
            put(f"event|{e}|{t}", settle.event_rows(H(d), SPORT, e, t))
    fixed = [fx.iso(NOW - timedelta(days=k)) for k in (0, 29, 31, 399, 401, 1200)]
    for o in ks["objects"]:
        for t in sorted(ks["fact_times"][tuple(o)]) + fixed:
            tt = ra._instant(t)
            for x in (tt - timedelta(seconds=1), tt, tt + timedelta(seconds=1)):
                put(f"fact|{o}|{fx.iso(x)}", facts.as_of(d, o[0], o[1], o[2], fx.iso(x)))
    with closing(ra._ro(H(d))) as con:
        con.execute("BEGIN")
        prev, revs = sa.Previous(con, H(d)), sa.Revisions(con, H(d))
        for g in ks["groups"]:
            put(f"previous|{g}", prev(g))
        for r in ks["revs"]:
            put(f"revision|{r}", revs(r))
        put("revision|missing", revs("0" * 64))
        prev.close()
        revs.close()
        con.rollback()
    with closing(ra._ro(d / "pregame.db")) as con:
        con.execute("BEGIN")
        fp = sa.FactPrevious(con, d)
        for o in ks["objects"]:
            put(f"fact_previous|{o}", fp(o))
        fp.close()
        con.rollback()
    return out


def drain(d, store_name, **kw):
    n = 0
    while True:
        r = sa.rotate(d, store_name, now=NOW, **kw)
        if r["status"] != "archived":
            return n, r
        n += 1


def multiset(d, store_name):
    """{table: sorted per-row hashes} over live + segments, via restore()."""
    target = d.parent / f"restore-{store_name}-{os.getpid()}.db"
    target.unlink(missing_ok=True)
    sa.restore(d, store_name, target)
    with closing(sqlite3.connect(target)) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        out = {t: sorted(ra.row_hash(r) for r in c.execute(f"SELECT rowid,* FROM {t}"))
               for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    target.unlink()
    return out


def originals(d, store_name):
    spec = sa.STORES[store_name]
    with closing(sqlite3.connect(d / spec["db"])) as c:
        return {t: sorted(ra.row_hash(r) for r in c.execute(f"SELECT rowid,* FROM {t}"))
                for t in [spec["table"], *spec["aux"]] if c.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()}


def live_count(d, table="observations", db="history.db"):
    with closing(sqlite3.connect(d / db)) as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def archive_files(d):
    a = sa.archive_dir(d)
    return sorted(str(p.relative_to(a)) for p in a.rglob("*") if p.is_file()) if a.exists() else []


def seg_files(d):
    return [f for f in archive_files(d) if f.endswith(".sqlite") or ".tmp-" in f]


# ---------------------------------------------------------------- exactness

def test_unstamped_constant_matches_the_importer():
    assert sa.UNSTAMPED == import_history.UNSTAMPED and sa.RESERVE_BYTES == import_history.RESERVE_BYTES


def test_union_copy_path_equals_the_live_path_with_nothing_archived(prepared, tmp_path, monkeypatch):
    """The read-through's temporary union database (live DDL, original rowids) gives the same bytes as the live SQL."""
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    live = battery(d, ks)
    monkeypatch.setattr(sa, "FORCE_COPY", True)
    assert battery(d, ks) == live


def test_rotation_is_byte_identical_for_every_reader_and_lossless(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    untouched = tmp_path / "copy" / SPORT
    shutil.copytree(d, untouched)
    ks = keys(d)
    before = battery(untouched, ks, full=True)
    assert battery(d, ks, full=True) == before
    orig_h, orig_p = originals(d, "history"), originals(d, "pregame")
    n_h, last = drain(d, "history", max_rows=900, archive_imported=True)
    n_p, _ = drain(d, "pregame", max_rows=60)
    assert n_h >= 3 and n_p >= 2 and last["status"] == "nothing_to_archive"
    assert live_count(d) < len(ks["revs"]) * 0.6                                # most history really left the file
    assert battery(d, ks, full=True) == before                                  # every reader identical
    assert battery(untouched, ks, full=True) == before
    assert sa.verify(d) == [] and sa.recover(d)["missing"] == []
    assert multiset(d, "history") == orig_h and multiset(d, "pregame") == orig_p   # full restore is lossless
    # hot set kept live: max rowid, UNSTAMPED, staged, recent groups
    with closing(sqlite3.connect(H(d))) as c:
        top = c.execute("SELECT MAX(rowid) FROM observations").fetchone()[0]
        assert top == max(range(1, len(ks["revs"]) + 1))
        unst = c.execute("SELECT revision FROM import_availability WHERE imported_at=?", (sa.UNSTAMPED,)).fetchall()
        assert unst and all(c.execute("SELECT 1 FROM observations WHERE revision=?", u).fetchone() for u in unst)
        staged = c.execute("SELECT revision FROM history_import_pending").fetchall()
        assert all(c.execute("SELECT 1 FROM observations WHERE revision=?", s).fetchone() for s in staged)
    with closing(sqlite3.connect(untouched / "history.db")) as u, closing(sqlite3.connect(H(d))) as c:
        hot = set(u.execute("SELECT rowid FROM observations WHERE start>=?", (fx.iso(NOW - timedelta(days=430)),)))
        assert hot <= set(c.execute("SELECT rowid FROM observations"))          # population window stays live
    # live readers at now never open a segment: population at now-1h equals a live-only read on the archived file
    with closing(ra._ro(H(d))) as c:
        c.execute("BEGIN")
        assert sa._relevant(c, "history", fx.iso(NOW - timedelta(days=fc.POPULATION_DAYS, hours=1))) == []
        c.rollback()


def test_imported_revisions_are_held_until_the_owner_decides(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before = battery(d, ks, light=True)
    n, last = drain(d, "history", max_rows=900)
    held = last["held"]
    assert n >= 1 and held["uncorrected_import"] > 0 and held["unstamped"] >= 0
    with closing(sqlite3.connect(H(d))) as c:
        unc = c.execute("SELECT COUNT(*) FROM import_availability a WHERE NOT EXISTS (SELECT 1 FROM"
                        " import_availability_corrections k WHERE k.revision=a.revision)").fetchone()[0]
        total_unc = c.execute("SELECT COUNT(*) FROM import_availability").fetchone()[0]
    assert unc > 0 and total_unc > 0
    for e in sa.segments(d, "history"):
        with closing(sa._open_segment(d, e)) as s:
            assert s.execute("SELECT COUNT(*) FROM import_availability a WHERE NOT EXISTS (SELECT 1 FROM"
                             " import_availability_corrections k WHERE k.revision=a.revision)").fetchone()[0] == 0
    assert battery(d, ks, light=True) == before


def test_correct_availability_refuses_once_imported_rows_are_archived(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    assert sa.archived_revision_count(H(d)) > 0
    monkeypatch.setenv(import_history.CORRECTION_FLAG, "1")
    with pytest.raises(RuntimeError, match="archived"):
        import_history.correct_availability(H(d), 60, apply=True)


# ---------------------------------------------------------------- writers through the archive

def _archived_group(d):
    e = sa.segments(d, "history")[0]
    with closing(sa._open_segment(d, e)) as s:
        return s.execute("SELECT rowid,* FROM observations ORDER BY observed DESC LIMIT 1").fetchone()


def test_store_append_dedupes_and_refuses_backdating_against_archived_groups(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    seg_row = _archived_group(d)
    payload = json.loads(seg_row[8])
    with closing(ra._ro(H(d))) as c:
        c.execute("BEGIN")
        latest = sa.Previous(c, H(d))(seg_row[2:6])
        c.rollback()
    latest_row = json.loads(latest[0])
    reread = {**latest_row, "observed_at": fx.iso(NOW), "known_at": fx.iso(NOW)}
    n0 = live_count(d)
    assert store.append(H(d), [reread]) == 0 and live_count(d) == n0              # identical re-read: deduped
    back = {**payload, "stats": {**payload["stats"], "pts": 99}, "observed_at": fx.iso(ra._instant(latest[1]) - timedelta(hours=1))}
    back["known_at"] = back["observed_at"]
    with pytest.raises(ValueError, match="backdated"):
        store.append(H(d), [back])
    corr = {**latest_row, "stats": {**latest_row["stats"], "pts": 77}, "observed_at": fx.iso(NOW), "known_at": fx.iso(NOW)}
    assert store.append(H(d), [corr]) == 1                                       # a real correction appends live
    with closing(sqlite3.connect(H(d))) as c:
        new_rowid = c.execute("SELECT MAX(rowid) FROM observations").fetchone()[0]
    assert new_rowid > max(e["key_range"]["rowid_hi"] for e in sa.segments(d, "history"))   # rowids never reused
    h = store.history(H(d), SPORT, seg_row[3], 500)
    mine = [r for r in h if r["event_id"] == seg_row[4] and r["scope"] == seg_row[5]]
    assert len(mine) == 1 and mine[0]["stats"]["pts"] == 77                      # ranked over the union


def _snapshot(tmp_path, rows):
    snap = tmp_path / "snap.db"
    snap.unlink(missing_ok=True)
    with closing(sqlite3.connect(snap)) as c:
        c.execute("CREATE TABLE observations (revision TEXT PRIMARY KEY, sport TEXT, player TEXT, event TEXT, scope TEXT,"
                  " start TEXT, observed TEXT, payload TEXT)")
        c.executemany("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)", rows)
        c.commit()
    return snap, hashlib.sha256(snap.read_bytes()).hexdigest()


def test_reimport_of_archived_revisions_is_a_noop_and_conflicts_still_refuse(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    import_history._stamp_left_unstamped(H(d), NOW)          # merge() stamps a left-over activation first: not archive work
    drain(d, "history", max_rows=900, archive_imported=True)
    ks = keys(d)
    before = battery(d, ks, light=True)
    e = sa.segments(d, "history")[0]
    with closing(sa._open_segment(d, e)) as s:
        rows = [r for r in s.execute("SELECT * FROM observations WHERE player=? LIMIT 40", (f"{SPORT}:espn:q20",))]
        if not rows:
            rows = s.execute("SELECT * FROM observations LIMIT 40").fetchall()
    rows = [r for r in rows if json.loads(r[7]).get("source") == "espn"]
    snap, sha = _snapshot(tmp_path, rows)
    n0 = live_count(d)
    out = import_history.merge(snap, H(d), sport=SPORT, sha256=sha, now=NOW)
    assert out["added"] == 0 and live_count(d) == n0
    assert battery(d, ks, light=True) == before
    bad = list(rows[0])
    bad[7] = bad[7].replace('"name":', '"name": ')                              # same revision, different bytes
    snap2, sha2 = _snapshot(tmp_path, [tuple(bad)])
    with pytest.raises(ValueError):
        import_history.merge(snap2, H(d), sport=SPORT, sha256=sha2, now=NOW)


def test_facts_append_dedupes_against_an_archived_latest_version(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    drain(d, "pregame", max_rows=60)
    with closing(ra._ro(d / "pregame.db")) as c:
        live_keys = set(c.execute("SELECT sport,kind,object_id FROM facts"))
    latest = {}
    for e in sa.segments(d, "pregame"):
        with closing(sa._open_segment(d, e)) as s:
            for r in s.execute("SELECT sport,kind,object_id,known_at,id,payload FROM facts"):
                if r[:3] not in live_keys and (r[:3] not in latest or r[3:5] > latest[r[:3]][3:5]):
                    latest[r[:3]] = r
    assert latest                                                                # objects whose latest is archived
    sport, kind, oid, known_at, _, payload = sorted(latest.values())[0]
    n0 = live_count(d, "facts", "pregame.db")
    assert facts.append(d, sport, kind, oid, json.loads(payload), fx.iso(NOW)) is False
    assert live_count(d, "facts", "pregame.db") == n0
    with pytest.raises(ValueError, match="backdated"):
        facts.append(d, sport, kind, oid, {"x": 1}, fx.iso(ra._instant(known_at) - timedelta(seconds=1)))
    assert facts.as_of(d, sport, kind, oid, fx.iso(NOW))["known_at"] == known_at


# ---------------------------------------------------------------- rowid cursors

def test_upload_cursor_keeps_working_and_rows_at_or_above_it_never_leave(prepared, tmp_path):
    """scripts/upload_sport_history.py reads rowid > cursor and re-checks the revision AT the cursor."""
    base = tmp_path / "collector"
    d = base / "new_sports" / SPORT
    shutil.copytree(prepared, d)
    with closing(sqlite3.connect(H(d))) as c:
        n = c.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        cur = c.execute("SELECT rowid,revision FROM observations ORDER BY rowid LIMIT 1 OFFSET ?", (n // 3,)).fetchone()
        above = [r for r in c.execute("SELECT rowid,* FROM observations WHERE rowid>? ORDER BY rowid", (cur[0],))]
    (d / "handoff-cursor.json").write_text(json.dumps({"rowid": cur[0], "revision": cur[1]}))
    count, last = drain(d, "history", max_rows=900, archive_imported=True)
    assert count >= 1 and last["held"]["upload_cursor"] > 0
    for e in sa.segments(d, "history"):
        assert e["key_range"]["rowid_hi"] < cur[0]
    assert sa.revision_at(H(d), cur[0]) == cur[1]
    sent = []
    out = upload_sport_history.upload(base, SPORT, seconds=60, send=_sender(sent), pause=lambda s: None)
    assert out["state"] == "caught_up"
    assert [r[0] for r in sent] == [r[1] for r in above]                         # every row above the cursor, in order


def _sender(sent):
    import base64
    import zlib

    def send(body=None, packet_id=None):
        if body is None:
            return {"state": "applied", "id": packet_id}
        recs = json.loads(zlib.decompress(base64.b64decode(body["packet"])))["records"]
        sent.extend(recs)
        return {"state": "applied", "id": body["id"], "rows": len(recs)}
    return send


def test_streamed_shadow_population_survives_rotation(prepared, tmp_path):
    """The worker must see the same revisions and order even when history lives in segments."""
    from sports.new_sports import shadow_population

    d = fresh(prepared, tmp_path)
    inst = instants(d)
    cuts = inst[::max(1, len(inst) // 8)] + [fx.iso(NOW - timedelta(days=k)) for k in (0, 200, 431, 700)]
    def snapshot(reader):
        out = {}
        for mode in fc.MODES:
            for t in cuts:
                rows = reader(H(d), SPORT, t, mode=mode)
                out[mode, t] = (len(rows), hashlib.sha256(json.dumps(rows).encode()).hexdigest())
        return out

    expected = snapshot(fc.population_rows)
    assert all(any(expected[m, t][0] for t in cuts) for m in fc.MODES)
    assert snapshot(shadow_population.stream_rows) == expected
    n, _ = drain(d, "history", max_rows=900, archive_imported=True)
    assert n >= 3
    assert snapshot(shadow_population.stream_rows) == expected


def test_rowid_cursor_audit_every_reader_is_listed():
    """Every rowid reader of history.db / pregame.db in the code base (grep at this commit). A new one fails here until
    it is checked against the archive."""
    hits = set()
    for p in list((REPO / "sports").rglob("*.py")) + list((REPO / "scripts").glob("*.py")):
        if "tests" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        if ("FROM observations" in text or "FROM facts" in text) and "rowid" in text:
            hits.add(p.relative_to(REPO).as_posix())
    assert hits <= {
        "sports/research_catalog.py",          # local tie-break only; declines relevant segments (test_research_catalog)
        "sports/new_sports/store.py",           # rowid only as a ranking tie-break (read-through keeps original rowids)
        "sports/new_sports/nhl_sources.py",     # unsegmented snapshot only, tie-break only, invalidated on rotation (test_nhl_sources_1213)
        # Primary and price pages use rowid only to rank revisions on an unsegmented
        # pin. Rotation forces the archive union (test_cbb_source_window_1229).
        "sports/new_sports/cbb_sources.py",
        # Compares one player's count and newest rowid between two unsegmented snapshots. Any sealed row ends that:
        # history_snapshot gives no view, nothing kept is used (real rotation in test_nhl_pp_keep_1227).
        "sports/new_sports/nhl_pp_keep.py",
        # Board marks require a live, unsegmented snapshot. A rotated store
        # falls back to the archive union (test_nhl_board_pages_1229).
        "sports/new_sports/nhl_board_pages.py",
        # Asks only for rows above a saved MAX(rowid), at most 20 minutes old. Rotation keeps the newest row of
        # observations and of both import tables, never a recent row, and no rowid is used twice.
        "sports/new_sports/nhl_refresh.py",
        "sports/new_sports/nhl_window.py",      # batch-local tie-break/order, segmented stores use store.history (test_nhl_window_1213)
        "sports/new_sports/nhl_rate_batch.py",  # one rate_snapshot transaction, archive falls back (test_nhl_rate_batch_1227)
        "sports/new_sports/vlr_pp.py",          # only on an unsegmented VLR window, reranks per player (test_vlr_pp_window_1226)
        "sports/new_sports/forecast.py",        # same (population_rows)
        "sports/new_sports/role_league.py",        # revision tie-break across verified segments, resume by player only
        "sports/new_sports/cfb_role.py",           # latest revision tie-break across source_archive.view, tested below
        "sports/new_sports/cod_maps.py",           # latest revision tie-break across source_archive.view, tested below
        "sports/new_sports/shadow_population.py",  # same tie-break via source_archive.view, verified across rotation
        "sports/new_sports/settle.py",          # same (event_rows)
        "sports/new_sports/mlbwnba.py",         # mw-1220: latest-revision tie-break inside source_archive.view (= forecast.py)
        "sports/new_sports/import_history.py",  # rowid of the INCOMING snapshot + pending table, never the live store
        # Row IDs live only inside one read transaction. The count model defers
        # if any archive overlaps. See the two archive tests in test_counts_trial.
        "sports/new_sports/counts_trial.py",
        "sports/new_sports/source_archive.py",
        "scripts/upload_sport_history.py",      # collector-side cursor: rows >= cursor rowid are never sealed (tested)
        "sports/new_sports/receipt_archive.py", "sports/new_sports/shadow.py",
        "sports/new_sports/readiness.py",       # Codex's checker: latest 1000 by rowid of the HOT store, labelled
                                                # 'hot_store_only'; rotation never touches the max rowid or edits rows
    }, hits


# ---------------------------------------------------------------- capacity -> rotation

def test_capacity_requests_rotation_and_live_pages_reopen_the_store(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    with closing(sqlite3.connect(H(d))) as c:
        live = sa.live_bytes(c, H(d))
    with closing(sqlite3.connect(H(d))) as c:
        row = json.loads(c.execute("SELECT payload FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()[0])
    new = {**row, "stats": {**row["stats"], "pts": 61}, "observed_at": fx.iso(NOW), "known_at": fx.iso(NOW)}
    cap_mb = (live + 4096) / 1024 / 1024
    with pytest.raises(RuntimeError, match="capacity"):
        store.append(H(d), [new], max_mb=cap_mb)
    assert (sa.archive_dir(d) / sa.REQUEST).exists()
    rep = sa.maintain(d, now=NOW, archive_imported=True,
                      caps={"history": int(cap_mb * 1024 * 1024), "pregame": sa.CAPS["pregame"]})
    assert rep["history"]["rotations"][0]["status"] == "archived" and not (sa.archive_dir(d) / sa.REQUEST).exists()
    assert store.append(H(d), [new], max_mb=cap_mb) == 1                         # accepted after rotation
    assert rep["status"] in ("ok", "archive_required") and rep["verified"]["problems"] == []


def test_facts_capacity_measures_live_pages(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    drain(d, "pregame", max_rows=60)
    with closing(sqlite3.connect(d / "pregame.db")) as c:
        live = sa.live_bytes(c, d / "pregame.db")
    size = (d / "pregame.db").stat().st_size
    assert live < size
    monkeypatch.setattr(facts, "MAX_BYTES", live + 3 * 4096 + 4096)
    assert facts.append(d, SPORT, "event", f"{SPORT}:espn:new", {"a": 1}, fx.iso(NOW))      # file size alone would refuse


def test_job_is_off_by_default_and_reports(prepared, tmp_path, monkeypatch):
    root = tmp_path / "ns"
    shutil.copytree(prepared, root / SPORT)
    assert sa.run(root, env={})["status"] == "disabled"
    assert sa.run(root, env={sa.ENV_FLAG: "1"})["status"] == "disabled"         # flag ON alone: no allow-list, no work
    assert sa.segments(root / SPORT) == []
    out = sa.run(root, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: "*"}, now=NOW, caps={"history": 1, "pregame": 1})
    assert out["sports"][SPORT]["history"]["rotations"] and out["status"] in ("ok", "archive_required")
    from sports import scheduler
    monkeypatch.delenv(sa.ENV_FLAG, raising=False)
    assert "new-sports-source-archive" not in scheduler.default_jobs()
    monkeypatch.setenv(sa.ENV_FLAG, "1")
    j = scheduler.default_jobs()["new-sports-source-archive"]
    assert j["argv"][-2:] == ["-m", "sports.new_sports.source_archive"]
    assert j["flag"] == sa.ENV_FLAG and "new-sports-history" in j["locks"] and j["timeout_s"] <= 600
    assert j["every_s"] == 900 and j["fail_wait_max_s"] == 900                 # automatic-maintenance-1211


def test_outcomes_separate_rotated_nothing_due_and_refused(prepared, tmp_path, monkeypatch):
    """automatic-maintenance-1211: rotated / nothing_due exit 0; every refusal exits non-zero (so the scheduler's
    success-age alert and failure back-off see it) and is named in 'refusals'."""
    def job(root, **kw):
        out = sa.run(root, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: "*"}, now=NOW, **kw)
        return out["outcome"], sa.exit_code(out), [r["reason"] for r in out["refusals"]]

    root = tmp_path / "ns"
    shutil.copytree(prepared, root / SPORT)
    d = root / SPORT
    big = {"history": 1 << 40, "pregame": 1 << 40}
    assert job(root, caps=big) == ("nothing_due", 0, [])                          # below 80 % of cap, no request
    assert sa.segments(d) == []
    assert sa.exit_code(sa.run(root, env={})) == 0                                 # disabled
    full = {"history": 1, "pregame": 1 << 40}
    monkeypatch.setattr(sa, "MAX_SEGMENTS_PER_RUN", 1)
    out = sa.run(root, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: "*", sa.IMPORTED_ENV: "1"}, now=NOW, caps=full)
    assert out["outcome"] == "rotated" and sa.exit_code(out) == 0 and out["refusals"] == []
    # a writer's request marker is per directory: history (at its cap) rotates, pregame (under its threshold, nothing
    # eligible under the default rules) is nothing_due - the run is 'rotated', exit 0, not a false refusal
    root3 = tmp_path / "ns3"
    shutil.copytree(prepared, root3 / SPORT)
    while sa.rotate(root3 / SPORT, "pregame", now=NOW)["status"] == "archived":   # pregame: nothing eligible left
        pass
    sa.request(root3 / SPORT / "history.db")
    with closing(sqlite3.connect(root3 / SPORT / "pregame.db")) as c:
        pg = sa.live_bytes(c, root3 / SPORT / "pregame.db")
    out = sa.run(root3, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: "*", sa.IMPORTED_ENV: "1"}, now=NOW,
                 caps={"history": 1, "pregame": int(pg / sa.ARCHIVE_AT) + (1 << 20)})
    assert out["outcome"] == "rotated" and sa.exit_code(out) == 0 and out["refusals"] == [], out["refusals"]
    assert out["sports"][SPORT]["pregame"]["outcome"] == "nothing_due"
    assert out["sports"][SPORT]["pregame"]["rotations"][-1]["status"] == "nothing_to_archive"   # it was tried
    # due, but nothing left that a sealing rule lets go -> refused (nothing_eligible), never a quiet success
    while sa.rotate(d, "history", now=NOW, archive_imported=True)["status"] == "archived":
        pass
    assert job(root, caps=full) == ("refused", 3, ["nothing_eligible"])
    # lock busy
    with sa.dir_lock(d):
        o, code, why = job(root, caps=full)
    assert (o, code) == ("refused", 3) and why == ["locked"]
    # disk reserve (fresh store so a rotation is attempted)
    root2 = tmp_path / "ns2"
    shutil.copytree(prepared, root2 / SPORT)
    real = shutil.disk_usage
    monkeypatch.setattr(sa.shutil, "disk_usage", lambda p: real(p)._replace(free=1000))
    assert job(root2, caps=full) == ("refused", 3, ["disk_reserve"])
    assert sa.segments(root2 / SPORT) == []
    monkeypatch.setattr(sa.shutil, "disk_usage", real)
    # verify failure (a sealed segment altered) -> storage_corrupt, exit 2
    seg = sa._seg_path(d, sa.segments(d)[0])
    data = bytearray(seg.read_bytes()); data[len(data) // 2] ^= 1; seg.write_bytes(bytes(data))
    sa._VERIFIED.clear()
    out = sa.run(root, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: "*"}, now=NOW, caps=big)
    assert out["outcome"] == "refused" and sa.exit_code(out) == 2 and "storage_corrupt" in [r["reason"] for r in out["refusals"]]
    proc = subprocess.run([sys.executable, "-m", "sports.new_sports.source_archive", "--root", str(root)], cwd=REPO,
                          env={**os.environ, sa.ENV_FLAG: "1", sa.ONLY_ENV: "*"}, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 2 and json.loads(proc.stdout)["outcome"] == "refused"


# ---------------------------------------------------------------- crash safety

STEPS = ("candidates", "reserve_ok", "segment_written", "segment_renamed", "segment_verified", "manifest_durable",
         "manifest_inserted", "rows_deleted", "committed", "mirrored")
KILL = """
import os, sys
from datetime import datetime
from sports.new_sports import source_archive as sa
step = sys.argv[3]
def hook(name):
    if name == step:
        os._exit(9)
sa._step = hook
sa.rotate(sys.argv[1], sys.argv[2], now=datetime.fromisoformat(sys.argv[4]), max_rows=int(sys.argv[5]),
          archive_imported=True)
os._exit(0)
"""


@pytest.mark.parametrize("store_name,step", [("history", s) for s in STEPS] +
                         [("pregame", s) for s in ("segment_verified", "manifest_inserted", "rows_deleted", "committed")])
def test_a_kill_at_every_step_loses_and_duplicates_nothing(prepared, tmp_path, store_name, step):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before = battery(d, ks, light=True)
    orig = originals(d, store_name)
    proc = subprocess.run([sys.executable, "-c", KILL, str(d), store_name, step, NOW.isoformat(),
                           "900" if store_name == "history" else "60"], cwd=REPO, capture_output=True, text=True,
                          timeout=180)
    assert proc.returncode == 9, proc.stderr[-2000:]
    committed = step in ("committed", "mirrored")
    assert battery(d, ks, light=True) == before                                             # readable right after the kill
    assert sa.recover(d)["missing"] == []
    assert len(sa.segments(d, store_name)) == (1 if committed else 0)
    assert (originals(d, store_name) == orig) == (not committed)
    assert multiset(d, store_name) == orig                                       # nothing lost or duplicated
    assert battery(d, ks, light=True) == before
    drain(d, store_name, max_rows=900, archive_imported=True)
    assert battery(d, ks, light=True) == before and sa.verify(d) == []
    assert not [f for f in seg_files(d) if ".tmp-" in f]


def _fsync_injector(monkeypatch, d, tmp_path, point, err, store_name="history"):
    adir = sa.archive_dir(d)
    seg_dir = adir / store_name
    real_open, real_fsync = os.open, os.fsync
    dir_fds = {}

    def fake_open(path, flags, *a, **k):
        if Path(path).is_dir():
            fd = real_open(str(tmp_path / f"dirfd-{len(dir_fds)}"), os.O_RDWR | os.O_CREAT)
            dir_fds[fd] = Path(path).resolve()
            return fd
        return real_open(path, flags, *a, **k)

    def ino(p):
        try:
            return os.stat(p).st_ino
        except OSError:
            return None

    def fake_fsync(fd):
        hit = False
        if fd in dir_fds:
            dd = dir_fds.pop(fd)
            hit = (point == "segment_dir" and dd == seg_dir.resolve()) or (point == "manifest_dir" and dd == adir.resolve())
        else:
            me = os.fstat(fd).st_ino
            if point == "segment_file":
                hit = seg_dir.exists() and any(ino(x) == me for x in seg_dir.glob("*.sqlite"))
            elif point == "manifest_file":
                hit = ino(adir / sa.MIRROR) == me
        if hit:
            raise OSError(err, os.strerror(err))
        return real_fsync(fd)
    monkeypatch.setattr(os, "open", fake_open)
    monkeypatch.setattr(os, "fsync", fake_fsync)


@pytest.mark.parametrize("err", [errno.EIO, errno.ENOSPC])
@pytest.mark.parametrize("point", ["segment_file", "segment_dir", "manifest_file", "manifest_dir"])
def test_fsync_failure_at_any_point_deletes_nothing(prepared, tmp_path, monkeypatch, point, err):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")
    _fsync_injector(monkeypatch, d, tmp_path, point, err)
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.undo()
    assert r["status"] == "durability_failed" and r["errno"] == err and r["point"] == point, r
    assert originals(d, "history") == orig and sa.segments(d) == []             # zero deletions, no manifest commit
    assert not seg_files(d)
    assert battery(d, ks, light=True) == before
    sa.recover(d)
    drain(d, "history", max_rows=900, archive_imported=True)
    assert battery(d, ks, light=True) == before


COLLIDE = """
import json, sys, time
from datetime import datetime
from sports.new_sports import source_archive as sa
d = sys.argv[1]
def hook(name):
    if name in ('segment_renamed', 'segment_verified', 'manifest_durable'):
        time.sleep(0.15)
sa._step = hook
out, deadline = [], time.time() + 120
while time.time() < deadline:
    sa.recover(d)
    r = sa.rotate(d, 'history', now=datetime.fromisoformat(sys.argv[2]), max_rows=500, archive_imported=True)
    out.append(r['status'])
    if r['status'] == 'nothing_to_archive':
        break
    if r['status'] == 'locked':
        time.sleep(0.02)
print(json.dumps(out))
"""


def test_two_processes_rotating_one_directory_collide_safely(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")
    procs = [subprocess.Popen([sys.executable, "-c", COLLIDE, str(d), NOW.isoformat()], cwd=REPO,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
    results = [p.communicate(timeout=300) for p in procs]
    for p, (_, err) in zip(procs, results):
        assert p.returncode == 0, err[-2000:]
    flat = [x for out, _ in results for x in json.loads(out.strip().splitlines()[-1])]
    assert "locked" in flat and set(flat) <= {"archived", "locked", "nothing_to_archive"}
    assert flat.count("archived") == len(sa.segments(d)) >= 3
    assert sa.recover(d)["missing"] == [] and sa.verify(d) == []
    assert battery(d, ks, light=True) == before and multiset(d, "history") == orig
    seen = []
    for e in sa.segments(d):
        with closing(sa._open_segment(d, e)) as c:
            seen += [r[0] for r in c.execute("SELECT rowid FROM observations")]
    assert len(seen) == len(set(seen))


def test_nested_rotate_is_locked_out(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before = battery(d, ks, light=True)
    nested = []

    def hook(name):
        if name == "segment_verified" and not nested:
            nested.append(sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True))
            nested.append(sa.rotate(d, "pregame", now=NOW, max_rows=60))
    monkeypatch.setattr(sa, "_step", hook)
    outer = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.setattr(sa, "_step", lambda name: None)
    assert [n["status"] for n in nested] == ["locked", "locked"] and outer["status"] == "archived"
    assert sa.recover(d)["missing"] == [] and sa.verify(d) == [] and battery(d, ks, light=True) == before


def test_a_corrupt_segment_deletes_nothing_and_is_never_silently_repaired(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")

    def tamper(name):
        if name == "segment_renamed":
            seg = next((sa.archive_dir(d) / "history").glob("*.sqlite"))
            with closing(sqlite3.connect(seg)) as c:
                c.execute("UPDATE observations SET payload=replace(payload,'AAA','AAB') WHERE rowid=(SELECT MIN(rowid)"
                          " FROM observations)")
                c.commit()
    monkeypatch.setattr(sa, "_step", tamper)
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.setattr(sa, "_step", lambda name: None)
    assert r["status"] == "segment_mismatch" and originals(d, "history") == orig and not seg_files(d)
    assert sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)["status"] == "archived"
    seg = sa._seg_path(d, sa.segments(d)[0])
    data = bytearray(seg.read_bytes())
    data[-100] ^= 0xFF
    seg.write_bytes(bytes(data))
    assert sa.verify(d) == [f"segment_sha256:{sa.segments(d)[0]['segment_id']}"]
    rep = sa.maintain(d, now=NOW)
    assert rep["status"] == "storage_corrupt"
    with pytest.raises(sa.ArchiveCorrupt):
        sa._discard(d, "history", seg)                                           # a committed segment is never unlinked
    seg.unlink()
    assert sa.recover(d)["missing"] == [sa.segments(d)[0]["segment_id"]]
    assert sa.rotate(d, "history", now=NOW, max_rows=900)["status"] == "segment_missing"
    with pytest.raises(ra.ArchiveCorrupt):                                       # readers fail closed, never partial
        for p in ks["players"]:
            store.history(H(d), SPORT, p, 500)


def test_disk_reserve_refuses_before_writing_anything(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    orig = originals(d, "history")
    real = shutil.disk_usage
    monkeypatch.setattr(sa.shutil, "disk_usage", lambda p: real(p)._replace(free=sa.RESERVE_BYTES + 1000))
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    assert r["status"] == "disk_reserve" and r["need_bytes"] > r["free_bytes"]
    assert originals(d, "history") == orig and not seg_files(d)


# ---------------------------------------------------------------- Codex review: same-size tampering is refused ON READ

def _archived_keys(d):
    seg = sa.segments(d, "history")[0]
    with closing(ra._seg_ro(sa._seg_path(d, seg))) as s:            # raw open (no check) just to pick archived keys
        r = s.execute("SELECT rowid,revision,sport,player,event,scope,payload FROM observations LIMIT 1").fetchone()
    fseg = sa.segments(d, "pregame")[0]
    with closing(ra._seg_ro(sa._seg_path(d, fseg))) as s:
        f = s.execute("SELECT sport,kind,object_id,known_at FROM facts LIMIT 1").fetchone()
    return r, f


def _every_read_through(d, r, f):
    """Call each read-through function once in a way that needs the archived rows; -> {name: outcome}."""
    old = fx.iso(NOW - timedelta(days=800))
    calls = {
        "store.history": lambda: store.history(H(d), SPORT, r[3], 500),
        "store.history_as_of": lambda: store.history(H(d), SPORT, r[3], 500, as_of=fx.iso(NOW)),
        "population_rows": lambda: fc.population_rows(H(d), SPORT, old),
        "event_rows": lambda: settle.event_rows(H(d), SPORT, r[4], fx.iso(NOW)),
        "facts.as_of": lambda: facts.as_of(d, f[0], f[1], f[2], f[3]),
        "revision_at": lambda: sa.revision_at(H(d), r[0]),
    }
    out = []
    for name, fn in calls.items():
        try:
            fn()
            out.append((name, "returned"))
        except sa.ArchiveCorrupt as exc:
            out.append((name, str(exc).split(":")[0]))
    for name, mk, key in (("Previous", lambda c: sa.Previous(c, H(d)), r[2:6]),
                          ("Revisions", lambda c: sa.Revisions(c, H(d)), r[1]),
                          ("FactPrevious", lambda c: sa.FactPrevious(c, d), f[:3])):
        db = d / ("pregame.db" if name == "FactPrevious" else "history.db")
        with closing(ra._ro(db)) as c:
            c.execute("BEGIN")
            try:
                mk(c)(key)
                out.append((name, "returned"))
            except sa.ArchiveCorrupt as exc:
                out.append((name, str(exc).split(":")[0]))
            c.rollback()
    return dict(out)


def _flip(path, keep_mtime):
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x01
    st = path.stat()
    path.write_bytes(bytes(data))
    if keep_mtime:
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_size == st.st_size


REFUSED = {k: "segment_sha256" for k in ("store.history", "store.history_as_of", "population_rows", "event_rows",
                                          "facts.as_of", "revision_at", "Previous", "Revisions", "FactPrevious")}


def test_same_size_tamper_is_refused_on_the_next_read_by_every_read_through(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    drain(d, "pregame", max_rows=60)
    r, f = _archived_keys(d)
    assert set(_every_read_through(d, r, f).values()) == {"returned"}          # verified and cached in this process
    for e in sa.segments(d):
        _flip(sa._seg_path(d, e), keep_mtime=False)
    assert _every_read_through(d, r, f) == REFUSED                              # the very next read, same process
    n0 = live_count(d)
    with pytest.raises(sa.ArchiveCorrupt):                                       # writers refuse too
        store.append(H(d), [{**json.loads(r[6]), "observed_at": fx.iso(NOW), "known_at": fx.iso(NOW)}])
    assert live_count(d) == n0
    assert sa.maintain(d, now=NOW)["status"] == "storage_corrupt"


def test_same_size_same_mtime_tamper_is_refused_by_a_new_process(prepared, tmp_path):
    """The per-process hash cache is keyed by (path, mtime, size, inode); a rewrite that also restores the mtime is caught
    by the next process (every job run is a new process) and by maintain()'s verify."""
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    drain(d, "pregame", max_rows=60)
    r, f = _archived_keys(d)
    for e in sa.segments(d):
        _flip(sa._seg_path(d, e), keep_mtime=True)
    sa._VERIFIED.clear()                                                        # = a new process
    assert _every_read_through(d, r, f) == REFUSED
    proc = subprocess.run([sys.executable, "-c", "import sys; from sports.new_sports import store; "
                           "store.history(sys.argv[1], 'wnba', sys.argv[2], 500)", str(H(d)), r[3]],
                          cwd=REPO, capture_output=True, text=True, timeout=120)
    assert proc.returncode != 0 and "segment_sha256" in proc.stderr


# ---------------------------------------------------------------- independent review (claude/source-archive-1211, Dec 11)
# Tamper detection must hold IN ONE PROCESS (no cache clear) for: same mtime, mtime + ctime restored, rename-over with
# copied timestamps, a new process; plus a change while a read is in flight.

def _restore_times(path, st):
    """Set atime/mtime back and, on Windows (st_ctime = creation time there), the creation time too."""
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        h = k.CreateFileW(str(path), 0x100, 0x7, None, 3, 0x80, None)          # FILE_WRITE_ATTRIBUTES
        assert h not in (None, wintypes.HANDLE(-1).value)
        ft = st.st_ctime_ns // 100 + 116444736000000000
        created = wintypes.FILETIME(ft & 0xFFFFFFFF, ft >> 32)
        try:
            assert k.SetFileTime(h, ctypes.byref(created), None, None)
        finally:
            k.CloseHandle(h)


def _tamper_in_place(path, restore):
    st = path.stat()
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x01
    with open(path, "r+b") as f:                     # same file, same inode
        f.write(bytes(data))
    if restore:
        _restore_times(path, st)
        st2 = path.stat()
        assert (st2.st_size, st2.st_mtime_ns, st2.st_ino) == (st.st_size, st.st_mtime_ns, st.st_ino)
        if os.name == "nt":
            assert st2.st_ctime_ns == st.st_ctime_ns                          # Windows: every timestamp restored


def _tamper_rename_over(path):
    st = path.stat()
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x01
    new = path.with_name(path.name + ".new")
    new.write_bytes(bytes(data))
    _restore_times(new, st)
    os.replace(new, path)
    _restore_times(path, st)
    assert path.stat().st_size == st.st_size and path.stat().st_mtime_ns == st.st_mtime_ns


@pytest.mark.parametrize("how", ["same_mtime", "mtime_ctime_restored", "rename_over_timestamps_copied"])
def test_tamper_is_refused_in_the_same_process_without_a_cache_clear(prepared, tmp_path, how):
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    drain(d, "pregame", max_rows=60)
    r, f = _archived_keys(d)
    for _ in range(2):                                                          # verified (and cached where allowed)
        assert set(_every_read_through(d, r, f).values()) == {"returned"}
    for e in sa.segments(d):
        p = sa._seg_path(d, e)
        if how == "rename_over_timestamps_copied":
            _tamper_rename_over(p)
        else:
            _tamper_in_place(p, restore=True)
    assert _every_read_through(d, r, f) == REFUSED                              # no sa._VERIFIED.clear()


def test_tamper_is_refused_by_a_new_process_after_a_full_timestamp_restore(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    r, _ = _archived_keys_history(d)
    for e in sa.segments(d):
        _tamper_in_place(sa._seg_path(d, e), restore=True)
    proc = subprocess.run([sys.executable, "-c", "import sys; from sports.new_sports import store; "
                           "store.history(sys.argv[1], 'wnba', sys.argv[2], 500)", str(H(d)), r[3]],
                          cwd=REPO, capture_output=True, text=True, timeout=120)
    assert proc.returncode != 0 and "segment_sha256" in proc.stderr


def _archived_keys_history(d):
    seg = sa.segments(d, "history")[0]
    with closing(ra._seg_ro(sa._seg_path(d, seg))) as s:
        return s.execute("SELECT rowid,revision,sport,player,event,scope,payload FROM observations LIMIT 1").fetchone(), seg


def test_a_change_while_a_read_is_open_is_blocked_or_refused(prepared, tmp_path):
    """Windows: the verified segment is held deny-write/deny-delete until the read closes (a writer or a rename-over
    fails). POSIX: the post-read fingerprint check refuses (ctime moved)."""
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    e = sa.segments(d, "history")[0]
    p = sa._seg_path(d, e)
    s = sa._open_segment(d, e)
    try:
        assert s.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == e["rows"]
        if os.name == "nt":
            with pytest.raises(PermissionError):
                with open(p, "r+b") as fh:
                    fh.write(b"x")
            other = p.with_name("x.sqlite")
            other.write_bytes(p.read_bytes())
            with pytest.raises(PermissionError):
                os.replace(other, p)
            other.unlink()
            s.check()                                                           # nothing could change it
        else:
            st = p.stat()
            with open(p, "r+b") as fh:
                fh.seek(st.st_size // 2)
                b = fh.read(1)
                fh.seek(st.st_size // 2)
                fh.write(bytes([b[0] ^ 1]))
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
            with pytest.raises(sa.ArchiveCorrupt, match="segment_changed"):
                s.check()
    finally:
        s.close()


def test_posix_cache_logic_hits_only_an_unchanged_old_fingerprint(prepared, tmp_path, monkeypatch):
    """Model of the POSIX cache (this host may be Windows): a kernel change counter stands in for ctime. Untouched and old
    -> no re-hash; a content change with mtime restored -> ctime moved -> re-hash -> refused; a fingerprint younger than
    RACY_NS at hash time is never cached."""
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)
    r, e = _archived_keys_history(d)
    p = sa._seg_path(d, e)
    old = time.time_ns() - 3600 * 10 ** 9
    os.utime(p, ns=(old, old))                          # sealed an hour ago
    ctime = {"v": old}                                  # the model's kernel change time
    monkeypatch.setattr(sa, "_cacheable", lambda: True)
    monkeypatch.setattr(sa, "_fingerprint", lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, ctime["v"]))
    calls = []
    real_fd, real_file = sa._sha256_fd, ra.file_sha256
    monkeypatch.setattr(sa, "_sha256_fd", lambda fd: calls.append(1) or real_fd(fd))
    monkeypatch.setattr(sa.ra, "file_sha256", lambda q: calls.append(1) or real_file(q))
    sa._VERIFIED.clear()
    with closing(sa._open_segment(d, e)):
        pass
    with closing(sa._open_segment(d, e)):
        pass
    assert len(calls) == 1                                                       # cached: hashed once
    _tamper_in_place(p, restore=True)
    ctime["v"] = old + 1                                                         # the kernel moved ctime on that write
    with pytest.raises(sa.ArchiveCorrupt, match="segment_sha256"):
        sa._open_segment(d, e)
    assert len(calls) == 2
    sa._VERIFIED.clear()
    _tamper_in_place(p, restore=True)                                            # flip back: content valid again
    ctime["v"] = time.time_ns()                                                  # changed just now (racy)
    for _ in range(2):
        with closing(sa._open_segment(d, e)):
            pass
    assert len(calls) == 4 and not sa._VERIFIED                                  # racy fingerprint: never cached
    monkeypatch.setenv(sa.REHASH_ENV, "1")
    monkeypatch.setattr(sa, "_cacheable", lambda: os.name != "nt" and os.environ.get(sa.REHASH_ENV) != "1")
    ctime["v"] = old
    for _ in range(2):
        with closing(sa._open_segment(d, e)):
            pass
    assert len(calls) == 6                                                       # REHASH=1: every open re-hashes


# ---------------------------------------------------------------- rowid reuse of the availability tables

def _snap(path, rows):
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as c:
        c.execute("CREATE TABLE observations (revision TEXT PRIMARY KEY,sport TEXT,player TEXT,event TEXT,scope TEXT,"
                  "start TEXT,observed TEXT,payload TEXT)")
        c.executemany("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)", rows)
        c.commit()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_availability_max_rowid_stays_live_so_a_later_import_never_reuses_an_archived_rowid(tmp_path):
    d = tmp_path / SPORT
    old = NOW - timedelta(days=800)
    r1 = fx.obs("p1", "e1", "full_game", old, old + timedelta(hours=3), 10)
    r2 = fx.obs("p1", "e2", "full_game", old + timedelta(days=2), old + timedelta(days=2, hours=3), 11)
    hot = fx.obs("p2", "e9", "full_game", NOW - timedelta(days=2), NOW - timedelta(days=1), 12)
    import_history.merge(tmp_path / "s1.db", H(d), sport=SPORT, sha256=_snap(tmp_path / "s1.db", [r1, r2]),
                         now=NOW - timedelta(days=100))
    with closing(sqlite3.connect(H(d))) as c:
        c.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?)", hot)
        c.execute("UPDATE import_availability SET imported_at=?", (fx.iso((NOW - timedelta(days=100)).replace(microsecond=0)),))
        c.commit()
        top = c.execute("SELECT MAX(rowid) FROM import_availability").fetchone()[0]
    n, last = drain(d, "history", archive_imported=True)
    assert n == 1 and last["held"]["max_rowid"] >= 1                             # the group holding aux max stays live
    with closing(sqlite3.connect(H(d))) as c:
        assert c.execute("SELECT 1 FROM import_availability WHERE rowid=?", (top,)).fetchone()
    r3 = fx.obs("p1", "e3", "full_game", old + timedelta(days=4), old + timedelta(days=4, hours=3), 12)
    import_history.merge(tmp_path / "s2.db", H(d), sport=SPORT, sha256=_snap(tmp_path / "s2.db", [r3]), now=NOW)
    assert len(store.history(H(d), SPORT, r1[2], 500)) == 3                      # union: no rowid collision
    assert fc.population_rows(H(d), SPORT, fx.iso(old + timedelta(days=10)), mode="observed") is not None
    sa.restore(d, "history", tmp_path / "restored.db")
    with closing(sqlite3.connect(tmp_path / "restored.db")) as c:
        assert c.execute("SELECT COUNT(*) FROM import_availability").fetchone()[0] == 3


def test_store_append_ignores_a_sealed_revision_like_or_ignore_did(tmp_path):
    """A@t, B@t (same observed), group sealed, A@t again: hot-only and archived stores answer the same (0 rows added, B
    stays the latest); before the fix the archived store inserted a second copy of A's revision and every later read of
    that player raised IntegrityError."""
    start = NOW - timedelta(days=800)
    t = start + timedelta(hours=3)

    def row(pts, event="e1", observed=t, st=start):
        return {"sport": SPORT, "source": "espn", "event_id": f"{SPORT}:espn:{event}", "player_id": f"{SPORT}:espn:p1",
                "name": "p1", "team": "AAA", "opponent": "BBB", "start": fx.iso(st), "observed_at": fx.iso(observed),
                "known_at": fx.iso(observed), "scope": "full_game",
                "stats": {"min": 25, "pts": pts, "reb": 4, "ast": 3, "stl": 1, "blk": 0, "tov": 1, "fg3m": 1},
                "context": {"position": "G", "completed": True}}
    out = {}
    for mode in ("hot", "archived"):
        d = tmp_path / mode / SPORT
        store.append(H(d), [row(10)])
        store.append(H(d), [row(20)])
        store.append(H(d), [row(5, "e9", NOW - timedelta(days=1), NOW - timedelta(days=2))])
        if mode == "archived":
            assert sa.rotate(d, "history", now=NOW)["status"] == "archived"
        n = store.append(H(d), [row(10)])
        out[mode] = (n, [(h["stats"]["pts"], h["event_id"]) for h in store.history(H(d), SPORT, f"{SPORT}:espn:p1", 500)])
    assert out["hot"] == out["archived"] and out["hot"][0] == 0


# ---------------------------------------------------------------- write failures at every step (ENOSPC / SQLITE_FULL)

def _full():
    return sqlite3.OperationalError("database or disk is full")


def _assert_untouched_then_converges(d, ks, before, orig, store_name="history"):
    assert originals(d, store_name) == orig and sa.segments(d, store_name) == []
    assert not seg_files(d)
    assert battery(d, ks, light=True) == before
    sa.recover(d)
    drain(d, store_name, max_rows=900, archive_imported=True)
    assert battery(d, ks, light=True) == before and sa.verify(d) == [] and multiset(d, store_name) == orig


def test_enospc_while_writing_the_tmp_segment(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")
    real, n = sa._insert, []

    def insert(dst, table, columns, rows):
        n.append(1)
        if len(n) == 2:
            raise _full()
        return real(dst, table, columns, rows)
    monkeypatch.setattr(sa, "_insert", insert)
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.undo()
    assert r["status"] == "durability_failed" and r["point"] == "segment_write", r
    _assert_untouched_then_converges(d, ks, before, orig)


def test_enospc_on_the_rename(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")

    def boom(a, b):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(sa.os, "replace", boom)
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.undo()
    assert r["status"] == "durability_failed" and r["point"] == "segment_rename" and r["errno"] == errno.ENOSPC
    _assert_untouched_then_converges(d, ks, before, orig)


def test_a_torn_intent_line_deletes_nothing_and_the_mirror_stays_parseable(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")

    def torn(directory, lines):
        m = sa.archive_dir(directory) / sa.MIRROR
        with open(m, "a", encoding="utf-8") as f:
            f.write(json.dumps(lines[0])[:40])                                  # ENOSPC part-way: no newline
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(sa, "_mirror_append", torn)
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.undo()
    assert r["status"] == "durability_failed" and r["errno"] == errno.ENOSPC
    _assert_untouched_then_converges(d, ks, before, orig)
    states = sa.mirror_states(d)
    assert states and all(states[e["segment_id"]] == "committed" for e in sa.segments(d))


def test_sqlite_full_inside_the_live_transaction_rolls_back_and_deletes_nothing(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")

    def hook(name):
        if name in ("manifest_inserted", "rows_deleted"):
            raise _full()
    for step in ("manifest_inserted", "rows_deleted"):
        monkeypatch.setattr(sa, "_step", lambda name, s=step: hook(name) if name == s else None)
        r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
        monkeypatch.setattr(sa, "_step", lambda name: None)
        assert r["status"] == "durability_failed" and r["point"] == "live_commit", r
        assert originals(d, "history") == orig and sa.segments(d) == [] and not seg_files(d)
    _assert_untouched_then_converges(d, ks, before, orig)


def test_a_failed_committed_mirror_line_is_not_a_failure_and_recover_writes_it(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before, orig = battery(d, ks, light=True), originals(d, "history")
    real = sa._mirror_append

    def mirror(directory, lines):
        if lines and lines[0].get("state") == "committed" and len(lines[0]) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(directory, lines)
    monkeypatch.setattr(sa, "_mirror_append", mirror)
    r = sa.rotate(d, "history", now=NOW, max_rows=900, archive_imported=True)
    monkeypatch.undo()
    assert r["status"] == "archived" and r["durability"]["mirror_committed"] == "deferred"
    assert sa.mirror_states(d)[r["segment_id"]] == "intent"
    assert sa.recover(d)["mirrored"] == 1 and sa.mirror_states(d)[r["segment_id"]] == "committed"
    assert battery(d, ks, light=True) == before and multiset(d, "history") == orig


def test_a_failed_verify_cursor_write_is_reported_not_raised(prepared, tmp_path, monkeypatch):
    d = fresh(prepared, tmp_path)
    drain(d, "history", max_rows=900, archive_imported=True)

    def boom(a, b):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(sa.os, "replace", boom)
    rep = sa.maintain(d, now=NOW, caps={"history": 1 << 40, "pregame": 1 << 40})
    monkeypatch.undo()
    assert rep["verify_cursor"] == "not_saved" and rep["verified"]["problems"] == [] and rep["outcome"] == "nothing_due"
    assert not list(sa.archive_dir(d).glob("*.tmp"))


def test_partial_segment_files_never_reach_a_reader(prepared, tmp_path):
    """A half-written .tmp segment and a truncated orphan are removed by recovery; a truncated COMMITTED segment is
    reported missing (never deleted, never read)."""
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before = battery(d, ks, light=True)
    drain(d, "history", max_rows=900, archive_imported=True)
    e = sa.segments(d, "history")[0]
    p = sa._seg_path(d, e)
    data = p.read_bytes()
    (p.parent / ".tmp-history-000099-deadbeef.sqlite").write_bytes(data[: len(data) // 3])
    (p.parent / "history-000098-deadbeef.sqlite").write_bytes(data[: len(data) // 2])
    rec = sa.recover(d)
    assert rec["removed_tmp"] == 1 and rec["removed_orphans"] == 1 and rec["missing"] == []
    assert battery(d, ks, light=True) == before
    p.write_bytes(data[:-4096])
    assert sa.recover(d)["missing"] == [e["segment_id"]] and p.exists()
    with pytest.raises(sa.ArchiveCorrupt, match="segment_missing"):
        sa._open_segment(d, e)
    with pytest.raises(sa.ArchiveCorrupt, match="segment_missing"):
        for pl in ks["players"]:
            store.history(H(d), SPORT, pl, 500)


# ---------------------------------------------------------------- backup / restore rehearsal

def _backup_db(src, dst):
    with closing(sqlite3.connect(src)) as a, closing(sqlite3.connect(dst)) as b:
        a.backup(b)                                     # the online backup API keeps rowids (never VACUUM INTO)


def test_backup_live_first_then_segments_restores_identical_reads_either_skew(prepared, tmp_path):
    d = fresh(prepared, tmp_path)
    ks = keys(d)
    before = battery(d, ks, light=True)
    orig_counts = {s: {t: len(v) for t, v in originals(d, s).items()} for s in ("history", "pregame")}
    drain(d, "history", max_rows=900, archive_imported=True)
    # (1) the plan's order: live DBs first, a rotation lands, then the archive folder -> archive NEWER than live
    b1 = tmp_path / "b1" / SPORT
    b1.mkdir(parents=True)
    for db in ("history.db", "pregame.db"):
        _backup_db(d / db, b1 / db)
    assert sa.rotate(d, "pregame", now=NOW, max_rows=60)["status"] == "archived"
    shutil.copytree(sa.archive_dir(d), sa.archive_dir(b1))
    rec = sa.recover(b1)
    assert rec["missing"] == [] and rec["removed_orphans"] == 1               # the newer segment is an orphan there
    assert battery(b1, ks, light=True) == before and sa.verify(b1) == []
    assert {s: v["total"] for s, v in sa.counts(b1).items()} == orig_counts    # no row lost or doubled
    # (2) the wrong order: archive folder first, a rotation lands, then live -> live lists a segment the backup lacks:
    # recovery reports it missing and every read of that store fails closed (never a silent partial history)
    b2 = tmp_path / "b2" / SPORT
    b2.mkdir(parents=True)
    shutil.copytree(sa.archive_dir(d), sa.archive_dir(b2))
    assert sa.rotate(d, "pregame", now=NOW, max_rows=60)["status"] == "archived"
    for db in ("history.db", "pregame.db"):
        _backup_db(d / db, b2 / db)
    assert sa.recover(b2)["missing"]
    assert sa.maintain(b2, now=NOW)["status"] == "storage_corrupt"
    with pytest.raises(sa.ArchiveCorrupt):
        for o in ks["objects"]:
            facts.as_of(b2, o[0], o[1], o[2], fx.iso(NOW))


# ---------------------------------------------------------------- staged rollout + the read-only count report

def test_allow_list_rotates_only_the_named_sport_and_store(prepared, tmp_path):
    root = tmp_path / "ns"
    shutil.copytree(prepared, root / SPORT)
    shutil.copytree(prepared, root / "nhl")
    caps = {"history": 1, "pregame": 1}
    assert sa.allow_list("") == set() and sa.allow_list(" wnba:pregame , nhl:* ,bad, x:nope") == {"wnba:pregame", "nhl:*"}
    out = sa.run(root, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: f"{SPORT}:pregame"}, now=NOW, caps=caps)
    assert out["allow"] == [f"{SPORT}:pregame"] and list(out["sports"]) == [SPORT]
    assert "history" not in out["sports"][SPORT] and out["sports"][SPORT]["pregame"]["outcome"] == "rotated"
    assert sa.segments(root / SPORT, "history") == [] and sa.segments(root / SPORT, "pregame")
    assert not sa.archive_dir(root / "nhl").exists()                             # never locked, recovered or touched
    assert sa.run(root, env={sa.ENV_FLAG: "1", sa.ONLY_ENV: " "}, now=NOW, caps=caps)["status"] == "disabled"


def test_counts_report_is_read_only_and_adds_up(prepared, tmp_path):
    root = tmp_path / "ns"
    d = root / SPORT
    shutil.copytree(prepared, d)
    before = {s: {t: len(v) for t, v in originals(d, s).items()} for s in ("history", "pregame")}
    dig0 = {s: v["rows_digest"] for s, v in sa.counts(d, digest=True).items()}
    drain(d, "history", max_rows=900, archive_imported=True)
    drain(d, "pregame", max_rows=60)
    def files():       # a mode=ro open of a WAL database may create an EMPTY -wal and the -shm index, like every reader
        return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in d.rglob("*")
                if p.is_file() and not p.name.endswith(("-shm", "-wal"))}
    snap = files()
    proc = subprocess.run([sys.executable, "-m", "sports.new_sports.source_archive", "--report", "--digest", "--only",
                           SPORT, "--root", str(root)], cwd=REPO, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    rep = json.loads(proc.stdout)[SPORT]
    assert {s: rep[s]["rows_digest"] for s in dig0} == dig0                      # same rows, hot + archived
    assert files() == snap                                                       # no DB, segment or manifest write
    assert all(w.stat().st_size == 0 for w in d.glob("*-wal"))
    for s in ("history", "pregame"):
        assert rep[s]["verify_problems"] == [] and rep[s]["segments"] >= 1
        assert rep[s]["archived_in_segments"] == rep[s]["archived_manifest"]
        assert rep[s]["total"] == before[s], (s, rep[s])                          # hot + archived == before, per table


def test_cod_roster_reader_survives_rotation_and_equal_time_correction(tmp_path):
    from sports.new_sports import cod_maps
    d = tmp_path / "cod"
    at = NOW - timedelta(days=500)
    seen = (at - timedelta(hours=2)).isoformat()
    row = dict(sport="cod",source="breakingpoint",event_id="cod:breakingpoint:2",team=1,opponent=2,
               player_id="cod:breakingpoint:90",name="Old",scope="map1",start=(at-timedelta(hours=5)).isoformat(),
               known_at=seen,observed_at=seen,context=dict(completed=True,title_id=15),stats=dict(kills=22))
    for entry in (row,dict(row,name="Corrected"),dict(row,player_id="cod:breakingpoint:91",name="Other")):
        store.append(H(d),[entry])
    before = cod_maps.recent_lineups(d,at.isoformat())
    assert [g["name"] for g in before]==["Other","Corrected"]
    r = sa.rotate(d,"history",now=NOW,reserve_bytes=0)
    assert r["status"]=="archived" and live_count(d)==1, r
    assert cod_maps.recent_lineups(d,at.isoformat())==before
    assert not cod_maps.recent_lineups(d,NOW.isoformat())

def test_cfb_passer_reader_survives_rotation_and_equal_time_correction(tmp_path):
    """cfb-role-1 reads who threw how often: the same rows, and the later of two revisions seen at one time, from an archive."""
    from collections import Counter
    from sports.new_sports import cfb_role
    d = tmp_path / "cfb"
    at = NOW - timedelta(days=500)
    seen, start = (at - timedelta(hours=2)).isoformat(), (at - timedelta(hours=5)).isoformat()

    def row(pid, att, event="cfb:espn:1"):
        return dict(sport="cfb", source="espn", event_id=event, team="UNM", opponent="LIB", player_id=pid, name=pid, scope="full_game",
                    start=start, known_at=seen, observed_at=seen, context=dict(completed=True), stats=dict(pass_att=float(att)))
    for entry in (row("cfb:espn:90", 12), row("cfb:espn:90", 31), row("cfb:espn:91", 4), row("cfb:espn:92", 9, "cfb:espn:2")):
        store.append(H(d), [entry])

    def read():
        counts = Counter()
        p = cfb_role._Passers(d, NOW, time.monotonic() + 30, counts)
        assert p.load({"cfb:espn:1": start, "cfb:espn:2": start}) and not counts, counts
        return {e: sorted(v["rows"]) for e, v in p.events.items()}
    before = read()
    assert before == {"cfb:espn:1": [["cfb:espn:90", "UNM", 31.0], ["cfb:espn:91", "UNM", 4.0]],
                      "cfb:espn:2": [["cfb:espn:92", "UNM", 9.0]]}
    r = sa.rotate(d, "history", now=NOW, reserve_bytes=0)
    assert r["status"] == "archived" and live_count(d) < 4, r
    assert read() == before
