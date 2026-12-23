"""Room for the forecast trial journals (opportunity-1214.db), kept OUT of opportunity.py on purpose.

opportunity.py's bytes are part of every trial's version string: editing its CAP would rename the trials and restart their
evidence. The limit is only a file size, so it is set here at import, before any writer reads op.CAP.

2026-12-17: the website's CS2 journal reached 40,214,528 of the 40,265,318 bytes at which write() stops taking new pairs
(80% of 48 MiB), with 6.7 GB free on the disk; tennis was two days away. op.MIN_FREE (512 MiB free) still stops every writer.
SCOUT_TRIAL_JOURNAL_MB: size in MiB (default 512); 0 = the 48 MiB in opportunity.py. Never lowers the limit.

storage-room-1222: on the sports service (SPORTS_DATA_DIR is set there) the default is 2% of the part of its disk above the 20%
floor, 2.4 GiB on the 150 GB disk, at most 4 GiB. From the disk's SIZE, not its free space, so every process of the service has the
same number at every moment: SQLite refuses each write to a journal that is already larger than the writer's own limit, results
included. For the same reason, once a journal is over 512 MiB, set SCOUT_TRIAL_JOURNAL_MB above its size before going back with
SPORTS_DISK_ROOM_1222=0 or older code."""
import os
import shutil

DEFAULT_MB = 512
SHARE, MOST_MB = 0.02 * 0.80, 4096


def disk_mb():
    """The sports service's default in MiB, never under DEFAULT_MB; DEFAULT_MB anywhere else."""
    root = os.environ.get("SPORTS_DATA_DIR", "").strip()
    if not root or os.environ.get("SPORTS_DISK_ROOM_1222", "1").strip().lower() in ("0", "off", "no", "false"):
        return DEFAULT_MB
    try:
        return max(DEFAULT_MB, min(MOST_MB, int(shutil.disk_usage(root).total * SHARE) // 1024**2))
    except OSError:
        return DEFAULT_MB


def apply():
    from . import opportunity
    try:
        mb = int(os.environ.get("SCOUT_TRIAL_JOURNAL_MB", "").strip() or disk_mb())
    except ValueError:
        mb = disk_mb()
    if mb > 0:
        opportunity.CAP = max(opportunity.CAP, mb * 1024**2)
    return opportunity.CAP
