"""Single-writer, atomic research directory publication in idle import slots."""
import math
import os
from pathlib import Path
import threading
import time

from offer_contracts.research import MAX_BYTES, pack

from . import config, flags, role_publish


SPORTS = role_publish.SPORTS
_WRITER = threading.Lock()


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
            "attempts": report, "published_at": published}


def folder():
    return Path(config.DATA_DIR) / "research-120d"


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


def run(seconds=12, *, rss_limit_mb=None, visible_only=False):
    if os.environ.get("SCOUT_RESEARCH_1220") == "0" or seconds < 4 or not _WRITER.acquire(False):
        return {}
    try:
        def guard():
            if rss_limit_mb and (_rss_mb() or 0) >= rss_limit_mb:
                raise _Pressure
        end = time.monotonic() + min(seconds, 18)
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
    try:
        start = int(cursor.read_text(encoding="ascii")) % len(SPORTS)
    except (OSError, ValueError):
        start = 0
    report = {}
    for i in range(start, start + len(SPORTS)):
        if time.monotonic() > end - 3 or os.environ.get("SCOUT_RESEARCH_1220") == "0":
            break
        sp = SPORTS[i % len(SPORTS)]
        path = directory / (sp + ".json")
        if _fresh(path, role_publish.REFRESH):
            continue
        try:
            guard()
            if visible_only and not _visible(sp):
                continue
            role_publish._write(cursor, str((i+1) % len(SPORTS)).encode())
            from . import player_research_context, research_catalog
            at = int(time.time())
            zones = player_research_context.Zones(at) if sp == "nba" else None
            doc = research_catalog.build(sp, at, end - 0.5, zones, guard)
            if not doc or doc.get("sport") != sp or not doc.get("players"):
                report[sp] = "pending"
                continue
            guard()
            data = pack(doc, max_bytes=MAX_BYTES, deadline=end-.1)
            guard()
            role_publish._write(path, data)
            report[sp] = "published"
            if zones is not None:
                try:
                    zones.save(directory, end - .02)
                except Exception:
                    pass  # Optional local file. The public directory is already complete.
        except _Pressure:
            report[sp] = "skipped_memory"
            break
        except Exception as exc:
            report[sp] = type(exc).__name__
        finally:
            # Free the previous league's object graph before building another.
            doc = data = zones = None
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
