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

Status: **PLAN ONLY. Not implemented. No Codex-owned file has been edited** (facts.py, store.py, history.py, collect.py,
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
