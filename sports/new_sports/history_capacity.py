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
    """Only extend CBB full games on a volume able to absorb the entire increase."""
    p = Path(path)
    if (sport != "cbb" or p.name != "history.db" or p.parent.name != sport
            or os.environ.get("SPORTS_CBB_HISTORY_ROOM","1") == "0"):
        return DEFAULT
    try:
        space = shutil.disk_usage(p.parent)
        if space.free >= max(RESERVE, space.total//5) + (COLLEGE-DEFAULT)*MIB:
            return COLLEGE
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
