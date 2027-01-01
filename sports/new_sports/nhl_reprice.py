"""Official NHL identity on an unchanged prop whose payout alone moved.

A private, one-generation roster of commitments to exact published joins.
Never persist a prior price, a projection or a game here.  Only a new official
resolution in this pass can make a commitment usable after a price update.
"""
import hashlib
import json
import os
import time

from offer_contracts import new_sports_prices as wire, nhl_period, nhl_reverified
from . import identity, member as m, nhl_refresh


SWITCH = "SPORTS_NHL_REPRICE_IDS_0101"
FIELD = "nhl_repriced_ids"
NAME = ".nhl-ud-identity-v1.bin"
LIMIT = 384 * 1024
SLOTS = 192
_BAD = nhl_refresh.BAD + (ImportError,)
_IDS = ("event_id", "player_id")


def enabled(env):
    return (env.get(SWITCH, "1") == "1" and os.getenv(SWITCH, "1") == "1"
            and env.get("SCOUT_RESEARCH_1220", "1") != "0"
            and env.get("SCOUT_QUOTE_HISTORY", "1") != "0"
            and env.get(nhl_refresh.SWITCH, "1") == "1")


def _commit(offer, eid, pid):
    # Includes both providers' identifiers, role, team names, line, stat,
    # sides and the exact revision. Observation time has its own clock.
    return wire.digest([[offer[k] for k in m.OFFER_KEYS if k != "observed_at"], eid, pid])


def _generation(directory):
    # Use only metadata here. The web price reader does not load forecast,
    # splits or the optional box-page worker to check the current generation.
    result = []
    for name in (m.SNAPSHOT_NAME, nhl_refresh.NAME):
        f = (directory / name).stat()
        if not f.st_ino or not f.st_size:
            raise ValueError("missing publication")
        result.append([f.st_dev, f.st_ino, f.st_size, f.st_mtime_ns, f.st_ctime_ns])
    return result


def _read(directory, at):
    before = _generation(directory)
    with (directory / NAME).open("rb") as f:
        stamp, raw = f.read(32), f.read(LIMIT)
    if len(raw)+32 > LIMIT or stamp != hashlib.sha256(raw).digest():
        return
    generation, checked, source, rows = json.loads(raw)
    if (generation == before == _generation(directory) and isinstance(rows, dict)
            and 0 <= wire.ts(at) - wire.ts(checked) < m.SNAPSHOT_MAX_AGE_S
            and wire.ts(source) <= wire.ts(checked) and len(rows) <= m.MAX_ROWS):
        return checked, source, rows


def _changed(o, old):
    # Only a real price change. Replaced option IDs, side withdrawals and
    # line changes follow the existing hold path, including when combined.
    if (old["line"] != o["line"] or old["revision"] == o["revision"]
            or set(old["sides"]) != set(o["sides"]) or not nhl_reverified._price(o)):
        return
    previous = dict(o, revision=old["revision"], sides=old["sides"])
    if (not nhl_reverified._price(previous)
            or any(v.get("option_id") != o["sides"][s].get("option_id") for s,v in old["sides"].items())):
        return
    if any(v.get(k) != o["sides"][s].get(k) for s,v in old["sides"].items()
           for k in ("multiplier", "display_decimal_price")):
        return previous


class Bindings:
    def __init__(self):
        self.requests = {}
        self.links = {}
        self.approved = {}
        self.keys = {}
        self.checked = None

    def request(self, rid, raw, old, proof):
        if len(self.requests) < SLOTS and old["line"] == raw["line"]:
            self.requests[rid] = (raw, old["line"], old["revision"], old["sides"], proof)

    def _accept(self, rid, offer, data):
        keys = tuple((k, offer[k]) for k in _IDS)
        for key, official in zip(keys, data[3:5]):
            if self.links.setdefault(key, official) != official:
                self.links[key] = None
        self.keys[rid] = keys
        self.approved[rid] = data

    def _remove_conflicts(self, links):
        for rid, data in list(self.approved.items()):
            if any(self.links.get(key) != official or links.get(key, official) != official
                   for key, official in zip(self.keys[rid], data[3:5])):
                del self.approved[rid]

    def verify(self, directory, events, players, at, memo, deadline):
        """Use only this job's loaded roster. Never open another history page."""
        from .nhl_pending import _FIELDS
        from .settle import identity_problem
        from .nhl_position import unique_roster
        if not self.requests or self.checked is not None:
            return
        self.checked = at
        try:
            earlier, self.source, origins = _read(directory, at)
            tick = wire.ts(at)
            for rid, (raw, line, revision, sides, prior) in self.requests.items():
                if time.monotonic() >= deadline:
                    break
                if rid not in origins:
                    continue
                try:
                    offer = {k: raw.get(k) for k in m.OFFER_KEYS}
                    previous = _changed(offer, dict(line=line, revision=revision, sides=sides))
                    original, seen, stop, eid, pid, last = origins[rid]
                    current = _commit(offer, eid, pid)
                    if (not previous or original != _commit(previous, eid, pid)
                            or last not in (None, current) or not 0 < seen <= wire.ts(earlier)
                            or not seen < wire.ts(offer["observed_at"]) <= tick
                            or not tick < stop <= wire.ts(earlier) + nhl_refresh.LIFE
                            or wire.rid(offer) != rid or prior[:2] != (eid, pid)):
                        continue
                    resolved = identity.resolve(raw, events, players, now=at, memo=memo)
                    proof = resolved["proof"]
                    if (not resolved["resolved"] or resolved["checked_at"] != at
                            or identity_problem(raw, resolved, at=at)
                            or not unique_roster(raw, resolved, players, events)
                            or tuple(resolved[k] for k in _FIELDS) != prior
                            or resolved["source"] != "nhl" or proof.get("roster_basis") or proof.get("delayed_slot")
                            or any(not nhl_period.OFFICIAL.fullmatch(s) for s in (eid, pid)) or eid == pid
                            or any(proof["provider_"+k] != raw[k] for k in _IDS)
                            or wire.ts(resolved["source_start"]) != wire.ts(offer["start"])):
                        continue
                    observations = [wire.ts(proof[f+"_observed_at"]) for f in ("event", "player")]
                    stop = min(stop, min(observations) + m.SOURCE_MAX_AGE_S)
                    if max(observations) <= tick and tick < stop and time.monotonic() < deadline:
                        self._accept(rid, offer, [original, seen, stop, eid, pid, current])
                except _BAD:
                    continue
        except _BAD:
            pass  # No previous, complete publication. A fresh join can start again.
        finally:
            self.requests.clear()
            self._remove_conflicts({})

    def publish(self, directory, doc, records, links):
        from .nhl_pp_facts import _publish
        rows = {}
        at = doc["built_at"]
        source = doc["source"]["last_success"]
        feed = doc["feeds"].get(wire.UD) or {}
        if not source or feed.get("state") != "ok":
            return
        tick = wire.ts(at)
        if not 0 <= tick - wire.ts(source) < m.SOURCE_MAX_AGE_S:
            return
        # records contains only game evidence independently accepted during
        # this worker's published read-back. No joining from names or prices.
        for row in doc["rows"]:
            rid = row["row_id"]
            if rid not in records or "forecast" not in row:
                continue
            try:
                o = row["offer"]
                if o["platform"] != wire.UD or not nhl_reverified._price(o):
                    continue
                eid, pid = (row["identity"][k] for k in _IDS)
                stop = min(records[rid][2], wire.ts(o["start"]),
                           wire.ts(row["join"]["forecast_confirmed_at"]) + m.FORECAST_MAX_AGE_S)
                if tick < stop <= tick + nhl_refresh.LIFE:
                    rows[rid] = [_commit(o, eid, pid), wire.ts(o["observed_at"]), stop, eid, pid, None]
            except _BAD:
                continue
        if (self.approved and self.checked == at and wire.ts(source) >= wire.ts(self.source)
                and not doc["counts"].get("research_unavailable") and not doc["counts"].get("history_read_errors")):
            self._remove_conflicts(links)
            for rid, data in self.approved.items():
                raw, seen, stop, eid, pid, current = data
                if rid in rows or stop <= tick:
                    continue
                rows[rid] = data
        if rows and len(rows) <= m.MAX_ROWS:
            raw = m._canon([_generation(directory), at, source, rows]).encode()
            if len(raw)+32 <= LIMIT:
                _publish(directory / NAME, raw)


def attach(directory, result, base, now, used):
    """Join only after prices and histories are complete. Never change the raw offer."""
    try:
        at = base["built_at"]
        checked, source, records = _read(directory, at)
        if not records or checked != at or result.get("analysis_at") != at or source != base["source"]["last_success"]:
            return
        feed = result["feeds"][wire.UD]
        if feed["state"] != "ok":
            return
        packets = {}
        for row in result["rows"]:
            rid = row["row_id"]
            if rid not in records or len(packets) >= SLOTS:
                continue
            try:
                _, first, stop, eid, pid, approved = records[rid]
                if approved is None or any(k in row for k in ("forecast", "join", "identity", "link", "source_lock",
                                                            "inferred_roster", "price_ladder_only")):
                    continue
                offer, quote = row["offer"], row["quote"]
                if (quote.get("missing_reason") != "refresh_pending" or quote.get("fresh") is not True
                        or quote["observed_at"] != offer["observed_at"] or offer["observed_at"] != feed["at"]
                        or approved != _commit(offer, eid, pid) or rid != wire.rid(offer)
                        or not first < wire.ts(feed["at"]) <= wire.ts(quote["evaluated_at"]) <= now.timestamp()
                        or not now.timestamp() < wire.ts(quote["expires_at"]) <= stop <= wire.ts(at)+nhl_refresh.LIFE
                        or (wire.ts(quote["expires_at"]) == stop and stop != wire.ts(offer["start"]))):
                    continue
                stamp = wire.digest(["nhl-reprice-1", rid, offer, at, stop, eid, pid])
                packets[rid] = [stamp, at, stop, eid, pid]
            except _BAD:
                continue
        if (packets and (m._size(result) if used is None else used)
                + m._size(packets) + 128 <= m.MAX_BYTES):
            result[FIELD] = packets
    except _BAD:
        pass
