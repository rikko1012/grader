"""Display identities shared by the two Auto-build history readers."""
import re
from datetime import UTC, datetime


# The date is part of the model ID, not a rolling freshness window. A new
# fit must be deliberate. The other three pa-1b markets carry no signal.
NFL_RECEIVING = "pa-1b:2026-12-14"
FIRST_FORECAST = datetime(2026, 12, 15, tzinfo=UTC)


def supported(version, sport, stat, residual):
    if version == NFL_RECEIVING:
        return sport == "nfl" and stat in ("rec", "rec_yds") and residual is None
    return version is None or (
        isinstance(version, str)
        and re.fullmatch(r"(?:cal-mi-1|pc-1|ac-2):[a-f0-9]{16}", version) is not None
    )
