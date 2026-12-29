"""Keep a recent verified PrizePicks tip or kickoff from sliding into live play.

Examples from Dec 29 UTC: NOP/TOR moved by 10 minutes and CLE/BOS by
13. The latter still said "created" 112 seconds after its reported start.
This private receipt only shortens eligibility. It cannot admit a price,
resolve an athlete, or change the provider's current start or price terms.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import re

from history_point import ladders

FILE = "pp-fixture-locks.json"
MAX_BYTES, MAX_GAMES = 16384, 64
LOOKAHEAD = 3600


def _valid(identity, start, at):
    code, gid, external, away, home, day = identity
    return (code in ("NBA", "NFL") and re.fullmatch(r"[1-9][0-9]{0,19}", gid)
            and re.fullmatch(code + r"_game_[a-zA-Z0-9]{6,64}", external)
            and away != home and all(re.fullmatch(r"[A-Z]{2,5}", t) for t in (away, home))
            and type(day) is int and type(start) is int and start % 60 == 0
            and at - ladders.TIP_DELAY < start <= at + LOOKAHEAD)


def _read(path, at):
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) <= MAX_BYTES:
            saved, rows = json.loads(raw)
            if type(saved) in (int, float) and saved > at:
                return None  # An older read must not overwrite newer evidence.
            if (type(saved) in (int, float) and 0 <= at - saved < LOOKAHEAD + ladders.TIP_DELAY
                    and isinstance(rows, list) and len(rows) <= MAX_GAMES):
                result = {}
                for *fields, start in rows:
                    identity = tuple(fields)
                    if not _valid(identity, start, saved) or identity in result:
                        return {}
                    if _valid(identity, start, at):
                        result[identity] = start
                return result
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        pass
    return {}


def observe(obs, root, at):
    """After validation, before filtering. Missing offers never erase a recent lock."""
    path = Path(root) / FILE
    saved = _read(path, at)
    if saved is None:
        return {}
    before = saved.copy()
    caps = {}
    for code, clocks in (("NBA", obs.nba_clocks), ("NFL", obs.nfl_clocks)):
        for key, external in clocks.items():
            if not isinstance(key, tuple) or key[0] != "game":
                continue
            try:
                # These clocks exist only on a typed non-live game whose native
                # external ID, league and status agree with its metadata.
                game = obs.refs.get(key, obs.ladder_refs.get(key))
                if not game or game[5] != code or game[4] or obs.ladder_refs.get(key, game) != game:
                    continue
                dt = datetime.fromisoformat(game[0].replace("Z", "+00:00"))
                identity = code, key[1], external, game[2], game[3], dt.date().toordinal()
                if not dt.tzinfo or dt.microsecond or not _valid(identity, int(dt.timestamp()), at):
                    continue
                current = int(dt.timestamp())
                earlier = before.get(identity)
                # A new day, game, team order or substantial reschedule is
                # independent. Short increases always compare to the original.
                if earlier and 0 < current - earlier <= ladders.TIP_DELAY:
                    caps.setdefault(code.lower(), {})[key[1]] = [earlier, current]
                else:
                    saved[identity] = current
            except (AttributeError, TypeError, ValueError, OverflowError, OSError):
                continue
    if saved != before:
        try:
            rows = [[*k, v] for k, v in sorted(saved.items(), key=lambda pair: pair[1])[:MAX_GAMES]]
            tmp = path.with_suffix(".part")
            tmp.write_text(json.dumps([at, rows], separators=(",", ":")), encoding="ascii")
            os.replace(tmp, path)
        except OSError:
            pass  # Previously verified caps still apply to this publication.
    return caps


def constrain(doc, caps, closed):
    """Apply only to eligible, deduplicated rows after the normal price checks."""
    at = doc["at"]
    active = {}

    def keep(row, choices=None):
        gid, start = (row[2], row[1]) if choices is None else (row[1], row[0])
        proof = caps.get(gid)
        if not proof or start <= proof[0]:
            return True
        if proof[0] <= at:
            if choices is None:
                closed[row[0]] = ("standard", gid)
            else:
                for rid, kind, *_ in choices:
                    closed[rid] = (kind, gid)
            return False
        active[gid] = proof
        # Standard rows already support an earlier expiry. Legacy ladder
        # readers reject an extended identity instead of extending its price.
        row.append(proof[0])
        return True

    doc["rows"] = [r for r in doc["rows"] if keep(r)]
    if doc.get("ladders"):
        doc["ladders"] = [pair for pair in doc["ladders"] if keep(*pair)]
    if active:
        doc["prior_locks"] = active
