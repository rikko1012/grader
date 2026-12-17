"""Private pregame P1 baseline alongside the frozen n8r-1 research pair.

Only the player and history documents for the *same published quote* are
read. The filesystem publication clock must precede the original forecast
cutoff. A later board may not reconstruct, correct or backfill this receipt.
This says what P1 was available, not whether a member saw it.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import time

from forecast_feedback import opportunity as op
import history_point

MARKETS = {"pra": ("pts", "reb", "ast"), "pr": ("pts", "reb"),
           "pa": ("pts", "ast"), "ra": ("reb", "ast")}
VERSION = "nba-p1-combos-1"
REGISTERED = "2026-12-17T14:06:22Z"
AGE = 1800
MAX_PLAYERS = 72
MAX_FILE = 768 * 1024
MAX_BYTES = 24 * 1024 * 1024
BUDGET = .20


class Missing(Exception):
    pass


def _need(ok, reason):
    if not ok:
        raise Missing(reason)


def _offer_key(row):
    return [row[k] for k in op.IDENTITY + (
        "offer_record_id", "line", "start", "variant", "version",
        "candidate_version", "baseline_forecast_id", "forecast_at", "issued",
        "stored_control_at", "quote",
    )]


def _bind(row, payload):
    return op.digest([_offer_key(row), payload])[:24]


def _sides(quote):
    return tuple(sorted((s["side"], s["offered"], s["price_format"], s.get("price"),
                         s.get("multiplier")) for s in quote["sides"]))


def _population(row):
    return (row["sport"] == "nba" and row["period"] == "full_game" and row["stat"] in MARKETS
            and row["control"] == "research" and row["version"].startswith("research:nba8-1:")
            and row["candidate_version"].startswith("n8r-1:") and row["environment"] == "production"
            and row["first_observation"] is True and row["promotional"] is False
            and re.fullmatch(r"nba:espn:[1-9][0-9]{0,14}", row["event"])
            and re.fullmatch(r"nba:player:espn:[1-9][0-9]{0,14}", row["player"])
            and row["sides_offered"] == ["over", "under"]
            and (row["platform"], row["variant"]) in {("prizepicks", "standard"), ("underdog", "balanced")})


def _check(row, info, sealed):
    _need(_population(row), "population")
    _need(info["version"] == VERSION and info["model"] == "history-p1", "version")
    seen, asof, built, published, at, issued, seal = map(op.ts, (
        info["seen"], info["as_of"], info["built"], info["published"],
        row["forecast_at"], row["issued"], sealed,
    ))
    _need(op.ts(REGISTERED) <= at == op.ts(row["baseline_at"]) and
          seen <= asof <= built <= published <= at <= issued <= seal < op.ts(row["start"]) and
          seal - seen <= AGE and op.ts(row["known"]) <= at and
          op.ts(row["stored_control_at"]) <= at, "clock")
    _need(type(info["n"]) is int and 3 <= info["n"] <= 20 and
          op.number(info["projection"]) and 0 <= info["projection"] <= 250 and
          date.fromisoformat(info["through"]) <= datetime.fromtimestamp(asof, timezone.utc).date() and
          re.fullmatch("[0-9a-f]{64}", info["history"]), "point")


def validate(row, sealed):
    """Validate the embedded comparison after the parent batch's digest."""
    info = dict(row["p1_reference"])
    key = info.pop("binding")
    _check(row, info, sealed)
    _need(_bind(row, info) == key, "binding")
    return info


def _point(history, event, stat, as_of):
    # Exactly board_view.player_rows' inputs. Validate the effective records
    # rather than treating a missing component or an unplayed game as zero.
    samples, provenance = [], []
    for game in history:
        if game["participation"] != "played":
            continue
        value = game["values"].get(stat)
        if value is None:
            continue
        eid, start, seen = game["event_id"], game["start_utc"], game["observed_at"]
        keys = MARKETS[stat]
        parts = [game["parts"][p] for p in keys]
        ids = [game["record_ids"][p] for p in keys]
        _need(re.fullmatch(r"nba:espn:[1-9][0-9]{0,14}", eid)
              and eid != event and op.ts(start) < op.ts(seen) <= op.ts(as_of)
              and all(op.number(v) and v >= 0 for v in parts)
              and op.number(value) and sum(parts) == value and all(ids)
              and len(set(ids)) == len(ids), "history")
        samples.append((eid, start, value))
        provenance.append((eid, start, value, seen, ids))
        if len(samples) == 20:
            break
    value = history_point.estimate(samples, event, before=as_of)
    _need(value is not None, "short_or_ambiguous")
    return dict(value, history=op.digest(provenance))


class Reader:
    """Per-recorder, bounded by time, bytes and a player count. No DB reads."""

    def __init__(self, cutoff):
        from .. import config
        self.root = Path(config.DATA_DIR) / "snapshots" / "nba"
        self.cutoff = op.ts(cutoff)
        self.left = BUDGET
        self.size = 0
        self.cache = {}
        self.counts = Counter()
        header, published = self.read("manifest.json")
        self.meta = {k: header[k] for k in ("version", "league", "built_at", "as_of")}
        self.published = published
        _need(header["league"] == "nba" and header["version"] == "ui-snap-1" and
              self.cutoff-AGE <= op.ts(header["as_of"]) <= op.ts(header["built_at"])
              <= published <= self.cutoff, "stale_or_future_board")

    def read(self, name):
        with (self.root / name).open("rb") as f:
            status = os.fstat(f.fileno())
            _need(0 < status.st_size <= MAX_FILE and self.size + status.st_size <= MAX_BYTES, "size")
            self.size += status.st_size
            raw = f.read(status.st_size + 1)
            _need(len(raw) == status.st_size, "size")
            return json.loads(raw), status.st_mtime

    def player(self, player):
        _need(re.fullmatch(r"nba:player:espn:[1-9][0-9]{0,14}", player), "player")
        name = player.replace(":", "_") + ".json"
        data = {}
        for part in ("players", "history"):
            doc, written = self.read(part + "/" + name)
            _need(op.ts(self.meta["built_at"]) <= written <= self.published and doc.get("player_id") == player
                  and all(doc.get(k) == v for k, v in self.meta.items()), "board_changed")
            data[part] = doc
        source, games = data["players"], data["history"]["games"]
        _need(data["history"].get("family") == "basketball" and 3 <= len(games) <= 60 and
              source["history"]["games"] == len(games), "history_length")
        events = source.get("events") or {}
        if not events and source.get("next_event"):
            events = {source["next_event"]["event_id"]: source["next_event"]}
        by_id = {}
        for m in source["markets"]:
            event, stat = m["event_id"], m["stat"]
            if stat not in MARKETS or m["scope"] != "full_game" or event not in events:
                continue
            _need(m["player_id"] == player and events[event]["event_id"] == event, "market_identity")
            point = None
            for q in m["quotes"]:
                if (q.get("forecast_id") or q.get("line_read") or q.get("sc") or q.get("promotional") is not False
                        or q.get("availability") != "open" or q.get("scope") != "full_game"
                        or q.get("platform") not in ("prizepicks", "underdog")
                        or not op.ts(q["observed_at"]) <= op.ts(q["last_seen_at"]) <= op.ts(self.meta["as_of"])
                        or any((q.get("x") or {}).get(k) for k in ("b", "wh"))
                        or sorted(s["side"] for s in q["sides"] if s["offered"]) != ["over", "under"]):
                    continue
                rid = q["record_id"]
                _need(rid not in by_id, "ambiguous_quote")
                if point is None:
                    try:
                        point = _point(games, event, stat, self.meta["as_of"])
                    except Missing:
                        break
                key = (event, stat, events[event]["start_utc"], q["platform"], str(q["offer_id"]),
                       str(q["revision"]), q["line"], q["variant"], q.get("source_stat"), _sides(q))
                by_id[rid] = (key, dict(point, version=VERSION, seen=q["last_seen_at"], as_of=self.meta["as_of"],
                                         built=self.meta["built_at"], published=op.iso(self.published)))
        return by_id

    def prepare(self, pending):
        start = time.monotonic()
        try:
            for _, offer, *_ in pending:
                pid = offer.player_id
                if pid in self.cache:
                    continue
                if len(self.cache) >= MAX_PLAYERS or time.monotonic()-start >= self.left:
                    self.counts["budget"] += 1
                    return
                try:
                    self.cache[pid] = self.player(pid)
                except Missing as exc:
                    self.counts[str(exc)] += 1
                    self.cache[pid] = {}
                except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError):
                    self.counts["invalid_files"] += 1
                    self.cache[pid] = {}
        finally:
            self.left = max(0., self.left - (time.monotonic()-start))

    def attach(self, row):
        try:
            _need(_population(row), "population")
            item = self.cache.get(row["player"], {}).get(row["offer_record_id"])
            _need(item is not None, "no_exact_quote")
            key, info = item
            current = tuple(row[k] for k in ("event", "stat", "start", "platform", "offer",
                                             "revision", "line", "variant"))
            _need(key == (*current, row["quote"]["source_stat"], _sides(row["quote"])), "quote_changed")
            _check(row, info, row["issued"])
            self.counts["matched"] += 1
            return dict(row, p1_reference=dict(info, binding=_bind(row, info)))
        except Missing as exc:
            self.counts[str(exc)] += 1
            return row


def prepare(recorder, market, pending):
    if (market not in MARKETS or not isinstance(pending, (tuple, list)) or
            os.getenv("SPORTS_NBA_P1_RECEIPTS", "1").strip().lower() not in
            ("1", "true", "yes", "on")
            or not op.on("nba") or op.ts(recorder.forecast_at) < op.ts(REGISTERED)):
        return None
    if not hasattr(recorder, "_p1_reader"):
        recorder._p1_reader = None
        try:
            recorder._p1_reader = Reader(recorder.forecast_at)
        except (Missing, OSError, TypeError, ValueError, KeyError):
            recorder.c["p1_board_unavailable"] = 1
    reader = recorder._p1_reader
    if reader is not None:
        reader.prepare(pending)
        recorder.c["p1_diagnostic"] = reader.counts
    return reader
