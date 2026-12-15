"""Prospective NBA starter input to the registered nmr-1 minutes model.

The fitted model, original recorder and archived comparisons are immutable.
A separate input version also flows into n8r-1's parent-version digest.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta

from .. import identity
from .. import nba_lineups as feed
from . import fwdrec, nmr1

# First Eastern slate with the new collection path. This is a data-version
# boundary, independent of the original A17 protocol registration.
FIRST_DAY = "2026-12-15"


def active(at):
    return feed.enabled() and identity.us_date(at) >= FIRST_DAY


def _snapshot(con, event_id, start, at):
    """Latest complete event observation as of the forecast, never current.last_seen_at."""
    if con is None or not re.fullmatch(r"nba:espn:[1-9][0-9]{0,11}", event_id):
        return None
    tip, cutoff = feed.utc(start), feed.utc(at)
    if not cutoff < tip <= cutoff + feed.WINDOW:
        return None
    raw = fwdrec.raw_event(event_id)
    row = con.execute(
        """SELECT id, observed_at, start_at, source, payload FROM news
           WHERE sport='sports' AND league='nba' AND event=? AND kind=? AND scope=? AND subject=?
             AND observed_at<=? ORDER BY observed_at DESC,id DESC LIMIT 1""",
        (raw, feed.KIND, "event:nba:" + raw, event_id, feed.iso(cutoff)),
    ).fetchone()
    if not row or row[2] != feed.iso(tip) or row[3] != feed.PROVIDER:
        return None
    snap = json.loads(row[4])
    if (
        snap.get("version") != feed.KIND
        or snap.get("platform") != feed.PROVIDER
        or snap.get("status") != 1
        or snap.get("day") != feed.eastern(tip).strftime("%Y%m%d")
        or snap.get("start") != row[2]
        or not re.fullmatch(r"[0-9]{10}", snap["game"])
    ):
        return None
    observed = feed.utc(row[1])
    modified, response, scraped = (feed.utc(snap[k]) for k in ("modified_at", "response_at", "scraped_at"))
    if not cutoff - feed.AGE <= modified <= response <= scraped <= observed <= cutoff:
        return None
    return dict(snap, observed_at=row[1], archive_row=row[0])


def _role(snap, event, u, at, wall):
    if not snap or not event or event.status != "scheduled" or event.league != "nba":
        return None
    if (
        event.event_id != u["game_id"]
        or event.start_utc != u["start_utc"]
        or event.start_utc != snap["start"]
        or feed.utc(event.known_at) > feed.utc(at)
        or u["home"] not in (0, 1)
    ):
        return None
    home, away = snap["home"], snap["away"]
    if (
        identity.team_id("nba", home["id"]) != event.home_team_id
        or identity.team_id("nba", away["id"]) != event.away_team_id
        or home["id"] == away["id"]
        or home["nba"] == away["nba"]
    ):
        return None
    side, opp = (home, away) if u["home"] else (away, home)
    if side["abbr"] != u["team"] or opp["abbr"] != u["opp"]:
        return None
    players = side.get("starters", ())
    if (
        len(players) != 5
        or {p["position"] for p in players} != feed.POSITIONS
        or len({feed._id(p["nba"]) for p in players}) != 5
        or len({feed._id(p["espn"]) for p in players}) != 5
    ):
        return None
    seen, cutoff, tip = feed.utc(snap["observed_at"]), feed.utc(at), feed.utc(snap["start"])
    if not seen <= cutoff <= wall < tip:
        return None
    for p in players:
        if (
            not wall - feed.AGE <= feed.utc(p["source_at"]) <= feed.utc(snap["modified_at"])
            or not wall - timedelta(hours=12) <= feed.utc(p["roster_at"]) <= seen
        ):
            return None
    p = next((p for p in players if identity.player_id("nba", p["espn"]) == u["player_id"]), None)
    if p is None:
        return None
    return {
        **p,
        **{
            k: snap[k]
            for k in (
                "archive_row",
                "observed_at",
                "platform",
                "version",
                "game",
                "day",
                "modified_at",
                "response_at",
                "scraped_at",
            )
        },
    }


def _overlay(c, evidence):
    # Only the target's starter feature changes. Do not pass the new
    # evidence through availability.ruling or promote unknown team health.
    av = c["availability"]
    key = evidence["espn"]
    target = av["players"].get(key)
    if not target or target["out"]:
        return None
    existing = target["lineup"] or {}
    if (
        existing.get("starter") is not None
        or existing.get("active") is False
        or existing.get("did_not_play") is True
    ):
        return None
    changed = dict(
        target,
        lineup=dict(existing, starter=True),
        lineup_observed_at=evidence["observed_at"],
        lineup_row=evidence["archive_row"],
    )
    newest = max(av.get("newest_observed") or "", evidence["observed_at"])
    return dict(av, players={**av["players"], key: changed}, newest_observed=newest)


class Recorder(nmr1.Recorder):
    def __init__(self, scon, hcon, forecast_at, *, art, events, path=None, log=None):
        # Keep both components of the immutable version legible. The parent
        # n8r-1 recorder also incorporates this string in its own digest.
        bundle = dict(art, sha=art["sha"] + "+" + feed.KIND)
        self.events, self._snaps, self._batches = events, {}, []
        self.stats = {
            "version": feed.KIND,
            "parameters": art["sha"],
            "players": 0,
            "errors": 0,
            "sealed": 0,
            "by_platform": {},
            "by_stat": {},
        }

        def on_seal(info):
            if "nmr1_seal" in info:
                self._batches.append(info["nmr1_seal"])
            if log is not None:
                log(info)

        super().__init__(scon, hcon, forecast_at, path=path, art=bundle, log=on_seal)
        self.c["nba_starters"] = self.stats

    def _candidate(self, market, urow, start, event_id):
        key = (urow["game_id"], urow["player_id"])
        cached = key in self._core
        base = super()._candidate(market, urow, start, event_id)
        if cached or not base.get("ok") or "lineup_missing" not in base["flags"]:
            return base
        try:
            if event_id != urow["game_id"]:
                return base
            at = self.forecast_at
            if event_id not in self._snaps:
                self._snaps[event_id] = _snapshot(self.ncon, event_id, start, at)
            evidence = _role(self._snaps[event_id], self.events.get(event_id), urow, at, feed.utc(fwdrec._now()))
            if not evidence:
                return base
            av = _overlay(self._core[key], evidence)
            if av is None:
                return base
            c = nmr1.core(self.bx, self.art["params"], urow, at, lambda ids: av)
            if not c["ok"] or "lineup_missing" in c["flags"]:
                return base
            role = c["components"]["minutes"]["role"]
            role.update(evidence, minutes_without_confirmation=self._core[key]["minutes"])
            c["flags"].append(feed.KIND)
            result = nmr1.stat_forecast(c, self.art["params"], market)
            self._core[key] = c
            self.stats["players"] += 1
            return result
        except Exception:  # noqa: BLE001 - the existing forecast survives an unavailable supplement
            self.stats["errors"] += 1
            return base

    def _finish(self):
        super()._finish()
        # Count actual newly sealed forecasts, excluding caps, unchanged
        # offers, pre-registration, late reads, and abstentions.
        if not self.stats["players"]:
            return
        for batch in self._batches:
            for platform, stat, raw in self.con.execute(
                "SELECT platform,stat,row_json FROM nmr1_rows WHERE batch_id=? AND candidate IS NOT NULL", (batch,)
            ):
                if feed.KIND in json.loads(raw)["flags"]:
                    for field, key in (("by_platform", platform), ("by_stat", stat)):
                        by = self.stats[field]
                        by[key] = by.get(key, 0) + 1
                    self.stats["sealed"] += 1
