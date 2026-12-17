"""Room for the forecast trial journals (opportunity-1214.db), kept OUT of opportunity.py on purpose.

opportunity.py's bytes are part of every trial's version string: editing its CAP would rename the trials and restart their
evidence. The limit is only a file size, so it is set here at import, before any writer reads op.CAP.

2026-12-17: the website's CS2 journal reached 40,214,528 of the 40,265,318 bytes at which write() stops taking new pairs
(80% of 48 MiB), with 6.7 GB free on the disk; tennis was two days away. op.MIN_FREE (512 MiB free) still stops every writer.
SCOUT_TRIAL_JOURNAL_MB: size in MiB (default 512); 0 = the 48 MiB in opportunity.py. Never lowers the limit."""
import os

DEFAULT_MB = 512


def apply():
    from . import opportunity
    try:
        mb = int(os.environ.get("SCOUT_TRIAL_JOURNAL_MB", "").strip() or DEFAULT_MB)
    except ValueError:
        mb = DEFAULT_MB
    if mb > 0:
        opportunity.CAP = max(opportunity.CAP, mb * 1024**2)
    return opportunity.CAP
