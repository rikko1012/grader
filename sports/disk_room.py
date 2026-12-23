"""storage-room-1222: store limits that follow the real disk instead of small fixed numbers.

A limit exists so that one store cannot fill the disk. A fixed one stops recording on a set day however much disk is free: the
new-sports receipts on 2027-01-15 and the settlement ledger on Feb 9, with 100 GB unused.

Here a store may hold a share of the usable disk, and never more than what it holds now plus the room really left:
    limit = the smaller of SHARES[store] x (disk - floor)   and   what is stored now + (free disk - floor)
    floor = the larger of 20% of the disk and 8 GB (the same floor shadow._run_limits always used)
The share stops one runaway store; the second part makes a limit slide down to the size already stored (no new rows) as the disk
fills, so these stores never use the floor. The old fixed limits stay the least a store may hold. An unreadable disk gives no
room. A bigger disk raises every limit by itself. SPORTS_DISK_ROOM_1222=0 = the fixed limits.
The trial journals' limit is set in forecast_feedback/journal_room.py: it has to be the same number in every process.
Nothing here deletes, moves or resizes a file, and SPORTS_STORE_CAP_MB is not touched."""
import os
import shutil

FLOOR_SHARE, FLOOR_MIN = 0.20, 8_000_000_000
SHARES = {"forecasts": 0.12, "settlements": 0.03, "ledger": 0.02, "history": 0.015}
MIB = 1024**2
HISTORY_MOST = 2048 * MIB


def on(env=None):
    return (os.environ if env is None else env).get("SPORTS_DISK_ROOM_1222", "1").strip().lower() not in ("0", "off", "no", "false")


def room(root, env=None):
    """(bytes free above the floor, bytes of the disk above the floor) for the disk that holds `root`; (0, 0) when off, full or
    unreadable."""
    if not on(env):
        return 0, 0
    try:
        disk = shutil.disk_usage(root)
    except OSError:
        return 0, 0
    floor = max(FLOOR_MIN, disk.total * FLOOR_SHARE)
    if not floor < disk.free <= disk.total:
        return 0, 0
    return int(disk.free - floor), int(disk.total - floor)


def limit(stored, share, space, most=None):
    """The bytes a store that now holds `stored` may hold, `space` = room(); 0 when there is no room (the fixed limit applies)."""
    spare, usable = space
    if spare <= 0:
        return 0
    size = int(min(stored + spare, SHARES[share] * usable))
    return size if most is None else min(size, most)
