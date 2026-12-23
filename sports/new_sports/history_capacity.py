"""Bound the active history file, including import availability and indices.

The CBB live store has the full season plus transfer timestamps. Its copy on
the collector lacks the availability index. Keep the original archive watermark
and import reserves. There is no archive promotion or change to old rows here.
"""
import os
import shutil
from pathlib import Path

MIB = 1024**2
DEFAULT = 512
COLLEGE = 1024
# speed-storage-1217: Valorant (323 MiB, +33 a day) and college football (253, +25) were days from 512. The source archive cannot help
# yet: it seals only rows imported more than 30 days ago (source_archive.QUIET_DAYS) and older than 430 days, and these were
# imported this month. Same room, same free-disk rule as college basketball; SPORTS_VLR_CFB_HISTORY_ROOM=0 = 512 again.
ROOM = {"cbb": "SPORTS_CBB_HISTORY_ROOM", "valorant": "SPORTS_VLR_CFB_HISTORY_ROOM", "cfb": "SPORTS_VLR_CFB_HISTORY_ROOM"}
RESERVE = 4096 * MIB
SPLITS = 192
NHL_SPLITS = 512


def split_limit(path, sport):
    """One bound for NHL split facts on the collector, importer and both reports.

    The first NHL season fills the original allowance before those observations
    are old enough for archival. Keep enough room for the entire increase in
    addition to the usual volume reserve. Never resize or prune existing files.
    """
    p = Path(path)
    if (sport != "nhl" or p.name != "history.db" or p.parent.name != "splits"
            or p.parent.parent.name != sport
            or os.environ.get("SPORTS_NHL_SPLITS_ROOM", "1").strip() != "1"):
        return SPLITS
    try:
        space = shutil.disk_usage(p.parent)
        if space.free >= max(RESERVE, space.total // 5) + (NHL_SPLITS - SPLITS) * MIB:
            return NHL_SPLITS
    except OSError:
        pass
    return SPLITS


def limit(path, sport):
    """Only extend the full-game files in ROOM, on a volume able to absorb the entire increase."""
    p = Path(path)
    if not sport and p.parent.name in ("valorant", "cfb"):      # store.append names only cbb; it is hashed into a trial version
        sport = p.parent.name
    if (sport not in ROOM or p.name != "history.db" or p.parent.name != sport
            or os.environ.get(ROOM[sport],"1") == "0"):
        return DEFAULT
    try:
        space = shutil.disk_usage(p.parent)
        if space.free >= max(RESERVE, space.total//5) + (COLLEGE-DEFAULT)*MIB:
            # storage-room-1222: the full 1 GiB is only the start; with real room left the limit follows the disk
            from .. import disk_room
            stored = p.stat().st_size if p.exists() else 0
            return max(COLLEGE, disk_room.limit(stored, "history", disk_room.room(p.parent), disk_room.HISTORY_MOST) // MIB)
    except OSError:
        pass
    return DEFAULT


def sizes(target, sports):
    """Background-only advisory footprint includes WAL and reusable pages."""
    result = {}
    for sport in sorted(sports):
        path = Path(target)/sport/"history.db"
        split = path.parent / "splits" / "history.db"
        for f, cap, name in ((path, limit(path,sport), sport),
                             (split, split_limit(split, sport), sport+"_splits")):
            try:
                used = f.stat().st_size
                try:
                    used += f.with_name("history.db-wal").stat().st_size
                except FileNotFoundError:
                    pass
            except OSError:
                continue
            result[name] = {"file_mib":round(used/MIB,2),"limit_mib":cap}
    return result
