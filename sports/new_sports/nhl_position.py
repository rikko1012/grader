"""Display-only Underdog first-period NHL shots on the exact linked skater.

A forward can be listed at centre on one roster and wing on another. Never
resolve a name by position. Require the original full-game identity proof
and the independent current roster check. Never reuse the full-game values.
"""
import hashlib
import json
import re
import sqlite3
import time

from . import identity, splits

BOOK = {"LW": "L", "RW": "R", "C": "C"}
FIELDS = ("sport", "platform", "player_id", "event_id", "player", "role", "stat", "team", "team_name",
          "opponent", "opponent_name", "teams", "match", "start", "observed_at", "variant")
SOURCE = ("sport", "source", "player_id", "event_id", "role", "team_id", "opponent_id", "source_start")
FAIL = (KeyError, TypeError, ValueError, IndexError, AttributeError, OSError, sqlite3.Error, OverflowError)


def _revision(o):
    # Both independent UD parser receipts must include the same book role.
    payload = {k: v for k, v in o.items() if k not in ("observed_at", "opponent_name", "source_updated_at", "revision")}
    payload["identity_status"] = "provider_only"
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest() == o["revision"]


def unique_roster(o, proof, players, events):
    """A duplicate ID or namesake remains ambiguous even if one source row is stale."""
    name = identity.key(o["player"])
    player, = [p for p in players if p["id"] == proof["player_id"] or
               (p["team_id"] == proof["team_id"] and identity.key(p["name"]) == name)]
    event, = [e for e in events if e["id"] == proof["event_id"]]
    return (player["id"] == proof["player_id"] and player["role"] == proof["role"] and not player.get("roster_basis")
            and player["team_id"] == proof["team_id"] and name and identity.key(player["name"]) == name
            and event["status"] == "scheduled" and event["source"] == "nhl" and event["start"] == o["start"])


def _candidate(row, role, at):
    o = row["offer"]
    return (role in BOOK.values() and o["role"] in BOOK and BOOK[o["role"]] != role
            and o["platform"] == "underdog" and o["stat"] == "shots_on_goal" and o["scope"] == "first_period"
            and o["label"] == "1st Period Shots on Goal" and o["variant"] == "standard"
            and o["line"] == .5 and set(o["sides"]) == {"over"} and "forecast" not in row and not row.get("source_lock")
            and row["quote"]["fresh"] and not row["quote"].get("missing_reason") and row["quote"]["evaluated_at"] == at)


def _target(row, proof, anchor, players, events, at):
    o = row["offer"]
    main, prior = anchor
    other = main["offer"]
    pid, eid = proof["player_id"], proof["event_id"]
    stamp = identity.instant(at)
    if (not prior["resolved"] or not proof["resolved"] or proof["source"] != "nhl"
            or proof["checked_at"] != at or proof["sport"] != "nhl" or o["sport"] != "nhl"
            or not _candidate(row, proof["role"], at)
            or any(proof[k] != prior[k] for k in SOURCE)
            or not proof["team_id"] or not proof["opponent_id"] or proof["team_id"] == proof["opponent_id"]
            or not all(re.fullmatch("nhl:nhl:[1-9][0-9]{0,19}", v) for v in (pid, eid))
            or row.get("link") != {"event_id": eid, "player_id": pid}
            or other["scope"] != "full_game" or other["label"] != "Shots on Goal"
            or o["offer_id"] == other["offer_id"] or not _revision(o) or not _revision(other)
            or any(o[k] != other[k] for k in FIELDS)
            or main.get("inferred_roster") or main.get("source_lock") or not main["join"]["quote_fresh"]
            or main["join"]["offer_revision"] != other["revision"] or main["join"]["evaluated_at"] != at
            or main["join"]["forecast_receipt_id"] != main["forecast"]["id"]
            or not identity.instant(prior["checked_at"]) <= stamp
            or main["identity"]["checked_at"] != prior["checked_at"]
            or main["identity"]["proof_sha256"] != hashlib.sha256(json.dumps(
                prior, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
            or not identity.instant(o["observed_at"]) <= stamp < identity.instant(o["start"])
            or identity.instant(proof["source_start"]) != identity.instant(o["start"])):
        return False
    for evidence in (prior["proof"], proof["proof"]):
        if (evidence.get("roster_basis") or evidence["provider_player_id"] != o["player_id"]
                or evidence["provider_event_id"] != o["event_id"] or
                any(not 0 <= (stamp - identity.instant(evidence[k])).total_seconds() < 21600 - 180
                    for k in ("event_observed_at", "player_observed_at"))):
            return False
    # Ambiguity and stale duplicate rows are vetoes even for a matching ID.
    found_players = [p for p in players if p["id"] == pid]
    found_events = [e for e in events if e["id"] == eid]
    if len(found_players) != 1 or len(found_events) != 1:
        return False
    player, event = found_players[0], found_events[0]
    return (identity.key(player["name"]) == identity.key(o["player"]) != "" and player["role"] == proof["role"]
            and player["team_id"] == proof["team_id"] and event["status"] == "scheduled"
            and not player.get("roster_basis") and event["source"] == "nhl")


def _period(offer, proof, boxes, detail, at, pairs=None):
    games = splits.games("nhl", offer, proof, boxes, detail, at, _pairs=pairs)
    if games and all(g["context"].get("position") in BOOK.values() for g in games):
        return [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in games[:20]]


class Siblings:
    """One build. Keep only period counts, never raw pages or another market's values."""

    def __init__(self, rows, pending, history, path, split_path, at, end):
        self.wanted, self.ready = {}, {}
        self.anchor_due = False
        self.attempted = set()
        self.first, self.separate = {}, {}
        self.views = getattr(history, "nhl_fact_source", None)
        self.paths, self.at, self.pending = (path, split_path), at, pending
        start = time.monotonic()
        stop = min(end - .1, start + pending.remaining)
        if not self.views or start >= stop:
            return
        try:
            # Scheduling hints only. A normal exact-position player must not
            # consume a slot. stage() still checks both complete identities.
            roles = {(p["event_id"], p["player_id"]): p["role"] for p in pending.position_links.values()}
            for i, row in enumerate(rows):
                if i % 32 == 0 and time.monotonic() >= stop:
                    break
                o = row["offer"]
                if o.get("scope") != "first_period":
                    continue
                link = row.get("link") or {}
                role = roles.get((link.get("event_id"), link.get("player_id")))
                if _candidate(row, role, at):
                    self.wanted.setdefault((o["event_id"], o["player_id"]), row)
                    if len(self.wanted) >= 16:
                        break
                elif (not role and o.get("platform") == "underdog" and o.get("stat") == "shots_on_goal"
                      and o.get("role") in BOOK and len(self.first) < 64):
                    # A hint only. The exact current official role comes from BOTH independent resolutions below.
                    self.first.setdefault((o["event_id"], o["player_id"]), row)
        except FAIL:
            self.wanted.clear()
            self.first.clear()
        finally:
            pending.remaining -= time.monotonic() - start

    def observe(self, sibling, proof, pairs, deadline):
        """Re-evaluate shots while the ordinary split reader still has this skater."""
        start = time.monotonic()
        stop = min(deadline - .1, start + self.pending.remaining)
        if start >= stop:
            return
        try:
            other = sibling["offer"]
            key = other["event_id"], other["player_id"]
            row = self.wanted.get(key)
            separate = row is None
            if separate:
                row = self.first.get(key)
                if (not row or other["stat"] != "first_goal_scorer"
                        or len(self.separate) + len(self.pending.position_forms) >= 16
                        or not _candidate(row, proof["role"], self.at)):
                    return
            if not row or other["scope"] != "full_game" or sibling.get("source_lock"):
                return
            o = row["offer"]
            if (any(o[k] != other[k] for k in FIELDS if k != "stat")
                    or sibling.get("link") != row.get("link") or proof["role"] not in BOOK.values()
                    or proof["checked_at"] != self.at or proof["source"] != "nhl"
                    or pairs[0] != ("nhl", proof["player_id"], proof["event_id"], self.at,
                                     o["start"], proof["source_start"])):
                return
            # No pin=True, no new query. Both windows must still be the
            # same live transactions when stage() consumes these counts.
            sources = [self.views(path, self.at) for path in self.paths]
            if not all(sources):
                return
            live = tuple(source[2] for source in sources)
            if not all(check() for check in live):
                return
            (self.first if separate else self.wanted).pop(key)
            data = _period(o, proof, pairs[1], pairs[2], self.at, pairs)
            if data and len(json.dumps(data)) <= 4096 and time.monotonic() < stop:
                saved = self.separate if separate else self.ready
                saved[key] = row, proof, live, data
                if not separate:
                    self.anchor_due = True
        except FAIL:
            pass
        finally:
            self.pending.remaining -= time.monotonic() - start

    def finish(self, rows, candidates, players, events, end):
        """Use the same 80 ms total allowance. Only one attempt per completed skater."""
        from offer_contracts import nhl_position
        start = time.monotonic()
        stop = min(end, start + self.pending.remaining)
        if start >= stop:
            return
        try:
            groups = nhl_position.split_groups(((r, None) for r in rows), self.separate)
            for row, proof in candidates:
                if time.monotonic() >= stop:
                    break
                try:
                    o = row["offer"]
                    key = o["event_id"], o["player_id"]
                    if key not in groups:
                        continue
                    target, original, live, data = self.separate[key]
                    if (target is not row or proof != original or not _candidate(row, proof["role"], self.at)
                            or not unique_roster(o, proof, players, events)
                            or not all(_revision(r["offer"]) for r in groups[key])):
                        continue
                    packet = nhl_position.split_packet(row, groups[key], data, proof, self.at)
                    if packet and all(check() for check in live) and time.monotonic() < stop:
                        self.pending.position_forms.append((row, packet))
                except FAIL:
                    continue
        except FAIL:
            pass
        finally:
            self.separate.clear()
            self.pending.remaining -= time.monotonic() - start

    def finish_anchors(self, rows, candidates, players, events, history, end):
        """Use the original forecast check as soon as a skater's verified period is complete."""
        self.anchor_due = False
        ready = {id(saved[0]) for saved in self.ready.values()}
        completed = [item for item in candidates if id(item[0]) in ready and id(item[0]) not in self.attempted]
        if completed:
            # A closed source or failed check must never be retried against a later window.
            self.attempted.update(id(item[0]) for item in completed)
            stage(rows, completed, self.pending, players, events, history, *self.paths, self.at, end, self)


def stage(rows, candidates, pending, players, events, history, path, split_path, at, end, siblings=None):
    peek = getattr(history, "warm_nhl", None)
    if not peek or not candidates or time.monotonic() >= end:
        return
    from offer_contracts import nhl_position
    start = time.monotonic()
    stop = min(end, start + min(.08, pending.remaining))
    if start >= stop:
        return
    identities = pending.position_links
    anchors = {}
    for row in rows:
        if row.get("row_id") in identities:
            other = row["offer"]
            key = (other["event_id"], other["player_id"])
            anchors[key] = None if key in anchors else (row, identities[row["row_id"]])
    for row, proof in candidates:
        if time.monotonic() >= stop:
            break
        try:
            o = row["offer"]
            anchor = anchors.get((o["event_id"], o["player_id"]))
            if not anchor or not _target(row, proof, anchor, players, events, at):
                continue
            saved = siblings.ready.get((o["event_id"], o["player_id"])) if siblings else None
            if saved:
                target, resolved, live, data = saved
                if target is not row or resolved != proof or not all(check() for check in live):
                    continue
            else:
                pid = proof["player_id"]
                boxes = peek(path, pid, as_of=at)
                detail = peek(split_path, pid, as_of=at, period=True) if boxes else None
                data = _period(o, proof, boxes, detail, at) if detail else None
            if not data:
                continue
            packet = nhl_position.packet(row, anchor[0], data, proof["role"], at)
            if packet and time.monotonic() < stop:
                pending.position_forms.append((row, packet))
        except FAIL:
            continue
    pending.remaining -= time.monotonic() - start
