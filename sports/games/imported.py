"""Import availability of games added by the existing-history handoff (sports/existing_history_handoff.py).

A handed-off game keeps its source times untouched (start, ended_at, fetched_at). Its availability is the separate ledger
column history_handoff_games.imported_at, written in the same transaction as the game. Every as-of reader of the game
store (factors.LeagueData, line_vs_usual.GameStore, game_books.refresh, collect's expected-points stamp) drops a game
imported after its as_of through hidden(). Times are compared as parsed UTC instants, never as text.

No ledger table (the handoff never ran, or a PostgreSQL store, which the handoff refuses) -> nothing is hidden and every
reader returns exactly what it returned before.
"""
from datetime import datetime, timezone

LEDGER = "history_handoff_games"


def utc(value):
    """Parsed UTC instant of an ISO text or a datetime (a naive value is UTC); None for None / empty."""
    if value is None or value == "":
        return None
    t = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc)


def imports(db, league):
    """{event_id: imported_at instant} of the league's handed-off games; {} when the store has no ledger.
    db: the game store wrapper (sports.books.store.DB) or a raw sqlite3 connection."""
    if db is None or getattr(db, "pg", False):
        return {}
    con = getattr(db, "con", db)
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (LEDGER,)).fetchone():
        return {}
    return {str(r[0]): utc(r[1]) for r in con.execute(
        "SELECT event_id, imported_at FROM history_handoff_games WHERE league = ?", (league,)).fetchall()}


def hidden(imported, as_of):
    """Event ids not yet available at as_of (imported after it). as_of None = a current read: nothing hidden."""
    if not imported or as_of is None:
        return frozenset()
    cut = utc(as_of)
    return frozenset(ev for ev, t in imported.items() if t is None or t > cut)
