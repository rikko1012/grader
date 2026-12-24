"""The day a game is dated with on a member's card: the day at the arena, not the UTC day.

An NBA game of Dec 23, 2026 at 8 PM Eastern starts Dec 24, 01:00 UTC, and every card dated it Dec 24. The American leagues date a
game by the Eastern calendar day (sports/availability._local_date does the same); no game of theirs starts after midnight Eastern, so
that day is the arena's for the western teams and for the games played in Europe too. Every other sport keeps the day its source gives."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache

EASTERN = frozenset(("nba", "wnba", "nfl", "cfb", "cbb", "nhl", "mlb"))


@lru_cache(maxsize=1)
def _zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/New_York")
    except Exception:                                   # noqa: BLE001 - no tz database: Eastern standard time
        return timezone(timedelta(hours=-5))


@lru_cache(maxsize=8192)
def _eastern(start):
    try:
        t = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return start[:10]
    return t.astimezone(_zone()).date().isoformat() if t.tzinfo else start[:10]


def game_day(start, sport):
    """'YYYY-MM-DD' of a game's start, '' when it has none. A bare date, or a time without its zone, is taken as given."""
    s = str(start or "")
    return _eastern(s) if sport in EASTERN and len(s) > 10 else s[:10]
