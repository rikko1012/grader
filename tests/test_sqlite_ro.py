"""Read-only SQLite opens (finding E, 2026-11-30).

`sqlite3.connect(f"file:{path}?mode=ro", uri=True)` is not a file URI: a '#' in the path starts the URI fragment, so SQLite opens
the path cut at '#' with ?mode=ro dropped (read-write-create: an empty database file appears there), and a literal '%41' is
decoded to 'A'. Every read-only open goes through sqlite_ro.ro_connect, which builds an escaped file URI
(pathlib.Path.as_uri). The grep test keeps new unescaped opens out; files this change may not edit are pinned by count below
and listed for the reviewer."""
import re
import sqlite3
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ODD = "a b#c %41"                       # space, '#' and a literal '%41': all three broke or bent the old f-string URI


def _snapshot_db(path):
    """A minimal ml_snapshots.db (moneyline.py's ml_quotes shape) that ml_eval.forward_rows can score."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE ml_quotes (platform TEXT, match_id TEXT, team_a TEXT, team_b TEXT, prob_a REAL, start TEXT,"
                " received_ts TEXT, usable INTEGER, scope TEXT, bo INTEGER)")
    con.execute("INSERT INTO ml_quotes VALUES ('polymarket','hltv:1','Alpha','Bravo',0.61,'2026-11-01T18:00:00Z',"
                "'2026-11-01T17:00:00Z',1,'series',3)")
    con.commit()
    con.close()
    return path


def _listing(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_ml_eval_forward_reader_survives_space_hash_and_percent(tmp_path):
    """The forward-snapshot reader opens a path with ' ', '#' and '%41' read-only and creates nothing at the cut path."""
    import ml_eval
    db = _snapshot_db(tmp_path / ODD / "ml snap#1.db")
    before = _listing(tmp_path)
    rows, why = ml_eval.forward_rows(str(db))
    assert why is None, why
    assert rows, rows
    assert ml_eval.earliest_starts(str(db)) == ml_eval.earliest_starts(str(_snapshot_db(tmp_path / "plain" / "s.db")))
    assert _listing(tmp_path) == sorted(before + ["plain", str(Path("plain") / "s.db")])   # nothing new beside the db
    assert not (tmp_path / "a b").exists() and not (tmp_path / "a bA").exists()


@pytest.mark.parametrize("name", ["plain.db", "sp ace.db", "ha#sh.db", "pc%41t.db", "semi;colon&amp.db"])
def test_ro_connect_reads_escaped_paths_and_refuses_writes(tmp_path, name):
    from sqlite_ro import ro_connect
    p = tmp_path / ODD / name
    p.parent.mkdir(parents=True)
    with sqlite3.connect(str(p)) as w:
        w.execute("CREATE TABLE t (x)")
        w.execute("INSERT INTO t VALUES (1)")
    w.close()
    before = _listing(tmp_path)
    con = ro_connect(p, timeout=1)
    try:
        assert con.execute("SELECT x FROM t").fetchall() == [(1,)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("INSERT INTO t VALUES (2)")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("CREATE TABLE u (y)")
    finally:
        con.close()
    assert _listing(tmp_path) == before                                   # no file created anywhere (no cut path)


def test_ro_connect_missing_file_raises_and_creates_nothing(tmp_path):
    from sqlite_ro import ro_connect
    missing = tmp_path / ODD / "missing#1.db"
    (tmp_path / ODD).mkdir()
    with pytest.raises(sqlite3.Error):
        ro_connect(missing).execute("SELECT 1 FROM sqlite_master")
    assert not missing.exists() and _listing(tmp_path) == [ODD]
    with pytest.raises(sqlite3.Error):                                   # a bad path is a sqlite3.Error, never a TypeError
        ro_connect(None)


# ------------------------------------------------------------------ every read-only open is escaped
# An unescaped open: a "file:" string built from a path by an f-string or concatenation, with mode=ro.
UNESCAPED = re.compile(r"""(f["']file:\{[^"']*\?mode=ro|["']file:["']\s*\+\s*(?!quote\()|["']file:///\{)""")
SKIP_DIRS = {"tests", "research", ".git", "node_modules", ".claude"}      # top-level folders only
# Files this change may not edit: frozen (model-hashed), owned by the round-5 release, or outside this change's files
# (sports/ cannot import a root helper). Pinned by count: the number may only go down. Listed in the release report.
PINNED = {
    "picklog.py": 1,                            # frozen file
    "closing_lines.py": 1,                      # round 5 (read functions)
    "cs2_line_usual.py": 6,                     # round 5
    "workspace_linehist.py": 1,                 # round 5
    "ml_store.py": 2, "posts.py": 1, "storage_ops.py": 1,
    "gradecore/chance_cal.py": 2,               # gradecore: existing functions stay unchanged
    "lol/cal.py": 2, "lol/center/line_usual_store.py": 1, "lol/lpf1_live.py": 1, "lol/lpf_data.py": 1,
    "scripts/replay_audit1128_sportsmodel.py": 1, "scripts/replay_th_depth_1.py": 1,
    "sports/availability.py": 1, "sports/expansion_archive.py": 1, "sports/expansion_compact.py": 1,
    "sports/expansion_line_usual.py": 3,        # round 5 r5-final added the archived quote read (qcon, ~line 284); sports/ cannot import sqlite_ro
    "sports/expansion_settle.py": 1, "sports/expansion_store.py": 1,
    "sports/forecast_detail.py": 1, "sports/lab/sources.py": 1, "sports/legacy.py": 1, "sports/line_vs_usual.py": 1,
    "sports/model/cal.py": 2, "sports/model/daily.py": 3, "sports/model/datasets.py": 1, "sports/model/fwd.py": 2,
    "sports/model/gradecheck.py": 1, "sports/model/gradecore_export.py": 2, "sports/model/nrm1.py": 1,
    "sports/model/shown.py": 1, "sports/model/sn1.py": 1, "sports/picks.py": 1, "sports/player_context.py": 1,
    "sports/research/proj_nfl_full.py": 1, "sports/research/proj_nfl_full_data.py": 1,
    "sports/research/results/storage_2026-10-24/measure.py": 1, "sports/research/two_way_walkforward.py": 1,
    "sports/scheduler.py": 1, "sports/snapshots.py": 1, "sports/storage_report.py": 1, "sports/store.py": 1,
    "sports/tests/fixtures/prefix_store_506d1ae.py": 1,
}
# The sites this change converted: they must stay on the helper.
CONVERTED = {"ml_eval.py": 3, "server.py": 4, "workspace_alerts.py": 1, "workspace_lol.py": 1}


def _unescaped_sites():
    found = Counter()
    for p in ROOT.rglob("*.py"):
        rel = p.relative_to(ROOT)
        if rel.parts[0] in SKIP_DIRS or set(rel.parts) & {"__pycache__", "node_modules"}:
            continue
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if UNESCAPED.search(line):
                found[rel.as_posix()] += 1
    return found


def test_every_read_only_open_is_escaped_or_pinned():
    found = _unescaped_sites()
    new = {f: n for f, n in found.items() if n > PINNED.get(f, 0)}
    assert not new, f"unescaped read-only sqlite URI (use sqlite_ro.ro_connect, or Path.as_uri() in sports/): {new}"
    for f in CONVERTED:
        assert not found.get(f), f


def test_converted_sites_use_the_helper():
    for f, n in CONVERTED.items():
        src = (ROOT / f).read_text(encoding="utf-8")
        assert len(re.findall(r"\bro_connect\(", src)) >= n, f
