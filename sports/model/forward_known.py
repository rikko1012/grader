"""Which stored forecast each input key of the last run named, and where (sports-fast-1223).

A run makes ~2,000 forecasts and finds ~98% of them stored already. Each cost four reads of a page chosen by a hash (the
forecast's own id, its input key, that key's row, its saved inputs) in files of 17.6 and 3 GB: 28.5 s for 1,106 NBA offers
live. This remembers, per league, input key -> [row in forecast_keys, forecast id, saved inputs seen] of the forecasts the
last run made, so store.reconfirm goes to the row itself. It is checked there: another key or id in that row (a rebuilt
table) is the ordinary put. Read from nothing every FULL_EVERY_H hours. SPORTS_FORWARD_KNOWN=0: off.
"""
from __future__ import annotations

import json
import os
import time

from .. import config, store

V = 1
FULL_EVERY_H = 4.0


def on():
    return os.environ.get("SPORTS_FORWARD_KNOWN", "1").strip().lower() not in ("0", "false", "off", "no")


def path(league):
    return config.DATA_DIR / "model" / f"forward_known_{league}.json"


class Known:
    def __init__(self, league):
        self.league, self.old, self.new, self.key = league, {}, {}, None
        self.full_at, self.hits = time.time(), 0
        try:
            d = json.loads(path(league).read_text(encoding="utf-8"))
            if d["v"] == V and d["league"] == league and 0 <= time.time() - d["full_at"] < FULL_EVERY_H * 3600 and all(
                    type(e[0]) is int and type(e[1]) is str and type(e[2]) is bool for e in d["keys"].values()):
                self.old, self.full_at = d["keys"], d["full_at"]
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            pass

    def again(self, con, fc):
        """store.put(con, fc, commit=False)'s answer from the remembered row, or None: ask store.put."""
        self.key = store.forecast_key(fc)
        e = self.old.get(self.key)
        if e is None:
            return None
        res = store.reconfirm(con, fc, self.key, e[0], e[1])
        if res is not None:
            self.new[self.key] = list(e)
            self.hits += 1
        return res

    def made(self, res):
        """store.put's answer for the forecast again() was just asked about."""
        if res["status"] in ("unchanged", "inserted"):
            self.new[self.key] = [None, res["record_id"], False]

    def inputs_seen(self, res, seen=False):
        """Are the saved inputs of the forecast just put known to be there? (Written once, never removed.)"""
        e = self.new.get(self.key)
        if e is None or e[1] != res["record_id"]:
            return False
        e[2] = e[2] or seen
        return e[2]

    def save(self, con):
        """After the league's last commit. Never raises: without the file the next run looks everything up."""
        try:
            need = sorted(k for k, e in self.new.items() if e[0] is None)
            for i in range(0, len(need), 400):
                part = need[i:i + 400]
                for rowid, key in con.execute(
                        f"SELECT rowid, input_key FROM forecast_keys WHERE input_key IN ({','.join('?' * len(part))})", part):
                    self.new[key][0] = rowid
            from .pipeline import _atomic_write
            path(self.league).parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(path(self.league), {"v": V, "league": self.league, "full_at": self.full_at,
                                              "keys": {k: e for k, e in self.new.items() if e[0] is not None}})
        except Exception:                                # noqa: BLE001
            pass
