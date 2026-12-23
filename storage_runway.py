"""storage_runway.py - the website's sizes and write stops for the days-left check (/health ops "storage_runway").

The rule, the sample file and the sports side are in forecast_feedback/storage_runway.py: sports/ may not import a root module."""
import time
from pathlib import Path

from forecast_feedback.storage_runway import FILE, PAGE_DAYS, WARN_DAYS, check, mb_per_day, on, record, worst  # noqa: F401


def _mb(path):
    """MiB of a file, or of the files directly inside a folder; None when it does not exist."""
    p = Path(path)
    try:
        if p.is_dir():
            return sum(x.stat().st_size for x in p.iterdir() if x.is_file()) / 1048576
        return p.stat().st_size / 1048576
    except OSError:
        return None


_CACHE = {"t": 0.0, "v": None}


def cached(*dirs):
    """website() for /health, at most once a minute."""
    if _CACHE["v"] is None or time.monotonic() - _CACHE["t"] >= 60:
        _CACHE.update(v=website(*dirs), t=time.monotonic())
    return _CACHE["v"]


def website(data_dir, lol_dir, dota_dir, now=None):
    """(rows, sizes) for /health ops. Sizes are MiB. A handful of stats plus two small folder listings."""
    import shutil

    import autobuild_log
    import comparison
    import esports_backup
    import thunderpick
    from forecast_feedback import opportunity as op
    root = Path(data_dir)
    du = shutil.disk_usage(root)
    sizes = {"disk": du.used / 1048576}
    # the first writer to stop is the comparison log, at its free-space floor
    limits = {"disk": ((du.used + du.free) / 1048576 - comparison.DISK_FLOOR_MB, "comparison log, then every store on /data")}
    lol_db = [_mb(Path(lol_dir) / n) for n in ("lol.db", "lol.db-wal")]
    if lol_db[0]:                         # the backup needs its copy plus esports_backup.FREE_MARGIN free: it stops earlier
        # start-1223: the copy is written packed, a share of the database known from the last one (before the first: a full copy)
        share = min(1.0, (esports_backup.ratio("lol/lol.db") or 1.0) * 1.1) if esports_backup.packed_on() else 1.0
        sizes["backup_room"] = sizes["disk"]
        limits["backup_room"] = ((du.used + du.free - esports_backup.FREE_MARGIN) / 1048576 - share * sum(x or 0 for x in lol_db),
                                 "lol.db backup")
    trial = (op.CAP * 0.8 / 1048576, "new forecast trial records")
    files = {"trials_cs2": (root / op.FILE, *trial), "trials_lol": (Path(lol_dir) / op.FILE, *trial),
             "trials_dota": (Path(dota_dir) / op.FILE, *trial),
             "autobuild_log": (root / "autobuild_log.jsonl", autobuild_log.MAX_BYTES / 1048576, "auto-build log"),
             "thunderpick_history": (root / ".cache" / "thunderpick_history", thunderpick.SNAPSHOT_MAX_MB * 1e6 / 1048576,
                                     "oldest Thunderpick history files are deleted"),
             # no limit of their own: sampled so the disk's growth can be explained
             "picks": (root / "picks.db", None, None), "learning": (root / ".cache" / "learning.db", None, None),
             "moneyline": (root / ".cache" / "ml_snapshots.db", None, None), "lol": (Path(lol_dir) / "lol.db", None, None),
             "lol_wal": (Path(lol_dir) / "lol.db-wal", None, None)}
    for name, (path, limit, stops) in files.items():
        size = _mb(path)
        if size is not None:
            sizes[name] = size
            if limit:
                limits[name] = (limit, stops)
    samples = record(root / FILE, sizes, now)
    rows = check(samples, limits)
    growth = {k: mb_per_day(samples, k) for k in sizes}
    return rows, {k: {"mb": round(v, 1), "mb_per_day": growth[k]} for k, v in sizes.items()}
