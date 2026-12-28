"""Research only for hockey quotes repriced since the last model receipt.

Never load a box. Observe only the current worker's already-read player rows.
"""
from collections import defaultdict
import hashlib
import json
import re
import sqlite3
import time

from . import identity, member, research

_FIELDS = ("event_id", "player_id", "source", "team_id", "opponent_id", "source_start", "role")
_POSITION = {"D": "D", "LW": "L", "RW": "R", "C": "C"}
_ERRORS = (TypeError, KeyError, ValueError, IndexError, AttributeError, OverflowError)


def _same_forward_goals(offer, old, role):
    """One unchanged forward, two book prices. Never infer a missing role.

    UD's shadow offer omits its role. Both original parser revisions must
    bind the exact same book role and fixture, with only prices changed.
    observe() separately requires both official proofs to agree on role.
    """
    if (offer["stat"] != "goals" or offer.get("label") != "Anytime Goalscorer"
            or old["line"] != .5 or offer["line"] != .5
            or role not in ("L", "C", "R") or offer["role"] not in ("LW", "C", "RW")
            or old.get("role", offer["role"]) != offer["role"]
            or offer.get("identity_status") != "provider_only"):
        return False
    # Mirror underdog.parse. A schema change must fail closed.
    payload = {k: v for k, v in offer.items()
               if k not in ("observed_at", "source_updated_at", "opponent_name", "revision")}
    for q in (offer, old):
        payload["line"], payload["sides"] = q["line"], q["sides"]
        if hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest() != q["revision"]:
            return False
    return True


class Pending:
    def __init__(self, now):
        self.now = now
        self.wait = defaultdict(list)
        self.done = []
        self.position_links = None
        self.game_proofs = None
        self.position_forms = []
        self.peers = []
        self.n = 0
        self.remaining = .08

    def stage(self, rid, offer, receipt):
        if self.n >= 64:
            return
        try:
            old, proof = receipt["shadow"]["offer"], receipt["identity"]
            if (offer["sport"] != "nhl" or offer["platform"] != "underdog"
                    or offer["scope"] != "full_game" or offer["variant"] != "standard"
                    or offer["stat"] not in ("points", "goals", "assists", "blocked_shots", "shots_on_goal")
                    or offer["role"] not in _POSITION or offer.get("pair")
                    or not re.fullmatch(r"nhl:underdog:[1-9][0-9]*", offer["event_id"])
                    or not re.fullmatch(r"nhl:underdog:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", offer["player_id"])
                    or rid != member.row_id("nhl", "underdog", offer["offer_id"])
                    or not member._offer_ok("nhl", "underdog", offer, self.now, {})
                    or not member._num(offer["line"]) or not old["revision"] or old["revision"] == offer["revision"]
                    or (old["line"] == offer["line"] and old["sides"] == offer["sides"])
                    or any(old[k] != offer[k] for k in ("sport", "platform", "offer_id", "player_id", "event_id",
                                                        "player", "team", "opponent", "start", "stat", "scope", "variant"))
                    or receipt["quote"].get("fresh") is not True or member.join_problem(old, receipt, self.now)
                    or not identity.instant(receipt["forecast_at"]) <= identity.instant(receipt["captured_at"])
                       < identity.instant(offer["observed_at"]) <= self.now
                    or proof["source"] != "nhl"
                    or (proof["role"] != _POSITION[offer["role"]]
                        and not _same_forward_goals(offer, old, proof["role"]))
                    or proof["team_id"] == proof["opponent_id"]
                    or identity.instant(proof["source_start"]) != identity.instant(offer["start"])):
                return
            # A receipt can veto a mismatched event or skater. Do not carry its
            # probability, games, projection, source time or validation.
            self.wait[proof["player_id"]].append((rid, offer, tuple(proof[k] for k in _FIELDS)))
            self.n += 1
        except _ERRORS:
            pass

    def observe(self, pid, rows, events, players, at, memo, deadline):
        work = self.wait.pop(pid, ())
        if not work or not rows or self.remaining <= 0:
            return
        start = time.monotonic()
        for rid, offer, prior in work:
            if time.monotonic() >= min(start + self.remaining, deadline):
                break
            try:
                proof = identity.resolve(offer, events, players, now=at, memo=memo)
                if (not proof["resolved"] or tuple(proof[k] for k in _FIELDS) != prior
                        or any(not re.fullmatch(r"nhl:nhl:[1-9][0-9]*", proof[k]) for k in ("player_id", "event_id"))
                        or any(not 0 <= (self.now - identity.instant(proof["proof"][k])).total_seconds()
                               < member.SOURCE_MAX_AGE_S - member.SNAPSHOT_MAX_AGE_S
                               for k in ("player_observed_at", "event_observed_at"))):
                    continue
                card = research.card(rows, "nhl", pid, offer["stat"], offer["line"], before=at, known_by=at,
                                     context_filter={"completed": True, "role": "skater"}, game_limit=20)
                games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in card["games"]]
                if (not games or any(r.get("source") != "nhl" or r.get("player_id") != pid for r in rows)
                        or any(not re.fullmatch(r"nhl:nhl:[1-9][0-9]*", key) or key == proof["event_id"]
                               or not member._num(v) or v < 0 or int(v) != v for key, _, _, v in games)):
                    continue
                pending = member._bare_row("nhl", rid, offer, self.now, pending=True)
                pending["research_log"] = {"player_id": pid, "event_id": proof["event_id"], "stat": offer["stat"],
                                           "scope": offer["scope"], "games": games, "history_at": at}
                if self.game_proofs is not None:
                    self.game_proofs.observe(pending, proof, at)
                self.done.append(pending)
            except _ERRORS:
                continue
        self.remaining -= time.monotonic() - start

    def finish_warm(self, history, path, events, players, at, memo, deadline, metrics):
        """A repriced skater can have no sibling asking for his box.

        Spend only the remainder of the existing 80ms on source pages
        already present. Recheck the complete event and roster proof.
        """
        peek = getattr(history, "warm_nhl", None)
        if not self.wait or not peek or self.remaining <= 0:
            return
        until = min(deadline, time.monotonic() + self.remaining)
        before = len(self.done)
        for pid in tuple(self.wait):
            start = time.monotonic()
            if start >= until or self.remaining <= 0:
                break
            try:
                rows = peek(path, pid, as_of=at)
            except _ERRORS + (sqlite3.Error, RecursionError, OSError):
                continue
            finally:
                self.remaining -= time.monotonic() - start
            if rows:
                self.observe(pid, rows, events, players, at, memo, until)
        if metrics is not None:
            metrics["nhl_pending_staged"] = self.n
            if self.wait:
                metrics["nhl_pending_box_unseen"] = sum(map(len, self.wait.values()))
            if len(self.done) > before:
                metrics["nhl_pending_warm"] = len(self.done) - before

    def forward_peers(self, rows, candidates, events, players, at, end):
        """UD sometimes posts only 1P. Save a bounded identity receipt, never another game log."""
        if self.remaining <= 0 or self.position_links is None:
            return
        from offer_contracts import nhl_peer
        from .nhl_position import _revision
        start = time.monotonic()
        deadline = min(end, start + self.remaining)
        try:
            counts = defaultdict(int)
            for source in rows:
                other = source["offer"]
                if other["platform"] == "underdog":
                    counts[other["event_id"], other["player_id"]] += 1
            for row, proof in candidates[:16]:
                if time.monotonic() >= deadline:
                    break
                try:
                    o = row["offer"]
                    if counts[o["event_id"], o["player_id"]] != 1 or not _revision(o):
                        continue
                    # A duplicate ID or namesake remains ambiguous even if one row is stale.
                    name = identity.key(o["player"])
                    player, = [p for p in players if p["id"] == proof["player_id"] or
                               (p["team_id"] == proof["team_id"] and identity.key(p["name"]) == name)]
                    event, = [e for e in events if e["id"] == proof["event_id"]]
                    if (player["id"] != proof["player_id"] or player["role"] != proof["role"] or player.get("roster_basis")
                            or player["team_id"] != proof["team_id"] or not name
                            or identity.key(player["name"]) != name
                            or event["status"] != "scheduled" or event["source"] != "nhl"
                            or event["start"] != o["start"]):
                        continue
                    packet = nhl_peer.packet(row, proof, at)
                    if packet and time.monotonic() < deadline:
                        self.peers.append((row, packet))
                except _ERRORS:
                    continue
        except _ERRORS:
            pass
        finally:
            self.remaining -= time.monotonic() - start

    def publish(self, doc, max_rows, max_bytes):
        if not self.position_forms and not self.peers and (not self.done or len(doc["rows"]) >= max_rows):
            return
        # Size rows individually. Do not make another board-sized string and
        # UTF-8 copy merely to add optional history on an already full slate.
        # Match the wire's compact ASCII byte count. Sorting keys cannot
        # affect that count. Reuse one encoder within this 150 ms pass.
        encode = json.JSONEncoder(separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode
        free = max_bytes - 512
        stop = time.monotonic() + .15
        for k, v in doc.items():
            free -= len(encode(k)) + 4
            if k == "rows":
                for i, value in enumerate(v):
                    if i % 32 == 0 and (time.monotonic() >= stop or free < 256):
                        return
                    free -= len(encode(value)) + 1
            else:
                free -= len(encode(v))
        locked = {(r["offer"]["platform"], r["offer"]["event_id"]) for r in doc["rows"] if r.get("source_lock")}
        seen = {r["row_id"] for r in doc["rows"]}
        kept = []
        for row in self.done:
            if len(doc["rows"]) + len(kept) >= max_rows or free < 256 or time.monotonic() >= stop:
                break
            if row["row_id"] in seen or ("underdog", row["offer"]["event_id"]) in locked:
                continue
            size = len(encode(row)) + 1
            if size <= free:
                free -= size
                kept.append(row)
                seen.add(row["row_id"])
        if kept:
            doc["rows"].extend(kept)
            counts = doc["counts"]
            counts["rows"] = len(doc["rows"])
            counts["nhl_pending_logs"] = len(kept)
            for key in ("research_logs", "prices_underdog_expected", "awaiting_analysis"):
                counts[key] = counts.get(key, 0) + len(kept)
        # References come last. A price or a pending log always wins a tight byte budget.
        packets = [("nhl_position_form", row, data) for row, data in self.position_forms]
        if (doc.get("research_prices") or {}).get("prizepicks"):
            packets.extend(("nhl_peer", row, data) for row, data in self.peers)
        for field, row, packet in packets:
            if time.monotonic() >= stop or free < 256:
                break
            if row["row_id"] not in seen or ("underdog", row["offer"]["event_id"]) in locked:
                continue
            size = len(member._canon({field: packet}))
            if size <= free:
                free -= size
                row[field] = packet
                counts = doc["counts"]
                counts[field + "s"] = counts.get(field + "s", 0) + 1
