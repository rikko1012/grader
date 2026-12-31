"""Single-writer, atomic research directory publication in idle import slots.

SPORTS_RESEARCH_TURNS_1231 ("1" by default). "0" = the former order: role averages always first, research from what is
left of their 27 seconds, a plain round of the sports, and every failed build only "pending".
On: role averages and research take turns at going first (own_turn), and inside research the sport that waited longest
goes first, counted from its file or its last attempt, whichever is later. A file that readers still use but lose soon
(_soon) goes before all of them, also between its own steps; after RUSH such turns another sport has one. Both turns are on
disk (first, turns.json) BEFORE the work starts, so a build cut by a restart or a kill has had its turn and the next sport
follows.
Reasons in turns.json and in the job summary: time, size, archive, bad_row, storage, skipped_memory, no_file, no_players,
interrupted (a stop during the build), step (one of several turns of a large league, research_steps), error.
"""
import json
import math
import os
from pathlib import Path
import threading
import time

from offer_contracts.research import MAX_BYTES, pack

from . import config, flags, role_publish


SPORTS = role_publish.SPORTS
_WRITER = threading.Lock()
FULL = 24                       # seconds; with less, or behind another sport, a build that ran out keeps its place
LAST = 18 * 3600                # from this age on a file still in use goes first (_soon)
RUSH = 3                        # turns in a row that such files may take from the others
RETRY = 900                     # a build that failed for its own reason is not repeated on every pass


class _Pressure(RuntimeError):
    pass


def _rss_mb():
    """Production is Linux. Use the scheduler's unit without importing the scheduler."""
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576
    except (OSError, ValueError, AttributeError, IndexError):
        return None


def diagnostics(report, skipped=None):
    """Admin job summary. Only the timestamp of each last successful atomic publish."""
    root = folder()
    published = {}
    for sp in SPORTS:
        try:
            published[sp] = int((root / (sp + ".json")).stat().st_mtime)
        except OSError:
            pass
    return {"at": int(time.time()), "state": skipped or ("checked" if report else "no_attempt"),
            "attempts": report, "published_at": published, **({"last": _last()} if turns_on() else {})}


def folder():
    return Path(config.DATA_DIR) / "research-120d"


def turns_on():
    return os.environ.get("SPORTS_RESEARCH_TURNS_1231", "1") != "0"


def own_turn():
    """Whether research goes before role averages in this idle pass. The two alternate, whatever became of the last pass."""
    path = folder() / "first"
    try:
        mine = path.read_bytes() == b"roles"
    except OSError:
        mine = False
    path.parent.mkdir(parents=True, exist_ok=True)
    role_publish._write(path, b"research" if mine else b"roles")
    return mine


def _ledger():
    """{sport: {turn, result, at, ...}}. An unreadable file starts a new round; it never stops the publisher."""
    try:
        path = folder() / "turns.json"
        doc = json.loads(path.read_bytes()) if path.stat().st_size <= 16384 else {}
        return {sp: row for sp, row in doc.items() if sp in SPORTS and isinstance(row, dict)
                and type(row.get("turn")) in (int, float) and math.isfinite(row["turn"])}
    except (OSError, ValueError, AttributeError, RecursionError):
        return {}


def _keep(ledger):
    role_publish._write(folder() / "turns.json", json.dumps(ledger, separators=(",", ":")).encode())


def _last():
    """The last attempt of every sport, for the admin job summary. One that started and never ended was cut by a stop."""
    return {sp: {k: "interrupted" if row[k] == "started" else row[k]
                 for k in ("at", "result", "seconds", "mb") if row.get(k) is not None}
            for sp, row in _ledger().items() if row.get("at")}


def _soon(path, now):
    """A file that readers still use but lose soon: snapshot() here and research_index on the web both stop at 24 h.
    Why 18: files are renewed from 3 h on, so in a healthy job none gets this old and the order stays the plain one. Six
    hours hold some 36 research turns when one comes every 10 minutes, 27 of them for these files, and a large league
    needs several. A file older than 24 h has no privilege: nobody sees it, so its wait costs no reader anything more."""
    try:
        return LAST <= now - path.stat().st_mtime < role_publish.EXPIRY
    except OSError:
        return False


def _rushed(ledger):
    """Turns that files near their end took since another sport had one."""
    return sum(row["rush"] for row in ledger.values() if type(row.get("rush")) is int)


def _queue(ledger, now):
    """Files near their end first, the oldest leading; then the sports that waited longest. A sport without a file joins
    behind the files that are due already. After RUSH turns the files near their end are last once."""
    waits, rank = {}, 0 if _rushed(ledger) < RUSH else 2
    for i, sp in enumerate(SPORTS):
        try:
            made = (folder() / (sp + ".json")).stat().st_mtime
        except OSError:
            made = 0
            ledger.setdefault(sp, {"turn": now - role_publish.REFRESH})
        row = ledger.get(sp) or {}
        tried = min(row.get("turn", 0), now)
        if row.get("wait") and now - tried < RETRY:
            continue
        waits[sp] = (rank, made, i) if _soon(folder() / (sp + ".json"), now) else (1, max(min(made, now), tried), i)
    return sorted(waits, key=waits.get)


def _begin(ledger, sp, now):
    """Take the turn on disk first: a build that kills the process cannot come straight back."""
    old = ledger.get(sp) or {}
    if _soon(folder() / (sp + ".json"), now):
        rush = {"rush": (old["rush"] if type(old.get("rush")) is int else 0) + 1}
    else:
        rush = {}
        for row in ledger.values():
            row.pop("rush", None)
    ledger[sp] = {"turn": now, "wait": True, "at": int(now), "result": "started", **rush}
    _keep(ledger)
    return old


def _end(ledger, sp, old, result, took, mb, cramped):
    row = dict(ledger[sp], result=result, seconds=round(took, 1), mb=round(mb) if mb else None,
               wait=result not in ("published", "step"))
    held = old.get("held") if type(old.get("held")) is int else 0
    if cramped and result in ("time", "skipped_memory") and held < 2:
        # Too little room was left in this pass. Keep the place for a whole turn. Twice at most: behind another sport,
        # then behind role averages; the pass after that starts with this sport. Without such passes others follow.
        row.update(turn=old.get("turn", 0), wait=False, held=held + 1)
        if row.get("rush"):
            row["rush"] -= 1
    ledger[sp] = row
    _keep(ledger)


def _fresh(path, seconds):
    # Compare integer timestamps. A just-written Windows mtime can round to
    # one float step beyond time.time(), although both clocks have the same tick.
    try:
        stamp = path.stat().st_mtime_ns
        return 0 <= time.time_ns() - stamp < seconds * 1_000_000_000
    except OSError:
        return False


def _visible(sport):
    # A saved file can outlive its sport's launch window. Apply the same switches
    # on the direct Sports endpoint as on the upstream member board.
    if sport in ("nba", "nfl"):
        return True
    if sport in ("tennis", "soccer"):
        from .expansion_board import enabled
        return enabled(sport)
    from .new_sports.member import member_on
    return member_on(sport)


def after_snapshots():
    """Use only the unused tail of a successful scheduled prebuilt job. No new job or provider."""
    marker = os.getenv("_SCOUT_RESEARCH_WINDOW")
    if (not marker or os.getenv("SCOUT_RESEARCH_1220") == "0" or not flags.on("SPORTS_API")
            or os.getenv("SCOUT_NEW_SPORTS_IMPORT") == "1"):
        return None
    try:
        deadline, cap = map(float, marker.split("|"))
    except ValueError:
        return None
    if not math.isfinite(deadline) or not math.isfinite(cap):
        return None
    seconds = min(9, deadline - time.monotonic() - 15)
    if seconds < 4:
        return diagnostics({}, "skipped_time")
    # Leave space for a batch and the serialized result below the scheduler's hard cap.
    limit = min(192, cap - 24)
    rss = _rss_mb()
    if rss is None or rss + 8 >= limit:
        return diagnostics({}, "skipped_memory")
    return diagnostics(run(seconds=seconds, rss_limit_mb=limit, visible_only=True))


def _claim(file):
    """No wait. Closing the handle or losing the process releases the cross-process lease."""
    try:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def run(seconds=12, *, rss_limit_mb=None, visible_only=False, most=18):
    if os.environ.get("SCOUT_RESEARCH_1220") == "0" or seconds < 4 or not _WRITER.acquire(False):
        return {}
    try:
        def guard():
            if rss_limit_mb:
                now = _rss_mb() or 0
                guard.peak = max(guard.peak, now)
                if now >= rss_limit_mb:
                    raise _Pressure
        guard.peak = 0
        end = time.monotonic() + min(seconds, most)
        directory = folder()
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / ".publisher.lock").open("a+b") as lease:
            if not _claim(lease):
                return {}
            return _publish(end, guard, visible_only)
    finally:
        _WRITER.release()


def _publish(end, guard, visible_only=False):
    directory = folder()
    cursor = directory / "cursor"
    turns = turns_on()
    if turns:
        ledger = _ledger()
        order = _queue(ledger, time.time())
    else:
        try:
            start = int(cursor.read_text(encoding="ascii")) % len(SPORTS)
        except (OSError, ValueError):
            start = 0
        order = SPORTS[start:] + SPORTS[:start]
    report = {}
    for sp in order:
        began = time.monotonic()
        if began > end - 3 or os.environ.get("SCOUT_RESEARCH_1220") == "0":
            break
        old, cramped = None, bool(report) or end - began < FULL
        path = directory / (sp + ".json")
        if _fresh(path, role_publish.REFRESH):
            continue
        try:
            guard()
            if visible_only and not _visible(sp):
                continue
            from . import player_research_context, research_catalog, research_steps
            research_catalog.failed = ""
            if turns:
                old = _begin(ledger, sp, time.time())
            else:
                role_publish._write(cursor, str((SPORTS.index(sp)+1) % len(SPORTS)).encode())
            at = int(time.time())
            zones = player_research_context.Zones(at) if sp == "nba" else None
            stepped = research_steps.on(sp)
            doc = (research_steps.build(sp, at, end - 0.5, guard, directory) if stepped else
                   research_catalog.build(sp, at, end - 0.5, zones, guard))
            if not doc or doc.get("sport") != sp or not doc.get("players"):
                why = research_catalog.failed
                report[sp] = why if why and (turns or why == "step") else "pending"
                continue
            guard()
            data = pack(doc, max_bytes=MAX_BYTES, deadline=end-.1)
            guard()
            role_publish._write(path, data)
            report[sp] = "published"
            if stepped:
                research_steps.published(directory, sp, doc["at"])
            if zones is not None:
                try:
                    zones.save(directory, end - .02)
                except Exception:
                    pass  # Optional local file. The public directory is already complete.
        except _Pressure:
            report[sp] = "skipped_memory"
            break
        except Exception as exc:
            report[sp] = research_catalog.reason(exc, end - .1) if turns else type(exc).__name__
        finally:
            # Free the previous league's object graph before building another.
            doc = data = zones = None
            if old is not None:
                try:
                    _end(ledger, sp, old, report.get(sp, "error"), time.monotonic() - began,
                         getattr(guard, "peak", 0), cramped)
                except OSError:
                    pass    # The turn itself is on disk already.
    return report


def snapshot(req):
    sport = req.query.get("sport")
    if sport not in SPORTS or os.environ.get("SCOUT_RESEARCH_1220") == "0" or not _visible(sport):
        return 404, {"error": "not_found"}
    path = folder() / (sport + ".json")
    try:
        if _fresh(path, role_publish.EXPIRY):
            with path.open("rb") as f:
                data = f.read(MAX_BYTES + 1)
            if 0 < len(data) <= MAX_BYTES:
                return 200, data
    except OSError:
        pass
    return 200, {"sport": sport, "state": "pending"}
