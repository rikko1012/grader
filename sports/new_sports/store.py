"""Append-only, bounded research store, separate from member and settlement databases."""
import hashlib
import json
import sqlite3
from contextlib import ExitStack, closing, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

from . import source_archive
from .catalog import NEW_SPORTS
from .history import number


def validate(row):
    if row.get('sport') not in NEW_SPORTS:
        raise ValueError('unknown expansion sport')
    for key in ('event_id','player_id'):
        if not str(row.get(key,'')).startswith(row['sport']+':'):
            raise ValueError('cross-sport identity')
    for key in ('start','observed_at','known_at'):
        dt = datetime.fromisoformat(str(row.get(key,'')).replace('Z','+00:00'))
        if dt.tzinfo is None:
            raise ValueError('timezone required')
    if row['known_at'] != row['observed_at']:
        raise ValueError('newly collected history cannot be backdated')
    if datetime.fromisoformat(row['observed_at'].replace('Z','+00:00')) <= datetime.fromisoformat(row['start'].replace('Z','+00:00')):
        raise ValueError('result cannot be observed before the game starts')
    context = row.get('context') or {}
    explicit_dnp = (row['sport'] in ('wnba', 'cbb') and row.get('source') == 'espn'
                    and row.get('scope') == 'full_game' and context.get('completed') is True
                    and context.get('did_not_play') is True and context.get('participation') == 'did_not_play'
                    and context.get('participation_source') == 'boxscore.players.statistics.athletes.didNotPlay')
    if not row.get('scope') or not isinstance(row.get('stats'), dict) or (not row['stats'] and not explicit_dnp) or any(number(x) is None for x in row['stats'].values()):
        raise ValueError('invalid stats')
    if explicit_dnp and row['stats']:
        raise ValueError('DNP must not create stat results')


def open_store(path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(path,timeout=5)
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('PRAGMA busy_timeout=5000')
    con.execute('CREATE TABLE IF NOT EXISTS observations (revision TEXT PRIMARY KEY, sport TEXT NOT NULL, player TEXT NOT NULL, event TEXT NOT NULL, scope TEXT NOT NULL, start TEXT NOT NULL, observed TEXT NOT NULL, payload TEXT NOT NULL)')
    con.execute('CREATE INDEX IF NOT EXISTS player_history ON observations(sport,player,start DESC)')
    con.execute('CREATE INDEX IF NOT EXISTS event_history ON observations(sport,event)')
    con.execute('CREATE INDEX IF NOT EXISTS revision_latest ON observations(sport,player,event,scope,observed DESC)')
    con.execute('CREATE TABLE IF NOT EXISTS coverage (source_event TEXT PRIMARY KEY, checked_at TEXT NOT NULL, player_rows INTEGER NOT NULL, problem TEXT)')
    return con


def coverage(path, source_event, observed_at, player_rows, *, missing="completed_event_without_stats",
             same_cbb_box=False, same_nhl_box=False):
    """Record gaps and positive transitions. A verified repeat has its own check receipt."""
    path = Path(path)
    with closing(open_store(path)) as con,con:
        if player_rows > 0 and ((same_cbb_box and path.parent.name == 'cbb')
                                or (same_nhl_box and path.parts[-2:] == ('nhl', 'history.db'))):
            # Use one locked check and leave an identical success alone. Even a
            # timestamp-only REPLACE changes the WAL read by every player's
            # history window. Never suppress a missing result or its recovery.
            con.execute('BEGIN IMMEDIATE')
            prior = con.execute("SELECT checked_at FROM coverage WHERE source_event=? "
                                "AND player_rows=? AND problem IS NULL",
                                (str(source_event), player_rows)).fetchone()
            if prior:
                try:
                    at, checked = (datetime.fromisoformat(x.replace("Z", "+00:00"))
                                   for x in (observed_at, prior[0]))
                    if at.tzinfo and checked.tzinfo and checked <= at:
                        return True
                except (ValueError, TypeError, AttributeError, OverflowError):
                    pass
        con.execute('INSERT OR REPLACE INTO coverage VALUES(?,?,?,?)',
                    (str(source_event),observed_at,player_rows,None if player_rows else missing))


def append(path, rows, max_mb=None):
    """Content-identical re-reads dedupe; corrections append. Never prune results."""
    if len(rows)>2000:
        raise ValueError('batch exceeds 2000 rows')
    path=Path(path)
    items=[]
    for row in rows:
        validate(row)
        row=dict(row)
        for key in ('start','observed_at','known_at'):
            row[key]=datetime.fromisoformat(row[key].replace('Z','+00:00')).astimezone(timezone.utc).isoformat()
        content={k:v for k,v in row.items() if k not in ('observed_at','known_at')}
        encoded=json.dumps(content,sort_keys=True,separators=(',',':'),allow_nan=False)
        if len(encoded)>32768:
            raise ValueError('observation too large')
        # A -> B -> A is a real correction too. Global content-only dedupe would
        # discard that last A and leave B incorrectly shown forever.
        revision=hashlib.sha256((encoded+'|'+row['observed_at']).encode()).hexdigest()
        items.append((encoded,(revision,row['sport'],row['player_id'],row['event_id'],row['scope'],row['start'],row['observed_at'],json.dumps(row,allow_nan=False))))
    with closing(open_store(path)) as con,con:
        if max_mb is None:
            from .history_capacity import limit
            max_mb = limit(path,"cbb" if items and all(item[1]=="cbb" for _, item in items) else "")
        con.execute('BEGIN IMMEDIATE')
        # Measure after opening/locking: schema/WAL creation and any preceding
        # writer must be included. Reserve index and WAL space for every new row
        # in this transaction; the on-disk size alone can lag uncommitted pages.
        # Live pages + WAL (ns-src-archive-1): rows sealed into segments free pages SQLite reuses; the file never shrinks.
        reserved=source_archive.live_bytes(con,path)
        before=con.total_changes
        # Previous revision over live + archived segments, so a re-read of a sealed group still dedupes.
        lookup=source_archive.Previous(con,path)
        for encoded,item in items:
            previous=lookup(item[1:5])
            if previous:
                if previous[1] > item[6]:
                    raise ValueError('cannot append a backdated history revision')
                prior={k:v for k,v in json.loads(previous[0]).items() if k not in ('observed_at','known_at')}
                if json.dumps(prior,sort_keys=True,separators=(',',':'),allow_nan=False)==encoded:
                    continue
            # Identical rereads need no extra history space. A full store must
            # still accept them without turning healthy source data into errors.
            required=3*(len(item[7].encode('utf-8'))+2048)
            if reserved+required>max_mb*1024*1024:
                source_archive.request(path)
                raise RuntimeError('research store capacity reached; archive before continuing')
            # OR IGNORE covered every revision while all history was live; a sealed revision is ignored the same way.
            if lookup.archived(item[0]):
                reserved+=required
                continue
            con.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?)',item)
            reserved+=required
        return con.total_changes-before


@contextmanager
def history_batch(*, reuse_nhl=False, reuse_cfb=False, reuse_vlr=False, vlr_sample=120):
    """Hold at most a main and split reader for one timed board build."""
    with ExitStack() as handles:
        opened = {}
        cached = {}
        windows = {}
        unstamped_nhl = {}
        relayed = {}
        split_path, split_at, split_room, split_pages = None, None, 0, {}
        pp_metrics = None
        pp_pages = None
        if sum(map(bool, (reuse_nhl, reuse_cfb, reuse_vlr))) > 1:
            raise ValueError("one sport per batch")
        reuse = "nhl" if reuse_nhl else "cfb" if reuse_cfb else "valorant" if reuse_vlr else None

        def snapshot(path, as_of):
            if path not in opened and len(opened) < 2 and path.is_file():
                if reuse_nhl:
                    # The member prime can open this WAL before the board
                    # cache runs. Retain the original DB identity even if
                    # the changing WAL header itself cannot be read.
                    try:
                        unstamped_nhl[path] = path.stat()
                    except OSError:
                        pass
                if reuse:
                    from . import nhl_sources
                    before = nhl_sources.start(path, sport=reuse)
                opened[path] = handles.enter_context(source_archive.history_snapshot(path))
                if reuse:
                    active = nhl_sources.open_window(path, before, opened[path])
                    if active is not None:
                        # Non-trimmed VLR windows hold every source revision.
                        # PP checks the last 200 maps, the delayed series 120.
                        # Both rerank the complete rows at their own cutoff.
                        if reuse_vlr and vlr_sample == 200 and active.sport == "valorant":
                            active.sample = 200
                        windows[path] = active
                        unstamped_nhl.pop(path, None)
            if path in relayed and path in windows:
                active = windows[path]
                stamp, at, _, priority = relayed[path][:4]
                if (active.wide and active.sample == 40 and active.con.in_transaction
                        and at == as_of and active.stamp == stamp):
                    # Keep the immutable primary roster even when a price
                    # prime replaces its hints or consumes the packed rows.
                    active.primary_priority = priority
            return opened.get(path)

        def prime_nhl(path, players, as_of, deadline):
            from . import nhl_window
            path = Path(path)
            roster = list(dict.fromkeys(players))
            group = roster[:nhl_window.MAX_PLAYERS]
            if reuse in (None, "nhl") and len(group) >= 24 and path not in cached and len(cached) < 2:
                con = snapshot(path, as_of)
                active = windows.get(path)
                cutoff = _instant(as_of)
                # Only the primary member pass sets up this same-build handoff.
                # An optional price pass must not schedule another cold batch.
                primary = split_path is not None and split_at == as_of
                if (primary and active is not None and active.complete_at is not None
                        and active.sport == "nhl" and path in read.nhl_board_marks):
                    # Owned by this primary batch. Never relay or persist the
                    # aggregate separately from the verified board frame.
                    active.board_marks = read.nhl_board_marks[path]
                cached[path] = (as_of, nhl_window.prime(con, group, cutoff, deadline, active, primary))
                if active is not None and active.wide:
                    # A later player in this same slate is just as important
                    # as an early one. Only one bulk result stays in memory.
                    nhl_window.prefetch_rest(active, roster[:active.limit], cutoff, deadline)

        def read(path, sport, player, limit=200, *, as_of=None, _cbb_events=None):
            nonlocal split_room
            path = Path(path)
            if sport == "nhl" and limit == 40 and path in cached:
                stamp, by_player = cached[path]
                if as_of == stamp and player in by_player:
                    return _unpack(by_player[player])
            con = snapshot(path, as_of)
            if sport == "nhl" and limit == 40 and path in relayed:
                stamp, at, packed, _ = relayed[path][:4]
                # A fresh, independently pinned snapshot must still match. Do
                # not trust the DB filename, game ID or cutoff by itself.
                active = windows.get(path)
                if (con is None or not con.in_transaction or active is None
                        or active.stamp != stamp or active.sample != limit):
                    relayed.pop(path)
                elif as_of == at and player in packed:
                    if pp_metrics is not None:
                        field = "nhl_reused_" + ("detail" if path.parent.name == "splits" else "box")
                        pp_metrics[field] = pp_metrics.get(field, 0) + 1
                    if pp_pages is not None and pp_pages.path == path:
                        return _unpack(packed.pop(player))
                    return _unpack(packed[player])
            if sport == "cbb" and _cbb_events and as_of and con is not None and con.in_transaction:
                return history(path, sport, player, limit, as_of=as_of, _snapshot=con, _cbb_events=_cbb_events)
            if con is not None and not con.in_transaction and reuse:
                # An interrupted read may have ended the snapshot. Go back
                # through the archive-aware reader for every cold miss.
                return history(path, sport, player, limit, as_of=as_of)
            if (sport == reuse and as_of and path in windows and limit == windows[path].sample
                    and isinstance(player, str) and player.startswith(sport + ":")):
                if (pp_pages is not None and path == pp_pages.path and pp_pages.at == as_of
                        and (path not in cached or cached[path][0] == as_of)
                        and player.startswith("nhl:nhl:")):
                    # A successful (or empty) prime only covers its own IDs.
                    # Count both retained batches against the existing cap.
                    carried = relayed[path][2] if path in relayed else {}
                    primed = cached[path][1] if path in cached else {}
                    batch = pp_pages.take(windows[path], player, _instant(as_of), carried, primed)
                    if batch is not None:
                        return _unpack(batch)
                    if not con.in_transaction:
                        return history(path, sport, player, limit, as_of=as_of)
                hit = windows[path].single(player, _instant(as_of))
                if hit is not None:
                    result = _unpack(hit)
                    # An interrupted primary split prime leaves its packed slots
                    # empty. Keep only complete single-player results recovered
                    # on that same transaction. No new reads or decoded copies.
                    if (split_room and path == split_path and split_at == as_of and hit
                            and path in cached and cached[path][0] == as_of and not cached[path][1] and con.in_transaction
                            and player in windows[path].priority and player not in split_pages):
                        from . import nhl_window
                        if len(split_pages) < min(nhl_window.MAX_PLAYERS, nhl_window.MAX_OBSERVATIONS // 40):
                            size = sum(len(payload) + len(stamp or "") + len(rev) for payload, stamp, rev in hit)
                            if size <= split_room:
                                split_pages[player] = hit
                                split_room -= size
                    return result
            return history(path, sport, player, limit, as_of=as_of, _snapshot=con)

        # Optional workload pages must use this same WAL transaction. For
        # segmented stores snapshot returns None and history() reads the union.
        read.rate_snapshot = lambda path: snapshot(Path(path), None)
        read.prime_nhl = prime_nhl
        if reuse_cfb:
            def cfb_fact_source(path, as_of):
                """Enable terminal-game checks only in the optional CFB price pass."""
                path = Path(path)
                con = snapshot(path, as_of)
                active = windows.get(path)
                if (con is not None and con.in_transaction and active is not None and active.wide
                        and active.sport == "cfb" and active.sample == 40):
                    if active.complete_at is None:
                        active.complete_at = {}
                    return active.stamp, active.complete_at, lambda: con.in_transaction
            read.cfb_fact_source = cfb_fact_source
        if reuse_nhl:
            read.nhl_board_marks = {}

            def collect_nhl_splits(path, as_of):
                nonlocal split_path, split_at, split_room
                from . import nhl_window
                split_path, split_at, split_room = Path(path), as_of, nhl_window.MAX_TEXT
                split_pages.clear()
            read.collect_nhl_splits = collect_nhl_splits

            def bind_nhl(pages, as_of, prices, metrics=None):
                """Move the primary batch's packed rows into ONE price pass.

                Never retain a reader, decoded row, identity, forecast or log.
                At most two existing 128-player prime results. A build owns
                its own dict, which is consumed even on a different cutoff.
                """
                nonlocal pp_metrics
                if prices:
                    pp_metrics = metrics
                    for path, item in pages.items():
                        if item[1] == as_of:
                            relayed[path] = item
                    pages.clear()
                    return
                pages.clear()
                for path, (at, packed) in cached.items():
                    active = windows.get(path)
                    if (at == as_of and active is not None and active.sample == 40
                            and opened[path].in_transaction and (packed or active.wide and active.priority)):
                        if not packed and path == split_path and split_at == at:
                            packed = split_pages
                        pages[path] = active.stamp, at, packed, active.priority, active.complete_at
            read.bind_nhl = bind_nhl

            def fact_source(path, as_of, pin=False):
                """Version and terminal IDs only. No new player queries."""
                path = Path(path)
                if pin:
                    snapshot(path, as_of)
                active = windows.get(path)
                if (active is None or active.complete_at is None or active.sample != 40
                        or not active.con.in_transaction or active.sport != "nhl"):
                    return None
                ready = dict(active.complete_at)
                relay = relayed.get(path)
                if relay and len(relay) == 5 and relay[1] == as_of and relay[0] == active.stamp and relay[4]:
                    ready.update(relay[4])
                return active.stamp, ready, lambda: windows.get(path) is active and active.con.in_transaction, active.con
            read.nhl_fact_source = fact_source

            def board_pin(path):
                """Only a same-file WAL already held by this NHL batch."""
                path = Path(path)
                origin = unstamped_nhl.get(path)
                con = opened.get(path)
                if not origin or not origin.st_ino or con is None or not con.in_transaction:
                    return None
                stat = path.stat()
                if (stat.st_dev, stat.st_ino) != (origin.st_dev, origin.st_ino):
                    return None
                identity = [str(path.resolve()), stat.st_dev, stat.st_ino]
                return identity, lambda: opened.get(path) is con and con.in_transaction, con
            read.nhl_board_pin = board_pin

            def primed_nhl(path, as_of):
                """Scheduling hints for this pass only. Never open or unpack a page."""
                path = Path(path)
                packed = cached.get(path)
                active = windows.get(path)
                if (not as_of or not packed or packed[0] != as_of or active is None
                        or not active.wide or active.sport != "nhl" or active.sample != 40
                        or not active.con.in_transaction):
                    return frozenset()
                return frozenset(pid for pid, rows in packed[1].items() if rows)
            read.primed_nhl = primed_nhl

            def before_interrupt(path, as_of):
                """Order hints only. Every result must still go through read()."""
                path = Path(path)
                active = windows.get(path)
                if (active and active.before_interrupt and active.sport == "nhl" and active.wide
                        and active.sample == 40 and path in cached and cached[path][0] == as_of
                        and active.con is opened.get(path) and active.con.in_transaction):
                    return active.before_interrupt.intersection(active.players)
                return frozenset()
            read.nhl_before_interrupt = before_interrupt

            def resident_nhl(path, as_of):
                """IDs for scheduling only. Never return a page or issue a player query."""
                path = Path(path)
                relay = relayed.get(path)
                if relay is None or relay[1] != as_of:
                    return ()
                # Use only an already open view. A changed file, segmented
                # archive or ended transaction gets no hints from the last pass.
                con = opened.get(path)
                active = windows.get(path)
                if (active is None or not active.wide or active.sample != 40 or con is None
                        or not con.in_transaction or active.stamp != relay[0]):
                    return ()
                return active.players.keys() | relay[2].keys()
            read.resident_nhl = resident_nhl

            def plan_nhl(path, players, as_of, deadline):
                nonlocal pp_pages
                from . import nhl_window
                pp_pages = nhl_window.PPReads(Path(path), players, as_of, deadline, pp_metrics)
            read.plan_nhl = plan_nhl

            def warm_nhl(path, player, *, as_of, period=False):
                """Use only source facts already in the current pinned view. No SQL on a miss."""
                path = Path(path)
                active = windows.get(path)
                if (active is None or active.sport != "nhl" or active.sample != 40
                        or not active.con.in_transaction or not isinstance(player, str)
                        or not player.startswith("nhl:nhl:")
                        or not as_of or (not period and path.parent.name != "nhl")
                        or (period and path.parts[-3:] != ("nhl", "splits", "history.db"))):
                    return None
                if path in cached:
                    at, packed = cached[path]
                    if period and at != as_of:
                        return None
                    if at == as_of and player in packed:
                        return _unpack(packed[player])
                # A window hit still rechecks import times and the cutoff.
                # Never fall through to Window.single or a new snapshot.
                if not active.wide or not active.players.get(player, "").startswith("w"):
                    return None
                packed = active.get(player, _instant(as_of))
                return _unpack(packed) if packed else None
            read.warm_nhl = warm_nhl

            def retry_nhl(path, player, *, as_of, deadline):
                """One direct read from the SAME pinned WAL view after a transient error.

                Never open a new view, trust partial data or wait on another writer.
                """
                import time
                con = opened.get(Path(path))
                if con is None or not con.in_transaction or time.monotonic() >= deadline:
                    return None
                wait = con.execute("PRAGMA busy_timeout").fetchone()[0]
                con.execute("PRAGMA busy_timeout=0")
                con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 512)
                try:
                    rows = history(path, "nhl", player, 40, as_of=as_of, _snapshot=con)
                    if con.in_transaction and time.monotonic() < deadline:
                        return rows
                finally:
                    con.set_progress_handler(None, 0)
                    con.execute(f"PRAGMA busy_timeout={int(wait)}")
            read.retry_nhl = retry_nhl
        if reuse_vlr:
            read.vlr_windows = windows.values()
        yield read
    # The DB snapshots must be closed before any filesystem writes.
    for active in windows.values():
        active.flush()


def _instant(as_of):
    if as_of is None:
        return None
    cutoff = datetime.fromisoformat(str(as_of).replace('Z','+00:00'))
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    return cutoff.astimezone(timezone.utc).isoformat()


def history(path, sport, player, limit=200, *, as_of=None, _snapshot=None, _cbb_events=None):
    """Latest correction per event/period, bounded; read-only requests do not create a DB."""
    if sport not in NEW_SPORTS or not player.startswith(sport+':'):
        raise ValueError('wrong sport/player')
    limit=max(1,min(500,int(limit)))
    if not Path(path).exists():
        return []
    cutoff = _instant(as_of)
    # Filter BEFORE ranking revisions. Otherwise a correction collected tomorrow
    # could either leak into yesterday's forecast or erase the original input.
    restriction = ' AND observed<=? AND start<?' if cutoff else ''
    params = (sport, player, cutoff, cutoff, limit) if cutoff else (sport, player, limit)
    # Live + archived segments (ns-src-archive-1); the SQL below is unchanged and ranks over the union.
    view = (nullcontext(_snapshot) if _snapshot is not None else
            source_archive.view(path,'history','sport=? AND player=?',(sport,player)))
    with view as con:
        imported = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
        availability = ('(SELECT i.imported_at FROM import_availability i WHERE i.revision=observations.revision)'
                        if imported else 'NULL')
        if cutoff and imported:
            restriction += (' AND NOT EXISTS (SELECT 1 FROM import_availability i '
                            'WHERE i.revision=observations.revision AND i.imported_at>?)')
            params = (sport, player, cutoff, cutoff, cutoff, limit)
        # The college receipt already names its games. Only narrow the active
        # database when *every* row fits the ordinary 500-row fallback. An
        # event restriction keeps all corrections in the same window partition.
        # Never filter by revision before eligibility and ranking.
        if (sport == "cbb" and cutoff and _snapshot is not None and con.in_transaction
                and _cbb_events and len(_cbb_events) <= 40
                and not con.execute("SELECT 1 FROM observations WHERE sport=? AND player=? LIMIT 1 OFFSET 500",
                                    (sport, player)).fetchone()):
            restriction += " AND event IN (" + ",".join("?" for _ in _cbb_events) + ")"
            params = (*params[:-1], *_cbb_events, limit)
        rows=con.execute('SELECT payload,imported_at,revision FROM (SELECT payload,start,revision,'+availability+''' AS imported_at,ROW_NUMBER() OVER
            (PARTITION BY event,scope ORDER BY observed DESC,rowid DESC) AS rn
            FROM observations WHERE sport=? AND player=?''' + restriction +
            ') WHERE rn=1 ORDER BY start DESC LIMIT ?', params).fetchall()
    return _unpack(rows)


def _unpack(rows):
    result=[]
    for payload, imported_at, revision in rows:
        row=json.loads(payload)
        # Read metadata only: preserve the canonical payload and its hash. A
        # forecast can now name the exact revision used, including corrections.
        row['_revision']=revision
        if imported_at:
            # Downstream feature receipts also need effective availability, even
            # when a caller requests today's history without an as_of cutoff.
            row['source_known_at']=row['known_at']
            row['imported_at']=imported_at
            row['known_at']=max(row['known_at'],imported_at)
        result.append(row)
    return result
