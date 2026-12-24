"""The NBA feature frames of one forecast run, built once (sports-fast-1223).

A run built the whole frame (105k player rows read and decoded from the history, every feature) per half-life pair and
per layer of upcoming games (featurize._layered): 4 times on a night with games today and tomorrow, 37 s live. The two
NBA pairs share the minutes half-life, and only the ten S_ columns depend on the other one; the history is the same for
every build. Same values, same column order (tests/test_forward_frames_1223.py). SPORTS_FORWARD_FRAMES_ONCE=0: off.
"""
from __future__ import annotations

import os

from .frame import Frame


def on():
    return os.environ.get("SPORTS_FORWARD_FRAMES_ONCE", "1").strip().lower() not in ("0", "false", "off", "no")


class Frames:
    def __init__(self, league, con, as_of, upcoming, absences, half_lives):
        self.args = league, con, as_of, upcoming, absences
        self.pairs = sorted({tuple(h) for h in half_lives})
        self.base = self.h_min = self.first = None

    def get(self, hl):
        """The frame forward._frame_asof(league, con, hl, ...) builds. The caller drops its previous frame first."""
        from . import featurize, forward
        league, con, as_of, up, absences = self.args
        if league != "nba" or not on():
            return forward._frame_asof(league, con, hl, as_of, upcoming=up, absences=absences)
        if self.base is None or self.h_min != hl[0]:
            self.base = None
            self.h_min, rates = hl[0], [r for m, r in self.pairs if m == hl[0] and r != hl[1]]
            self.first = hl[1]
            self.base = featurize.nba_frame(con, h_min=hl[0], h_rate=hl[1], upcoming=up, as_of=as_of, absences=absences,
                                            with_lags=False, more_rates=rates, tables={})
        tag = "" if hl[1] == self.first else f"@{hl[1]:g}"
        cols = {c: self.base.cols[c + tag] if c.startswith("S_") else v
                for c, v in self.base.cols.items() if "@" not in c}
        out = Frame(cols, self.base.attrs)
        if hl == self.pairs[-1]:
            self.base = None                             # the last pair: only the caller's frame stays
        return out
