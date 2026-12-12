# Lossless archive plan for the Codex-owned new-sports stores (2026-12-11)

## Implementation status (ns-src-archive-1, branch claude/source-archive-1211)

Implemented + tested (synthetic stores, Windows), NOT enabled: `sports/new_sports/source_archive.py`, job
`new-sports-source-archive` behind `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE` (default OFF). Codex ACKed the hooks in store.py,
facts.py and the import path. Deviations from the plan text below:
- Segments live at `<sport dir>/archive/source/<store>/<store>-<seq>-<rand>.sqlite` (lock and manifest.jsonl in
  `<sport dir>/archive/source/`), not `<root>/archive/<sport>/`. A segment uses the live DDL verbatim (same table and index
  names) with the original rowids, so each reader's SQL runs unchanged on a union copy.
- Read-through: `source_archive.view` (store.history, facts.as_of, settle.event_rows, forecast.population_rows), `Previous`
  (store.append), `FactPrevious` (facts.append), `Revisions` (import_history _stage / _activate), `revision_at` (upload
  cursor). forecast.population_rows adopting it is ns-base-3 / NS-REL-3 (a registered model-artifact change).
- Caps measure live pages + WAL (store.append, facts.append, import_history._stage); a writer at its cap leaves a
  rotation request the job honours. scripts/github_sport_backfill.storage_check (collector side, never rotated) unchanged.
- Imported revisions are held unless corrected or `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_IMPORTED=1` (section 8);
  correct_availability refuses once imported revisions are archived. On Render the old (> 430 day) history rows arrive
  through the importer (backfill), so history rotation archives almost nothing until the owner makes that decision;
  pregame rotation is not affected.
- The section 9 rehearsal on a COPY of the real Render stores has NOT been run (synthetic 600 MB / 150 MB only).

## Independent review (Dec 11, claude/source-archive-1211) - read this before the rest

Found and fixed (tests in `sports/tests/test_new_sports_source_archive_1211.py`, section "independent review"):
1. **Tamper cache was unsound.** `_open_segment` cached "verified" per (path, mtime, ctime, size, inode). On Windows
   `st_ctime` is the creation time and every timestamp can be set back, so a same-size in-place change with restored
   timestamps was served from the cache IN THE SAME PROCESS (reproduced). Now:
   - Windows (dev only): every open re-hashes, through a handle that denies write and delete sharing and is held until the
     read closes, so the bytes hashed are the bytes read (a writer or a rename-over fails meanwhile).
   - POSIX (Render): a fingerprint (st_dev, st_ino, size, mtime_ns, ctime_ns) is cached only when mtime and ctime are 2 s
     older than the start of the hash (the "racy git" rule), and after every read the fingerprint is re-checked
     (`segment_changed`). Sound because ctime is the kernel's change time: any write / truncate / rename sets it to the
     current clock and no syscall sets it back.
   - Bounded residual risk (POSIX only): a change made by stepping the system clock back to the exact old ctime
     nanosecond, a raw block-device write, a filesystem with >= 2 s timestamp granularity, or a network filesystem serving
     cached attributes. Render's disk is ext4 (ns timestamps). `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_REHASH=1` turns the cache
     off (re-hash on every open) if that bound is not acceptable; its cost is in the RSS table (Windows column = REHASH).
   - The POSIX cache path was exercised here only through a model test (this host has no Linux); the Windows path ran
     for real. Rollout step 4 below (`--report` after the first rotation) exercises the real POSIX path read-only.
2. **Availability rowid reuse.** `import_availability` / `import_availability_corrections` are rowid tables; archiving
   their max-rowid row let the next import reuse that rowid, after which store.history, population_rows, event_rows and
   restore() all raised `UNIQUE constraint failed: import_availability.rowid` (reproduced). The aux max rowid now stays live
   (selection and the commit-time re-check).
3. **store.append vs a sealed revision.** `INSERT OR IGNORE` relied on the revision key across ALL history; after sealing,
   A@t re-appended after B@t (same observed) was inserted a second time and every later read of that player raised
   IntegrityError (reproduced). A sealed revision is now ignored exactly as before.
4. **Write failures** that used to escape as exceptions are refusals with nothing deleted: ENOSPC / SQLITE_FULL while
   writing the .tmp segment (`segment_write`), on the rename (`segment_rename`), inside the live transaction
   (`live_commit`, rolled back). A torn mirror line no longer swallows the next one; a failed `committed` mirror line
   (after the live commit) or verify-cursor write is reported, not raised (recover() re-mirrors).
5. **No staged rollout existed** (`run()` rotated every sport and both stores). `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_ONLY`
   is now REQUIRED: flag ON with an empty list rotates nothing; unlisted directories are never locked, recovered or touched.
6. **Read-only count report** for Render: `python -m sports.new_sports.source_archive --report [--digest] [--only <sport>]`.

Per consumer, hot-only vs archived (evidence):
- forecast (store.history incl. as_of, population_rows every mode), settle (event_rows), shadow (uses exactly those
  three reads): byte-identical outputs in `test_rotation_is_byte_identical_for_every_reader_and_lossless`; rowid / revision
  order kept (original rowids in segments, max rowid stays live, aux max rowid stays live - review fix 2).
- import (`import_history.merge`) and handoff (goes through merge): re-import of sealed revisions is a no-op, conflicts
  still refuse (`test_reimport_of_archived_revisions_is_a_noop...`; bench: 1,000 sealed re-imported -> 0 added).
- store.append / facts.append (collectors write only through these): dedupe and backdating refusal against sealed groups,
  OR-IGNORE parity for a sealed revision (review fix 3).
- upload_sport_history: rows at or above the upload cursor never leave (`test_upload_cursor_keeps_working...`); the
  rowid-cursor audit test lists every reader.
- backfill_integrity (scripts/backfill_integrity.py): runs on the collector-side backfill copy, hashes every file and counts
  rows per file; with segments present it lists them as additional SQLite files (sum of counts = rows before). It has no
  row-count or date threshold, so sealing cannot flip it.
- readiness.database: hot-only and says so (`scope: hot_store_only`). Its only problem flags are sqlite_integrity,
  cross_sport_identity, empty_history (cannot fire: the max rowid stays live) and invalid_sampled_payload (samples the
  newest 1,000 rowids, which are hot). `observations` and `earliest_start` drop / move forward after sealing: informational
  numbers only, no consumer thresholds them (grep: readiness is not imported by any job).

Hot-only by design (not read-through; equivalence NOT claimed): `readiness.database` (labelled `scope: hot_store_only`;
its counts drop by the archived rows, the max rowid stays live so `empty_history` cannot fire), the dry-run count in
`correct_availability` (refuses to apply once anything imported is archived), `scripts/github_sport_backfill.storage_check`
and `scripts/upload_sport_history.py` (collector side; the job never runs there; rows at/above a cursor are never sealed).

Flag OFF: with no archive every reader is byte-identical to origin/main (store.history incl. as_of, population_rows in
every mode, event_rows, facts.as_of: one sha256 over all outputs on the fixture store, equal on both trees). What ships
with the flag OFF regardless: the read-through hooks (a no-op without segments), caps measured as live pages + WAL
(slightly more permissive than file size: freelist pages no longer count), and a `rotation-requested` marker file when a
writer hits its cap.

Rules for operators:
- Back up the live DB FIRST (SQLite online backup API), THEN the archive folder. Live-then-archive leaves at worst an
  orphan segment that recover() removes (tested: reads identical, totals equal). Archive-then-live can list a segment the
  backup lacks: recovery reports it missing and every read fails closed (tested) - restore would need the newer archive.
- Never `VACUUM` / `VACUUM INTO` history.db (it may renumber rowids of a table without INTEGER PRIMARY KEY; readers and the
  rowid cursors depend on them). Use the backup API.
- Never open a live DB with `immutable=1`; read it with `mode=ro` (a mode=ro open of a WAL store may create an empty -wal
  and the -shm, like every reader does). Segments are always opened `mode=ro&immutable=1` by the code.
- The union copy is a private SQLite temp database (`sqlite3.connect("")`): on Linux it lives in SQLITE_TMPDIR / TMPDIR /
  /var/tmp / /usr/tmp / /tmp (first writable). Check on Render that it is disk, not RAM (step 1 below).

### Measurements (review bench, Dec 11; Windows host, stores on a spinning D: disk)

Bench store (synthetic WNBA, built with the real writers): history.db 2.2 GB (274,287 observations + 8,000
import_availability rows) and pregame.db (159,263 facts). After rotation: 18 history segments, 1.4 GB (166,629 rows + 4,860
availability rows sealed; 107,658 hot) and 4 pregame segments, 153 MB (146,576 sealed; 12,687 hot). Every consumer ran
as a fresh process; peak RSS from the OS peak working set (base ~27 MB = interpreter + imports); temp = peak size of the
process's own TMP/SQLITE_TMPDIR. "rehash" = every segment open re-hashes the whole file (Windows behaviour and
`..._REHASH=1`); "cache" = the POSIX fingerprint cache, simulated (one hash per segment per process).

| consumer (path) | hot only: RSS MB / s | archived, rehash: RSS / s | archived, cache: RSS / s | temp MB hot / arch |
|---|---|---|---|---|
| store.history (forecast input, 3 players) | 36.7 / 10.5 | 46.0 / 35.6 | 46.3 / 1.3 | 4 / 12 |
| store.history as_of (settle / shadow) | 37.8 / 1.1 | 48.8 / 3.4 | 48.8 / 1.3 | 6 / 10 |
| preview (8 players, member preview) | 68.9 / 91.3 | 78.2 / 279.1 | 79.3 / 4.9 | 4 / 12 |
| population_rows, live T (forecast prior) | 945.4 / 209 | no segment opened (measured: 0 of 18 opened, live connection yielded, 0.04 s); the rest is the reader's own query | - | 504 / - |
| population_rows, T-600 d (whole window archived) | 945.3 / 428 | union build alone (temp on SSD): 86 MB / 331 s, 251,494 rows, temp 2.0 GB, 5.6 GB written; full call not completed (HDD temp: stopped at the 1 h timeout) | - | 504 / 2,030 |
| settle.event_rows (3 events) | 29.8 / 56.4 | 31.7 / 698.7 | 31.2 / 1.8 | 0 / 0 |
| facts.as_of (pregame, 3 ids) | 29.1 / 1.1 | 30.6 / 2.0 | 30.3 / 0.15 | 0 / 0 |
| revision_at (archived revision) | - | 30.0 / 0.22 | 30.4 / 0.22 | 0 |
| counts --report (all stores, check) | - | 42.7 / 41.8 | 42.4 / 9.5 | 0 |
| verify_all (every segment, row by row) | - | 42.1 / 8.1 | - | 0 |
| store.append (correction to a sealed group + new row) | 29.5 / 1.6 | 31.0 / 2.6 | 31.2 / 1.2 | 0 |
| facts.append | (hot store over cap: refused before the read) | 29.9 / 1.6 | 30.3 / 0.18 | 0 |
| import_history.merge (1,000 sealed revisions re-imported = no-op + 1,000 new) | 62.5 / 21.4 (2,000 new) | - | 79.6 / 28.2 (added 1,000: sealed ones ignored) | 13 / 4 |
| maintain() = the job: recover, rotate up to 4 segments, verify 1 (fresh 2.2 GB copy) | - | 60.3 / 223 (rotated, inside the 240 s budget; scheduler cap 200 MB) | - | 3 |
| restore() (offline rehearsal) | 35.4 / 186 (HDD target) | 32.4 / 90.7 to an SSD target (HDD target: stopped after 20+ min) | - | 21 / - |
| rotate(), 50k-row candidate scan, no candidates | - | 7.0 s (SSD copy; 500 s on the HDD) | - | - |

Reading the table:
- RSS is bounded by the reader, not the archive: the archive adds 1-17 MB (59 MB for the worst-case union build; the union is a disk-backed temp DB with an
  8 MB page cache; rows are streamed cursor -> executemany). At bench scale the comparison is of result counts (identical for every consumer that completed); content equivalence
  per consumer is proven by the fixture tests (byte-identical outputs hot vs archived).
- `population_rows` peaks at ~945 MB **with or without the archive**: it is the reader's own `fetchall()` of up to 60,000
  JSON payloads (pre-existing on origin/main, unchanged here). The bench pads payloads to ~8 KB, so this is not a
  production figure (the scheduler comment records 241 MB at 54.6k real-size rows); it is not an archive regression.
- Rehash cost is real: every open hashes the full segment (store.history 1.3 s -> 36 s, event_rows 1.8 s -> 699 s on this
  disk). Keep the POSIX cache on Render; `..._REHASH=1` is an emergency setting, not a steady state.
- **Flag-ON scaling limit:** the fingerprint cache lives in one process, and every scheduler job is a fresh process.
  Only population_rows prunes segments by time; store.history, event_rows and facts.as_of probe every segment of the
  store, so the FIRST read of a sport in each process hashes that sport's whole archive once (the "cache" column is
  exactly that: one hash of every touched segment, here from a warm OS file cache, ~1 s per 1.4 GB). A shadow run every
  300 s therefore re-hashes each read sport's archive every 300 s. Fine at one sport / one table; before widening to
  every sport, measure the shadow job's wall time on Render, and if needed persist verified fingerprints (POSIX only)
  or add key-range pruning for player / event lookups.
- Worst case is a read at an OLD time (population_rows with T far back, e.g. a replay with a supplied clock): the union
  copies the whole 400-day window (2 GB temp, ~5.5 min here, 2.8x write amplification; likely cause, not measured: the
  revision primary-key B-tree being maintained while rows arrive in rowid order). Live forecasting never pays it (pruned, measured above).
  Possible later optimisation (not done; performance only): build the union with a larger cache or add the unique
  index after the copy.
- Restore rehearsal at scale (archived bench store -> SSD target): 90.7 s, 32 MB; quick_check ok; 275,289 observations +
  9,000 availability rows restored = hot + every segment, and the per-table order-independent row digest equals the
  `--report --digest` digest of hot + segments for all three tables. With the target on the spinning disk it was
  stopped after 20+ min (random B-tree inserts): run the rehearsal to SSD. It is never on the job path.
- Rotation on this disk: ~30-60 s per 83 MB segment. A run with nothing eligible scans one 50,000-row window
  (SCAN_ROWS) per call: 6-7 s on SSD (profiled: all of it is the window read), 500 s on the spinning disk. Render
  persistent disks are assumed SSD-backed (unverified: rollout step 1 times `--report`, which does the same reads); if a run ever approaches the 240 s budget, lower SCAN_ROWS. Convergence after a big backlog takes several
  runs (one window per run), which is by design (bounded work per run).
- On Render, read the job's peak RSS from the scheduler log of the first rotation before widening beyond one store.

### Staged rollout (flag stays OFF until the owner flips it; no Render write in any check)

All commands run in the **scout-sports-api** Shell (not cs2-scout), from the repo root. Steps 1, 2, 4, 6 are READ-ONLY.
`--report` takes no lock, runs no recovery and writes nothing (live DB `mode=ro`, segments immutable).

1. Read-only pre-checks:
   ```
   python -c "import tempfile,os;print(tempfile.gettempdir(),os.environ.get('SQLITE_TMPDIR'),os.environ.get('TMPDIR'))"
   df -h /tmp /var/tmp "$(python -c 'from sports.config import DATA_DIR;print(DATA_DIR)')"
   time python -m sports.new_sports.source_archive --report --digest > /tmp/srcarch-before.json; echo exit=$?
   ```
   Keep `/tmp/srcarch-before.json` (per sport and table: `hot`, `total`, `rows_digest`; `segments` = 0). The temp dir must be
   a disk with free space >= the largest sport's history.db (worst case: population_rows at an old T copies a 400-day
   window).
2. Back up (live first, then archive): copy each `<sport>/history.db` and `pregame.db` with the online backup API to a
   backup location, then the (empty) `archive/` folders. (Owner action; this is the restore point.)
3. Enable for ONE sport and ONE table (owner, Render env): `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE=1`,
   `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_ONLY=<sport>:pregame` (pregame first: no availability decision involved). Leave
   `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_IMPORTED` unset. The job rotates only when that store is at >= 80 % of its cap or a writer
   asked for it.
4. Verify after the first `rotated` outcome (read-only):
   ```
   python -m sports.new_sports.source_archive --report --digest --only <sport> > /tmp/srcarch-after.json; echo exit=$?
   python - <<'EOF'
   import json
   b, a = json.load(open('/tmp/srcarch-before.json')), json.load(open('/tmp/srcarch-after.json'))
   for sport, stores in a.items():
       for s, v in stores.items():
           ok = (v['total'] == b[sport][s]['total'] and v['rows_digest'] == b[sport][s]['rows_digest']
                 and v['archived_in_segments'] == v['archived_manifest'] and not v['verify_problems'])
           print(sport, s, 'OK' if ok else 'MISMATCH', v['hot'], v['archived_manifest'], v['total'])
   EOF
   ```
   Every line must say OK: hot + archived == before per table, the same row digest, segment rows == manifest rows,
   verify clean. (Rows written between the two reports change `total`/`rows_digest`; take the before-report right before
   enabling, or compare the archived rows' digest by restoring on a copy.) Also spot-check readers on that sport:
   `python -c "from sports.new_sports import facts;print(facts.as_of('<DATA_DIR>/new_sports/<sport>','<sport>','event','<id>','<iso now>'))"`.
5. Widen one step at a time, repeating step 4 each time: `<sport>:history` (only after the owner's section 8 decision -
   without `..._IMPORTED=1` imported revisions stay hot), then further sports, then `*`.
6. Rollback: unset `SCOUT_NEW_SPORTS_SOURCE_ARCHIVE` (or empty `..._ONLY`). Readers keep reading through existing
   segments; nothing needs to move back. `--report` stays the health check.

(Original plan text, written before the implementation:) Status: **PLAN ONLY. Not implemented. No Codex-owned file has been edited** (facts.py, store.py, history.py, collect.py,
quotes.py, offers.py are unchanged on this branch). Codex owns the code and decides the implementation. This plan reuses the
protocol already implemented and tested for the shadow runner's own receipt stores in `sports/new_sports/receipt_archive.py`
(ns-archive-1, tests in `sports/tests/test_new_sports_receipt_archive_1211.py`). Treat that module as the reference pattern,
not as code to import blindly: the two stores below have different readers, and their as-of semantics are stricter.

Hard rule, unchanged: **no source row is deleted before (1) its segment has been read back and verified row by row and
(2) the restore rehearsal in section 9 has passed on a copy of the real store.**

## 1. The two stores

| store | file | writer cap today | table(s) | row identity | tie-break used by readers |
|---|---|---|---|---|---|
| pregame facts | `<root>/<sport>/pregame.db` (facts.py) | `MAX_BYTES` 128 MiB; file + WAL size; `append` raises `pregame capacity reached; archive required` | `facts(id INTEGER PRIMARY KEY, sport, kind, object_id, known_at, digest, payload)`, index `fact_latest` | `id` (explicit INTEGER PRIMARY KEY, no AUTOINCREMENT) | `ORDER BY known_at DESC, id DESC` |
| research history | `<root>/<sport>/history.db` (store.py) | `append(max_mb=512)`; file + WAL size; raises `research store capacity reached; archive before continuing` | `observations(revision TEXT PRIMARY KEY, sport, player, event, scope, start, observed, payload)` (a rowid table), `coverage`, and the importer's `history_imports`, `import_availability`, `import_availability_corrections`, `history_import_pending`, `history_import_pending_batches` | `revision` | `ORDER BY observed DESC, rowid DESC` (**rowid is load-bearing**) |

Both caps measure FILE size. A DELETE does not shrink an SQLite file (pages go to the freelist and are reused), so after an
archive the writers would still refuse. Either the caps move to live pages,
`(page_count - freelist_count) * page_size + WAL`, as receipt_archive.live_bytes does, or the file is VACUUMed. **VACUUM is
not allowed on history.db**: it may renumber the rowids of a table without an INTEGER PRIMARY KEY, and readers break ties on
rowid, as does the GitHub upload cursor (section 2). So the cap change is part of the work. It is a change to store.py,
facts.py and scripts/github_sport_backfill.py `storage_check`.

## 2. Every reader and writer affected (grep at this commit)

pregame.db
- Writer: `facts.append` called from `discover.py:50` (events) and `discover.py:76` (rosters), and from
  `esports_discover.py:61-62` (esports events and rosters). Its previous-version lookup (dedupe by digest plus the
  backdating refusal) reads the LATEST row per (sport, kind, object_id).
- Reader: `facts.as_of(directory, sport, kind, object_id, at)`, the latest version with `known_at <= at`. No production
  caller exists at this commit (discover.load reads the calendar/roster JSON). It remains the as-of API and must stay exact.
- Capacity: `scripts/github_sport_backfill.py:27` `storage_check` (file size, 128 MiB) and facts.py `MAX_BYTES`.

history.db
- Writers:
  - `store.append`, from `collect.py:133`. Its dedupe and backdating check reads the latest revision of
    (sport, player, event, scope).
  - `store.coverage`, from `collect.py:138`.
  - `import_history.merge` (`_stage`, `_activate`, `_stamp`), from `handoff.drain` (`handoff.py:150`). Its conflict checks
    read `observations WHERE revision=?`.
  - `import_history.correct_availability` (manual, flag-gated).
- As-of readers (all three apply `observed <= T`, `start < T`, and `NOT EXISTS import_availability.imported_at > T`, then
  rank `ROW_NUMBER() OVER (PARTITION BY ... ORDER BY observed DESC, rowid DESC)`):
  - `store.history(path, sport, player, limit, as_of=)`, from `forecast.py:568` (strict as-of), `forecast.py:570`
    (replay mode), and `preview.py:64` (current read, into `research.card`).
  - `forecast.population_rows` (`forecast.py:275-315`): sport-wide, start window of POPULATION_DAYS = 400 days,
    POPULATION_LIMIT = 60,000.
  - `settle.event_rows` (`settle.py:145-180`): one event, as of settle time.
- Current reads: `store.history` without `as_of`, which feeds `research.card` and `preview.build`. These also report the
  effective `known_at = max(known_at, imported_at)`.
- Upload cursor: `scripts/upload_sport_history.py:36-60` (GitHub runner, collector-side copy). It resumes from
  `{'rowid', 'revision'}` and REFUSES when the revision at that rowid changed. Rotation must never run on a collector-side DB
  that is still uploading, or that cursor breaks. Render-side rotation does not touch it.
- Capacity: `scripts/github_sport_backfill.py:27` (512 MiB) and `store.append(max_mb)`.
- Not affected: `sports/assistant/tools.py:377`. It calls a different `store` module (the existing four sports).

## 3. What may leave the live file

Closed rows only, older than an age floor. Everything a live forecast, settlement or writer needs stays hot.
- history.db: observations with `start` older than **POPULATION_DAYS + 30 = 430 days** (forecast populations never reach
  them), together with every revision of the same (sport, player, event, scope) group. Groups are archived whole. A correction
  that arrives later is a new live row, and the readers rank over the union (section 4). Never archived:
  - the max-rowid row, so SQLite never reuses a rowid;
  - any revision whose `import_availability.imported_at` is the ns-import-2 `UNSTAMPED` sentinel;
  - anything in `history_import_pending*`, `history_imports` or `coverage`.
- pregame.db: versions superseded by a later version of the same (sport, kind, object_id) and with `known_at` older than
  N days (proposal: 60). **The latest version of every object stays live**, so `facts.append`'s dedupe and backdating check
  stays a live-only read. The max `id` row stays live (no AUTOINCREMENT).

## 4. Available-at read-through (exactness requirement)

For every reader R and every instant T: R(T) on live plus segments must be byte-identical to R(T) on the unarchived store.
- One read transaction on the live DB takes the manifest AND the live rows from the same snapshot. Rows move together with
  their manifest entry (section 6), so each row is seen exactly once: live, or in a segment that this snapshot's manifest
  lists.
- Segments are attached read-only and immutable (`file:...?mode=ro&immutable=1`). The reader queries a UNION ALL of
  `main.observations` and each relevant segment's `observations`, using the ORIGINAL rowid (stored as a column) as the
  tie-break. The ranking (`ROW_NUMBER ... ORDER BY observed DESC, rowid DESC`) runs over the union, never per part.
  Otherwise a live correction and its archived original would both survive.
- `import_availability` (and `import_availability_corrections`) rows of archived revisions move INTO the same segment. The
  reader's `NOT EXISTS (... imported_at > T)` and the effective-known_at subquery run over the union of live and segment
  availability rows.
- Segment choice: `population_rows` filters start >= T - 400 d, so only segments whose start range overlaps are attached.
  `event_rows` needs the segment covering the event start. `store.history` (latest 500 by start) walks segments
  newest-first and stops once 500 group-winners are collected. SQLite attaches at most 10 databases by default, so segments
  are yearly (or consolidated) and the reader attaches only those it needs.
- Writers that look up existing rows must read through as well. Otherwise a re-collected or re-imported archived row comes
  back as a NEW revision with a NEW availability:
  - `store.append`'s latest-revision lookup, for groups that have archived revisions;
  - `import_history._stage` and `_activate`'s `revision=?` conflict and existence checks (import_history.py is Claude's
    file; that change is mine to make when Codex's read-through API exists);
  - `facts.append` needs no read-through, because of the keep-latest rule in section 3.

## 5. Immutable manifest and checksums

- Segment file: `<root>/archive/<sport>/history-<YYYY>-<seq>.sqlite` (or `pregame-...`). It is written with a rollback
  journal (no WAL), fsynced, renamed from `.tmp-...`, and never opened for writing again.
- Manifest entry, appended to an append-only `archive_manifest` table INSIDE the live DB (UPDATE/DELETE blocked by
  triggers), with a JSONL mirror at `<root>/archive/<sport>/manifest.jsonl` that is reconciled from the table and never
  rewritten. Fields:
  - `segment_id`, `store`, `table`, `file`;
  - `rows` (observations) and `availability_rows`;
  - `key_range` (rowid lo/hi, start lo/hi, observed lo/hi);
  - `sha256` (file bytes), `bytes`;
  - `rows_sha256`, the sha256 of the concatenated per-row hashes in rowid order. The per-row hash is sha256 of canonical
    JSON `[rowid, *columns]`;
  - `columns`, `created_at`, `version`.
- Verification:
  - read back after sealing (count plus every per-row hash, against hashes computed from the live rows);
  - re-hashed in the delete transaction (the live rows are unchanged and present);
  - re-hashed round-robin, one segment per run, afterwards. A mismatch stops writers as storage corrupt and is never
    repaired silently.

## 6. Rotation and interrupted-rotation recovery

Same steps as receipt_archive.rotate (tested with a real `os._exit` at every step):
1. Select candidates, read-only and bounded (rows / bytes / a scan cursor).
2. Check the disk reserve (section 7). Refuse without writing anything.
3. Seal to a `.tmp` file, fsync, rename.
4. Read back and verify. On a mismatch, delete the segment file; nothing else changes.
5. ONE live transaction:
   - re-hash the live rows;
   - insert the manifest entry;
   - delete the observations AND their `import_availability` / corrections rows;
   - COMMIT.
   If a table has a no-delete trigger, drop it and re-create it from its stored SQL verbatim inside the same transaction.
6. Append the mirror line. Run `wal_checkpoint(TRUNCATE)`.

Recovery runs before every writer cycle (collector, importer, rotation):
- remove `.tmp` files;
- remove any segment with no manifest entry in the live DB. It is an interrupted rotation: its rows were never deleted,
  because the delete and the manifest commit together;
- reconcile the mirror;
- report any manifest-listed file that is missing or the wrong size as `segment_missing` and stop.

Open the live DB read-write first, so that a rollback-journal DB with a hot journal is rolled back before read-only readers
open it. Never delete a segment when the live DB itself is missing.

## 7. Disk-reserve calculation

```
segment_est   = sum(len(payload) + 200) x 1.3           # measured 1.25x (page slack + segment index), ns-archive-1 bench
need          = 2 x segment_est + RESERVE
RESERVE       = import_history.RESERVE_BYTES = 2 GiB     # the same /data disk also takes history imports
refuse unless shutil.disk_usage(<root>/archive).free >= need
```

The 2x covers the sealed segment itself plus the live store's WAL growth from the delete transaction (about the deleted
pages). The read-back does not copy. The segment's index adds roughly 5-25% over the payload. The live file does not shrink:
its freed pages are reused, so the archive costs **segment bytes on top of a live file that stays at its high-water mark**.
Measured on the receipt store: 150k rows / 629 MB -> 3 segments of about 81 MB. The live pages dropped 629 -> 381 MB and the
file stayed 629 MB.

Render /data (20 GB) budget, conservatively: history.db 7 sports x 512 MiB live, plus segments for the rotated history
(about 1x the archived bytes, which grows), plus pregame 7 x 128 MiB, plus the 2 GiB import reserve. A segment-store size
report (sum of manifest `bytes`) is added to `storage_check` next to the live caps.

## 8. Interaction with import_availability and replay receipts

- `imported_at` moves VERBATIM into the segment with its revision and is never re-stamped. The ns-import-2 rule (T is
  sampled after the ACTIVATE COMMIT) is preserved because rotation never touches UNSTAMPED rows.
- `import_availability_corrections` rows travel with their revision. `correct_availability` (manual, flag-gated, and never
  run live) only shifts LIVE uncorrected rows. **Rotation is refused while any imported revision older than the publication
  fix is uncorrected**: segments are immutable, so a later correction could not reach them. The owner decides on the
  correction (apply, or declare none needed) before rotation is enabled.
- Forecast receipts (`forecast-receipts.db`) record `_revision` ids, a population fingerprint and `inputs_hash`. A
  rotation-equivalence test recomputes `forecast.forecast_from_history` for a sample of stored receipts (same offer, same
  identity proof, same `forecast_at`) before and after rotation, and requires an identical `inputs_hash` and output.
  Settlement receipts record revision ids and `observed_at`. `settle.event_rows` before and after must name the same
  revisions.
- The importer's conflict and existence checks read through (section 4). A re-import of an archived revision is then a
  no-op, not a second copy with a new availability.

## 9. Restore rehearsal: required before ANY deletion in production

On a COPY of each real store (taken with the SQLite backup API, read-only on the source):
1. Rotate everything eligible into a scratch archive directory.
2. **Reader equivalence.** Compare against the unarchived copy; everything must be byte-identical:
   - `store.history` for every player at `as_of` in {none, each month end over 2 years, 10 random instants};
   - `population_rows` per sport at the same instants;
   - `event_rows` for 200 random events;
   - `facts.as_of` for every object at its version boundaries plus or minus 1 second.
3. **Full restore.** Rebuild one DB from live plus all segments, inserting with the original rowids and ids. The multiset of
   per-row hashes and the `import_availability` rows must equal the original copy, and `PRAGMA integrity_check` must be ok.
4. **Crash test.** Kill at every step on the copy (as in test_new_sports_receipt_archive_1211). Nothing is lost or
   duplicated, and recovery is clean.
5. **Measure** time and peak RSS per segment on the real-size copy under the scheduler's job cap.
6. **Replay receipts.** Run the section 8 equivalence on stored forecast and settlement receipts.

Only after 1-6 pass:
- deletion is enabled behind a flag, default off;
- the first production rotation is ONE segment, followed by a full verify;
- the copy plus the rehearsal report are kept until a second rotation has also verified.

## 10. Sequencing and ownership

1. Codex: cap measure to live pages (facts.py, store.py, github_sport_backfill.storage_check). No behaviour change below the
   cap.
2. Codex: read-through readers (store.history, store.append lookup, facts.as_of), plus a reusable union query helper.
   population_rows and event_rows are in my files (forecast.py, settle.py). **Editing forecast.py changes ARTIFACT_SHA256**
   (it hashes its own source). So forecast.population_rows must instead call a Codex-side read-through helper. Adopting it is
   a registered model-artifact change (a new ns-base version and registration), or the helper must be injected without
   editing forecast.py. Decide this before step 4.
3. Claude: import_history read-through conflict checks.
4. Rehearsal (section 9) on copies. Report.
5. Owner: decide the availability correction, then enable rotation (flag) and run one segment plus verify.

Limitations of this plan: no exact-visibility claim for collector capture timestamps (they are received-at). The read-through
cost on large unions (store.history over many segments) is estimated, not measured.
