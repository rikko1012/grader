"""Research catalogs of the large leagues, read over several turns of the import job.

One whole-league read must fit into one turn or it is thrown away. These stores are the largest, so the league is read
player by player and the sums are kept in research-120d/<sport>.steps between turns. A turn that ends early goes on
behind the last complete player. Only a league read to its last player becomes a catalog; until then the caller keeps the
former file.

One build is one frozen view: the cutoff time, the newest stored row and the team labels of its first turn. What is
imported meanwhile joins the NEXT build (these stores receive rows all day, so starting over at every import would never
end). A file that was replaced, restored, vacuumed or rotated starts over, and so does a build older than MAX_AGE.

SPORTS_RESEARCH_STEPS_1231 ("1" by default). "0" = one read of the whole league, as for every other sport. A left-over
.steps file is then never read; deleting it is safe at any time.
"""
from array import array
import json
import os
import time

from offer_contracts.research import Catalog

from . import research_catalog as reader

SPORTS = ("cfb", "cbb", "nhl", "mlb", "valorant")
VERSION = 1                     # "teams" joined later without a new number: sums of cfb and cbb on disk stay good
MAX_AGE = 12 * 3600
MAX_BYTES = 12 * 1024 * 1024    # of the saved sums; the published file keeps its own 6 MiB limit
SAVE = 2.5                      # seconds kept back for writing the sums
FINISH = 6                      # with less left, ranking and writing the catalog wait for the next turn
_BATCH = 256


def on(sport):
    return sport in SPORTS and os.environ.get("SPORTS_RESEARCH_STEPS_1231", "1") != "0"


def _file(folder, sport):
    return folder / (sport + ".steps")


def _drop(folder, sport):
    _file(folder, sport).unlink(missing_ok=True)


def published(folder, sport, at):
    """The file's age counts from the data in it, and the saved sums end with it."""
    os.utime(folder / (sport + ".json"), (at, at))
    _drop(folder, sport)


# ---------------------------------------------------------------- the saved sums: JSON lines, written and read in batches

def _lines(c, state):
    stats, roles, others = {}, {}, {}
    leagues = {}

    def number(table, key):
        return table.setdefault(key, len(table))

    def batches(rows):
        batch = []
        for row in rows:
            batch.append(row)
            if len(batch) == _BATCH:
                yield batch
                batch = []
        if batch:
            yield batch
    yield dict(state, version=VERSION, sport=c.sport, at=c.at, ids=len(c.player_ids), labels=c.labels)
    for batch in batches(c.game_ids):
        yield {"games": batch}
    for batch in batches(c.players.items()):
        yield {"players": batch}
    for batch in batches(c.names.items()):
        yield {"names": batch}
    for batch in batches(c.cells.items()):
        rows = []
        for (league, stat, role, other), (total, n, games) in batch:
            rows.append([number(leagues, league), number(stats, stat), number(roles, role), number(others, other),
                         total, n, sorted(set(games))])
        yield {"cells": rows}
    yield {"end": [list(t) for t in (leagues, stats, roles, others)]}


def _save(folder, c, state):
    path = _file(folder, c.sport)
    tmp = path.with_suffix(".steps-tmp")
    size = 0
    try:
        with tmp.open("wb") as f:
            for line in _lines(c, state):
                data = json.dumps(line, separators=(",", ":"), allow_nan=False).encode() + b"\n"
                size += len(data)
                if size > MAX_BYTES:
                    raise OverflowError("saved sums over budget")
                f.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _load(folder, sport, at, deadline):
    """(catalog, state) of an unfinished build, or None. Anything unexpected in the file starts a new build."""
    path = _file(folder, sport)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("saved sums over budget")
        try:
            made = (folder / (sport + ".json")).stat().st_mtime
        except OSError:
            made = 0
        with path.open("rb") as f:
            head = json.loads(f.readline())
            # Not younger than the published file: that build ended, only its sums were left behind.
            if (head["version"] != VERSION or head["sport"] != sport or not 0 <= at - head["at"] < MAX_AGE
                    or head["at"] <= made or type(head["after"]) is not str or len(head["source"]) != 6):
                raise ValueError("another build")
            c = Catalog(sport, head["at"], reader._SOURCES[sport], deadline=deadline)
            c.labels = head["labels"]
            teams = head.get("teams", None if sport in ("nhl", "mlb") else {})
            if type(teams) is not dict:
                raise ValueError("no team labels")
            # Only the number of known players matters: a player's games never cross two turns.
            c.player_ids = dict.fromkeys(range(head["ids"]))
            cells, end = [], None
            for line in f:
                reader._check(deadline)
                part = json.loads(line)
                for league, game in part.get("games", ()):
                    c.game_ids[league, game] = len(c.game_ids)
                c.players.update(part.get("players", ()))
                for (league, other), (when, name, tid) in part.get("names", ()):
                    c.names[league, other] = tuple(when), name, tid
                for *key, total, n, games in part.get("cells", ()):
                    cells.append((key, [total, n, array("I", games)]))
                end = part.get("end")
            leagues, stats, roles, others = end                 # last line, so a cut file never passes
        for (a, b, d, e), cell in cells:
            c.cells[leagues[a], stats[b], roles[d], others[e]] = cell
            c.team_samples += len(cell[2])
        return c, dict({k: head[k] for k in ("after", "done", "source")}, teams=teams)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
        if isinstance(exc, TimeoutError):
            raise
        _drop(folder, sport)
        return None


# ---------------------------------------------------------------- one turn

def _read(db, path, c, state, deadline, guard):
    """Add whole players until the league, the time or the memory ends. -> the memory error that ended it, or None."""
    add = reader._adder(path.parent, c, deadline, state["teams"])
    moved = False
    for pid, games in reader._players(db, c, deadline, state["after"], state["source"][4]):
        add(games)
        # A game is counted once per player, and this player is complete: nothing to remember for the next one.
        c.seen.clear()
        state["after"], moved = pid, True
        if time.monotonic() >= deadline - SAVE:
            return None
        if guard:
            try:
                guard()
            except RuntimeError as pressure:
                if not moved:
                    raise
                return pressure
    state["done"] = True
    return None


def _turn(sport, at, deadline, guard, folder):
    path = reader.config.DATA_DIR / "new_sports" / sport / "history.db"
    if not path.is_file():
        _drop(folder, sport)
        reader.failed = "no_file"
        return None
    if guard:
        guard()
    saved = _load(folder, sport, at, deadline)
    if saved and saved[1]["done"]:
        # Finished sums wait for the next turn too: a replaced or cut history means they no longer describe it.
        with reader._reader(path, deadline) as db:
            if not reader._same_source(db, path, saved[1]["source"]):
                saved = None
    if saved is None or not saved[1]["done"]:
        with reader._reader(path, deadline) as db:
            if saved and not reader._same_source(db, path, saved[1]["source"]):
                saved = None
            if saved:
                c, state = saved
            else:
                c = Catalog(sport, at, reader._SOURCES[sport], deadline=deadline)
                state = {"after": "", "done": False, "source": reader._source(db, path),
                         "teams": reader._team_labels(path.parent, c, deadline)}
            pressure = _read(db, path, c, state, deadline, guard)
        _save(folder, c, state)
        if pressure or not state["done"] or time.monotonic() > deadline - FINISH:
            reader.failed = "step"
            return None
    else:
        c, _ = saved
    c.guard = guard
    reader._labels(c)
    doc = c.finish()
    reader._check(deadline)
    if doc["players"]:
        return doc
    _drop(folder, sport)
    reader.failed = "no_players"
    return None


def build(sport, at, deadline, guard, folder):
    """A complete catalog, or None with the word in research_catalog.failed ("step" = the league is not read to its end)."""
    reader.failed = ""
    try:
        return _turn(sport, at, deadline, guard, folder)
    except RuntimeError:
        raise                                                   # the caller's memory guard
    except Exception as exc:
        reader.failed = reader.reason(exc, deadline)
        if reader.failed not in ("time", "storage", "skipped_memory"):
            _drop(folder, sport)                                # the same rows would fail again: read new ones
        return None
