"""Room for two soccer / tennis stores that were about to stop recording (speed-storage-1217).

  forecasts.db            write stop 256 -> 512 MiB. At the stop publish() saves nothing and an unsaved forecast is not
                          published, so new lines would get no grade. On 2026-12-17 it held 173 (soccer) and 176 (tennis)
                          MiB, +8-10 a day; finished rows were already archived, so cleanup had nothing left to move.
  pg04-forward-1213.db    96 -> 512 MiB (18 / 15 MiB, +5 a day).

expansion_forecasts.py is byte-frozen with the grading model and is part of other trials' version strings, so its limit is set
from here, in the learning job's own process (the only writer). The cleanup target (MAX_BYTES, 128 MiB) is unchanged. 512 and not
more: the tennis record-link step reads every row into memory under the job's 180 MB cap. Nothing is raised with under
MIN_FREE on the disk. SPORTS_EXPANSION_ROOM=0 = the old limits."""
import os
import shutil

FORECASTS_HARD = 512 * 1024**2
PG04_CAP = 512 * 1024**2
MIN_FREE = 10 * 1024**3

# storage-1220 (soccer only; tennis keeps 512 for the record-link memory reason above). On 2026-12-20 soccer forecasts.db
# held 255.8 MiB live (+18 a day, write stop due 2027-01-03) and learning.db 118.1 MiB (+8.4 a day, stop due 2026-12-30)
# with 52.4 GB free on a 105.6 GB disk. The soccer job reads forecasts.db by id / event / bounded pages only (no read of
# every payload), so its memory does not follow the file size. Raise-only, same MIN_FREE gate and SPORTS_EXPANSION_ROOM
# switch; the numbers are env-tunable (MiB): SPORTS_SOCCER_FORECASTS_HARD_MB, SPORTS_SOCCER_LEARNING_HARD_MB.
SOCCER_FORECASTS_HARD_MB = 1024
SOCCER_LEARNING_HARD_MB = 512
_BOUNDS_MB = (256, 2048)


def _mb(name, default):
    try:
        v = int(os.environ.get(name, default))
    except ValueError:
        return default
    return v if _BOUNDS_MB[0] <= v <= _BOUNDS_MB[1] else default


def on(directory):
    if os.environ.get("SPORTS_EXPANSION_ROOM", "1").strip() == "0":
        return False
    try:
        return shutil.disk_usage(directory).free >= MIN_FREE
    except OSError:
        return False


def pg04_cap(directory):
    """The calibration journal's limit as the learning job applies it (the ops alert reads the same number)."""
    from . import pregame_calibration
    return max(pregame_calibration.CAP, PG04_CAP) if on(directory) else pregame_calibration.CAP


def apply(directory, sport=None):
    """Called once when the learning job starts (one sport per process), before it opens a store."""
    if not on(directory):
        return False
    from . import disk_room, expansion_forecasts, pregame_calibration
    disk_room.fit_trials(directory)                       # storage-room-1222: the trial journals' limit follows the disk
    expansion_forecasts.HARD_BYTES = max(expansion_forecasts.HARD_BYTES, FORECASTS_HARD)
    pregame_calibration.CAP = max(pregame_calibration.CAP, PG04_CAP)
    if sport == "soccer":
        from . import expansion_learning
        expansion_forecasts.HARD_BYTES = max(expansion_forecasts.HARD_BYTES,
                                             _mb("SPORTS_SOCCER_FORECASTS_HARD_MB", SOCCER_FORECASTS_HARD_MB) * 1024**2)
        expansion_learning.MAX_BYTES = max(expansion_learning.MAX_BYTES,
                                           _mb("SPORTS_SOCCER_LEARNING_HARD_MB", SOCCER_LEARNING_HARD_MB) * 1024**2)
    return True
