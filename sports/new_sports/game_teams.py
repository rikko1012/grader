"""PC-07: whom a player met in the games of his forecast card, and where. Display only (sports/new_sports/member.py calls it last)."""
import json
import time

from . import source_archive


def size_of(x):
    return len(json.dumps(x, separators=(",", ":")).encode())


MAX_BYTES = 524_288


def add(doc, path, sport, known, as_of, max_bytes, seconds):
    """{player: {game: [opponent, home]}} of the games a forecast card shows (PC-07). The receipt keeps only a game's id, start and value;
    the stored final box of that very player and game says whom he played and where. `known`: what the research pass just read. The rest
    is looked up by its full key for a moment at most. A game without that box is left out. Display only: no receipt, chance or row changes."""
    want = {}
    for row in sorted(doc["rows"], key=lambda r: not (r.get("policy") or {}).get("letter")):
        if "forecast" in row and row["offer"].get("scope") == "full_game":
            games = want.setdefault(row["identity"]["player_id"], {})
            games.update((g["event_id"], None) for g in (row.get("history") or {}).get("games") or () if g.get("event_id"))
    missing = [(p, e) for p, games in want.items() for e in games if e not in known.get(p, {})]
    if sport in ("nhl", "mlb"):                     # only these boxes say home or away; a reader without it gave the opponent alone
        missing += [(p, e) for p, games in want.items() for e in games if e in known.get(p, {}) and type(known[p][e][1]) is not bool]
    if missing and seconds > 0:
        stop = time.monotonic() + seconds
        with source_archive.history_snapshot(path) as con:       # None = a store in segments: only what the research pass read
            for p, e in missing if con is not None else ():
                if time.monotonic() >= stop:
                    break
                got = con.execute("SELECT payload FROM observations WHERE sport=? AND player=? AND event=? AND scope='full_game' "
                                  "AND observed<=? ORDER BY observed DESC LIMIT 1", (sport, p, e, as_of)).fetchone()
                box = json.loads(got[0]) if got else {}
                if box.get("opponent"):
                    known.setdefault(p, {})[e] = [str(box["opponent"]), (box.get("context") or {}).get("home")]
    before = size_of(doc)
    out, left = {}, min(MAX_BYTES, max_bytes - before - 128)
    for p, games in want.items():                                # graded players first; the rest as far as the spare bytes go
        got = {e: [known[p][e][0], known[p][e][1] if type(known[p][e][1]) is bool else None] for e in games if e in known.get(p, {})}
        size = size_of({p: got}) if got else 0
        if 0 < size <= left:
            out[p], left = got, left - size
    if out:
        doc["game_teams"] = out
    return before  # Caller may charge this one new key without re-encoding the entire snapshot.
