"""ir-1 (expansion-elig-1204, PREREG_ADDENDUM_2 section 3): collector-declared ingestion ramps.

A source that starts reading a whole competition (a FotMob league the detail collector never read, a newer ESPN
competition whose summaries were never read) fills every player's history one date per run. Until the collector says the
backlog is read, those rows are partial for everyone, so research leaves them out (the player is shown and forecast as if
the source had not started: 0-game rows are Lean through thin-3 / elig-1).

  ir-1  EXPANSION_INGEST_RAMP  default ON (containment), rollback =0 (research reads the rows as before; the collectors
        keep writing the marker file, which nothing else reads)

The marker file is written ONLY by the collectors, and BEFORE the first row of a declared ramp is persisted. Absent file or
key = no ramp declared = no change. Pure helpers + small file I/O; never raises into a collector or research.
"""
import json
import os

VERSION = 'ir-1'
FILE = 'ingest-ramps.json'


def on():
    return os.environ.get('EXPANSION_INGEST_RAMP', '1').strip().lower() not in ('0', 'false', 'off', 'no')


def load(directory):
    try:
        doc = json.loads((directory / FILE).read_text(encoding='utf-8'))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save(directory, ramps):
    from .expansion_history import atomic_json
    atomic_json(directory / FILE, ramps)


def _key(competition, source):
    return f'{competition}|{source}'


def declare(ramps, competition, source, total, processed, now):
    """Declare a ramp when the collector has finals of `competition` to read and has processed none of them before
    (a source starting on a competition). Never re-declares a known key. -> True when declared."""
    k = _key(competition, source)
    if k in ramps or total <= 0 or processed > 0:
        return False
    ramps[k] = {'version': VERSION, 'began': now, 'complete': False, 'total': total, 'processed': 0}
    return True


def settle(ramps, competition, source, total, processed, now):
    """Update a declared, still incomplete ramp; latch complete once every known final is processed. -> True when changed."""
    k = _key(competition, source)
    row = ramps.get(k)
    if not isinstance(row, dict) or row.get('complete'):
        return False
    row.update(total=total, processed=processed)
    if total > 0 and processed >= total:
        row.update(complete=True, completed_at=now)
    return True


def incomplete(ramps, competition):
    """Sources whose ramp in `competition` is declared and not complete (frozenset)."""
    out = set()
    for k, v in (ramps or {}).items():
        comp, _, source = str(k).partition('|')
        if comp == competition and isinstance(v, dict) and not v.get('complete'):
            out.add(source)
    return frozenset(out)


def reads(g, sources):
    """Does history row `g` read any of `sources` (its count 'source', or a part of a component's packed 'sources')?"""
    packed = str(g.get('sources') or '')
    return g.get('source') in sources or any(f'{s}:' in packed for s in sources)


def strip(games, sources):
    """games without any row that reads one of `sources`."""
    if not sources or not games:
        return games
    return [g for g in games if not reads(g, sources)]


def collector_pass(directory, competition_finals, source, now):
    """Collector hook. competition_finals: {competition: (total finals known, processed before this run)}. Declares new
    ramps and saves the file BEFORE the caller persists anything. -> the competitions with an open ramp of `source`."""
    ramps = load(directory)
    changed = False
    for comp, (total, processed) in competition_finals.items():
        changed |= declare(ramps, comp, source, total, processed, now)
    if changed:
        save(directory, ramps)
    return {c for c in competition_finals if source in incomplete(ramps, c)}


def settle_pass(directory, competition_finals, source, now):
    """Collector hook after the run: {competition: (total, processed now)} -> latch completed ramps of `source` (the file is
    re-read first, so another collector's declarations are kept; saved only when changed)."""
    ramps = load(directory)
    changed = False
    for comp, (total, processed) in competition_finals.items():
        changed |= settle(ramps, comp, source, total, processed, now)
    if changed:
        save(directory, ramps)
