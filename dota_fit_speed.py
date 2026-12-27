"""Optional training caches. Neither serving nor the model source is modified."""
from copy import deepcopy
import hashlib
import inspect

import dota_projection as engine
import dota_projection_team as teams


# The first pin covers all reads of pre-draft inputs, including lane helpers.
# The second pins the other consumer of the indexed player and team windows.
_PINS = (
    (engine, "531518f331a7a8736c88973149162a4015d56fc123c9d406de819873c9450d41"),
    (teams, "e1aae734dd1a981d5c96b5250bdbe2e1490c4c27261282092d8f940404517935"),
)


def matches():
    """A new dependency on a previously unused field requires a fresh review."""
    try:
        return all(hashlib.sha256(inspect.getsource(module).encode()).hexdigest() == expected
                   for module, expected in _PINS)
    except (OSError, TypeError, UnicodeError):
        return False


def _lineup(player, roster, opponents):
    """Exact player, ordered own five and ordered opposing five, before the draft."""
    if len(roster) != 5 or len(opponents) != 5:
        return None
    key = []
    for p in (player, *roster, *opponents):
        if (type(p) is not dict or 'hero_id' in p or 'hero' in p or 'lane' in p or 'lane_confirmed' in p
                or type(p.get('player_id')) is not int or type(p.get('team_id')) is not int
                or type(p.get('role')) is not int or type(p.get('nickname')) is not str):
            return None
        key.append((p['player_id'], p['team_id'], p['role'], p['nickname']))
    return tuple(key)


class FitHistory(engine.History):
    """Only the fit loop owns this index. Its rows are fixed throughout replay."""

    def __init__(self, maps):
        self._scope = None
        self._windows = {}
        self._facts = {}
        super().__init__(maps)

    def add(self, game):
        self._windows.clear()
        self._facts.clear()
        super().add(game)

    def _select(self, as_of, exclude_series):
        scope = (engine.timestamp(as_of), type(exclude_series), exclude_series)
        if scope != self._scope:
            self._windows.clear()
            self._facts.clear()
            self._scope = scope

    def before(self, rows, as_of, limit=40, exclude_series=None):
        # The pinned engine applies limit only after its stable descending sort.
        # Reuse exact prefixes of one canonical sort on the same indexed list.
        if type(rows) is not list or not rows or type(rows[0]) is not dict or type(limit) is not int:
            return super().before(rows, as_of, limit, exclude_series)
        row = rows[0]
        if limit in (1000, 2000) and rows is self.roles.get(row.get('role')):
            # The original memo already owns the league window for this role.
            # A 5000 request always falls through to the engine below.
            return self.pooled('roles', row['role'], as_of, 5000, exclude_series)[:limit]
        if limit in (40, 80) and rows is self.players.get(row.get('player_id')):
            extent = 80
        elif limit == 500 and rows is self.teams.get(row.get('team_id')):
            extent = 500
        else:
            return super().before(rows, as_of, limit, exclude_series)
        self._select(as_of, exclude_series)
        key = id(rows), extent
        cached = self._windows.get(key)
        if cached is not None and cached[0] is rows:
            return cached[1][:limit]
        window = super().before(rows, as_of, extent, exclude_series)
        if len(self._windows) < 32:
            self._windows[key] = rows, window
        return window[:limit]

    def features(self, player, roster, opponents, as_of, exclude_series=None):
        self._select(as_of, exclude_series)
        key = _lineup(player, roster, opponents)
        if key is not None and key in self._facts:
            return deepcopy(self._facts[key])
        facts = super().features(player, roster, opponents, as_of, exclude_series)
        if key is not None and len(self._facts) < 10:
            # The training loop rekeys the values dictionary. Keep a private copy.
            self._facts[key] = deepcopy(facts)
        return facts
