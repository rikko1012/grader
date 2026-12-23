"""storage-room-1222: store limits that follow the real disk instead of small fixed numbers.

A limit exists so that one store cannot fill the disk. A fixed one stops recording on a set day however much disk is free: the
new-sports receipts on 2027-01-15, the trial journals on Jan 16 and the settlement ledger on Feb 9, with 100 GB unused.

Here a store may hold a share of the usable disk, and never more than what it holds now plus the room really left:
    limit = the smaller of SHARES[store] x (disk - floor)   and   what is stored now + (free disk - floor)
    floor = the largest of 20% of the disk, 8 GB, and the room the ingestion cap keeps for rewriting the largest database
            (worker.store_cap_detail: twice that file + SPORTS_DISK_FREE_FLOOR_MB)
The share stops one runaway store long before it could pause the NBA / NFL feeds; the second part makes a limit slide down to the
size already stored (no new rows) as the disk fills, so the floor is never used. The old fixed limits stay the least a store may
hold. An unreadable disk gives no room. A bigger disk raises every limit by itself. SPORTS_DISK_ROOM_1222=0 = the fixed limits.
Nothing here deletes, moves or resizes a file, and SPORTS_STORE_CAP_MB is not touched."""
import os
import shutil
from pathlib import Path

FLOOR_SHARE, FLOOR_MIN = 0.20, 8_000_000_000
SHARES = {"forecasts": 0.12, "settlements": 0.03, "ledger": 0.02, "trials": 0.02, "history": 0.015}
MIB = 1024**2
TRIALS_MOST = 4096 * MIB
HISTORY_MOST = 2048 * MIB
_fixed = _set = None                      # opportunity.CAP before fit_trials, and what fit_trials last made of it
BIG_FILES = ("canonical.db", "model/shadow.db", "books.db")


def on(env=None):
    return (os.environ if env is None else env).get("SPORTS_DISK_ROOM_1222", "1").strip().lower() not in ("0", "off", "no", "false")


def _size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return 0


def _rewrite_room(root):
    """The ingestion cap's own reserve, for a store on the sports data disk."""
    from . import config
    data = Path(config.DATA_DIR)
    try:
        if data.resolve() not in (Path(root).resolve(), *Path(root).resolve().parents):
            return 0
    except OSError:
        return 0
    try:
        floor = float(os.environ.get("SPORTS_DISK_FREE_FLOOR_MB", "5000")) * 1e6
    except ValueError:
        floor = 5e9
    return floor + 2 * max(_size(data / f) for f in BIG_FILES)


def room(root, env=None):
    """(bytes free above the floor, bytes of the disk above the floor) for the disk that holds `root`; (0, 0) when off, full or
    unreadable."""
    if not on(env):
        return 0, 0
    try:
        disk = shutil.disk_usage(root)
    except OSError:
        return 0, 0
    floor = max(FLOOR_MIN, disk.total * FLOOR_SHARE, _rewrite_room(root))
    if not 0 < disk.free <= disk.total or disk.free <= floor:
        return 0, 0
    return int(disk.free - floor), int(disk.total - floor)


def limit(stored, share, space, most=None):
    """The bytes a store that now holds `stored` may hold, `space` = room(); 0 when there is no room (the fixed limit applies)."""
    spare, usable = space
    if spare <= 0:
        return 0
    size = int(min(stored + spare, SHARES[share] * usable))
    return size if most is None else min(size, most)


def fit_trials(root, env=None):
    """Raise the trial journals' limit in this process for the journals under `root`. opportunity.py stays untouched (its bytes
    are part of every trial's version string; forecast_feedback/journal_room.py does the same). Never lowers it, and a size set by
    hand (SCOUT_TRIAL_JOURNAL_MB) wins. New pairs stop at 80% of the limit; results keep the rest."""
    global _fixed, _set
    from forecast_feedback import opportunity as op
    env = os.environ if env is None else env
    if op.CAP != _set:                                   # first call, or someone else set it since
        _fixed = op.CAP
    space = (0, 0) if env.get("SCOUT_TRIAL_JOURNAL_MB", "").strip() else room(root, env)
    stored = 0
    if space[0]:
        root = Path(root)
        try:
            stored = max((_size(p) for at in ("", "*/", "*/*/") for p in root.glob(at + op.FILE)), default=0)
        except OSError:
            space = (0, 0)
    op.CAP = _set = max(_fixed, limit(stored, "trials", space, TRIALS_MOST))
    return op.CAP
