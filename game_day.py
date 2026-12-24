"""The day a game is dated with on a member's card: the day at the arena, not the UTC day.

An NBA game of Dec 23, 2026 at 8 PM Eastern starts Dec 24, 01:00 UTC, and every card dated it Dec 24. The American leagues date a
game by its own evening. The Pacific calendar day is that day for every one of their games: the eastern and western cities, the games in
Europe, and Hawaii's college football home games, which start at midnight Eastern. Every other sport keeps the day its source gives."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache

LEAGUES = frozenset(("nba", "wnba", "nfl", "cfb", "cbb", "nhl", "mlb"))


@lru_cache(maxsize=1)
def _zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/Los_Angeles")
    except Exception:                                   # noqa: BLE001 - no tz database: Pacific standard time
        return timezone(timedelta(hours=-8))


@lru_cache(maxsize=8192)
def _west(start):
    try:
        t = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return start[:10]
    return t.astimezone(_zone()).date().isoformat() if t.tzinfo else start[:10]


def game_day(start, sport):
    """'YYYY-MM-DD' of a game's start, '' when it has none. A bare date, or a time without its zone, is taken as given."""
    s = str(start or "")
    return _west(s) if sport in LEAGUES and len(s) > 10 else s[:10]
