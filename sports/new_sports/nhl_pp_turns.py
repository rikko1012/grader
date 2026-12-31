"""Whose turn it is among the PrizePicks hockey lines that still need a read.

One pass has 3 s. Lines whose games are already verified in memory (nhl_pp_keep) need no read, yet 48 unread full-game lines
went before the saved first-period lines. On a growing board the pass ended inside those 48: on Dec 30 at 19:18Z 311
unchanged first-period lines went out bare behind them.

Now every line that needs no read goes first. The rest of the pass belongs to the lines that need one: the lines
that waited longest since their last turn, where a start within the hour counts as ten minutes more, then the soonest start. A skater's full-game and
first-period lines use the same two pages and stay together, except on a cold board of 400 unread full games: there the
full games stay in one block, because member_research reads pages already in memory first within such a block. As before, 48
unread full games keep their bytes when the wire is almost full, so saved first periods cannot shut them out for good.

The file holds only a time per line: when it last had a turn, or was first listed. No game, player, price or proof, so it
can never bring a value back. A changed offer has another key and is a new line. A lost file costs the order, nothing else.

SPORTS_NHL_PP_TURNS_1230 ("1" by default). "0" = the order as before, no file.
SPORTS_NHL_PP_DUE_ORDER_1231 (opt-in with "1"). Ordinary ties protect new full games by default.
"""
import json
import os

from offer_contracts import new_sports_prices as wire
from .nhl_pp_facts import BAD, _publish, _raw

NAME = ".nhl-pp-turns-v1.bin"
LIMIT = 400_000
LIFE = 1800         # between two passes, as in nhl_pp_keep
SOON = 3600
AHEAD = 600
BLOCK = 400                 # member_research._pp_window
FULL, BYTES = 48, 1700      # ordinary turn and mixed-board estimate
DUE_BYTES = 2048           # space per waiting full game when ties favor index checks


def enabled():
    return os.getenv("SPORTS_NHL_PP_TURNS_1230", "1") == "1"


class Turns:
    def __init__(self, directory, at):
        self.path = directory / NAME
        self.at = int(wire.ts(at))
        self.last = {}
        self.had, self.current, self.full = set(), None, set()
        self.per_line = BYTES
        try:
            with self.path.open("rb") as f:
                blob = f.read(LIMIT + 1)[32:]       # behind the checksum _publish writes. A torn file is not valid JSON.
            written, last = json.loads(blob)
            if 0 <= self.at - written < LIFE and all(type(t) is int and t <= written for t in last.values()):
                self.last = last
        except BAD:
            pass

    def order(self, rows, ready, hint, checks=()):
        starts, skaters = {}, {}
        # A few new lines can consume the clock before hundreds of equally
        # old index checks. Only break ties within one turn of new lines.
        # None of the unchecked keys belongs to the verified prefix.
        if checks and not 0 < sum(r["_ladder_key"] not in ready and r["_ladder_key"] not in checks
                                  for r in rows) <= FULL:
            checks = ()
        block = not checks and sum(r["offer"]["scope"] != "first_period" and r["_ladder_key"] not in ready
                                   for r in rows) >= BLOCK

        def key(row):
            o, name = row["offer"], row["_ladder_key"]
            start = o["start"]
            if start not in starts:
                starts[start] = wire.ts(start)
            start, first = starts[start], o["scope"] == "first_period"
            later = start - self.at > SOON
            if name in ready:
                return 0, first, later
            # A reading order only. Every line still proves its own skater and game.
            place = skaters.setdefault((o["start"], hint(o) or o["player_id"]), len(skaters))
            # The last hour before a start counts as AHEAD seconds of waiting, so later games still get their turn.
            waited = self.last.get(name[:16], self.at) - (0 if later else AHEAD)
            return 1, later and block and first, waited, start, name not in checks, place, first
        rows = sorted(rows, key=key)
        unread = [r["_ladder_key"][:16] for r in rows if r["_ladder_key"] not in ready and r["offer"]["scope"] != "first_period"]
        self.full = set(unread[:FULL])
        # Reserve extra room for a long log and its player link only when
        # reordering. Charging every offer (including periods) the full-game
        # reserve would block the tie break on otherwise roomy mixed boards.
        self.per_line = DUE_BYTES if checks else BYTES
        if checks:
            # Equal-age checks can move a new full game past the first 48.
            # Keep its bytes until it gets a turn, even if logs run large.
            self.full.update(r["_ladder_key"][:16] for r in rows if r["offer"]["scope"] != "first_period"
                             and r["_ladder_key"] not in ready and r["_ladder_key"] not in checks)
        return rows

    def held(self):
        return self.per_line * len(self.full)

    def turn(self, row):
        """The line before this one had its whole turn inside the pass. The last one may have been cut and stays in front."""
        if self.current:
            self.had.add(self.current)
            self.full.discard(self.current)
        self.current = row["_ladder_key"][:16]

    def save(self, rows):
        last = {}
        for row in rows:
            name = row["_ladder_key"][:16]
            last[name] = self.at if row.get("research_log") or name in self.had else self.last.get(name, self.at)
        data = _raw([self.at, last])
        if len(data) + 32 <= LIMIT:
            _publish(self.path, data)
