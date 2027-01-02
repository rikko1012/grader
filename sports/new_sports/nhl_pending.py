"""Research only for hockey quotes repriced or past the forecast clock.

Never load a box. Observe only the current worker's already-read player rows.
"""
from collections import defaultdict
import hashlib
import json
import os
import re
import sqlite3
import time
from time import perf_counter

from . import identity, member, research

_FIELDS = ("event_id", "player_id", "source", "team_id", "opponent_id", "source_start", "role")
_POSITION = {"D": "D", "LW": "L", "RW": "R", "C": "C"}
PP_SWITCH = "SPORTS_NHL_PP_STANDARD_HISTORY_0101"
_PP_ROLES = {"F": ("C", "L", "R"), "D": ("D",), "LW": ("L",), "RW": ("R",), "C": ("C",)}
_PP_LABELS = {"points": "Points", "goals": "Goals", "assists": "Assists",
              "blocked_shots": "Blocked Shots", "shots_on_goal": "Shots On Goal"}
_UD_FORWARD_LABELS = {"goals": "Anytime Goalscorer", "points": "Points", "assists": "Assists",
                      "shots_on_goal": "Shots on Goal", "blocked_shots": "Blocked Shots"}
_ERRORS = (TypeError, KeyError, ValueError, IndexError, AttributeError, OverflowError)
_SLOTS = 64
_PP_SLOTS = 16         # of those 64: many stale PrizePicks quotes at once may not push Underdog's out


def _same_forward_goals(offer, old, role):
    """One unchanged forward, two book prices. Never infer a missing role.

    UD's shadow offer omits its role. Both original parser revisions must
    bind the exact same book role and fixture, with only prices changed.
    observe() separately requires both official proofs to agree on role.
    """
    broad = os.getenv("SPORTS_NHL_PENDING_CARRY_0101", "1").strip().lower() not in ("0", "false", "off", "no")
    if broad:
        market_ok = (offer["stat"] in _UD_FORWARD_LABELS
                     and offer.get("label") == _UD_FORWARD_LABELS[offer["stat"]])
    else:
        market_ok = (offer["stat"] == "goals" and offer.get("label") == "Anytime Goalscorer"
                     and old["line"] == .5 and offer["line"] == .5)
    if (not market_ok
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
        self._peer_seals = {}
        self._peer_counts = None
        self.n = 0
        self.remaining = .08
        # Never put later rows in wait. Membership in wait can schedule a read.
        # Keep only validated bindings, never a page, forecast or old price.
        self.observed_enabled = True
        self.pp_enabled = False
        self._pp_pids, self._pp_n = set(), 0
        self._later = defaultdict(list)
        self._later_n = self._checked = self._seen = self._primary = 0
        self._later_left = .018  # part of, not in addition to, the existing 80 ms
        self.reverified = {}
        self._stale = {}
        self._stale_carry = defaultdict(list)
        self._timed_out = defaultdict(list)
        self._pages = {}
        self._stale_cost = self._stale_checks = 0

    @property
    def has_stale(self):
        return bool(self._stale)

    def stage_stale(self, rid, offer, receipt):
        """A separate comparison, never a pending row or a reason to load a page."""
        if self._stale_checks >= _SLOTS or self._stale_cost >= self.remaining:
            return
        self._stale_checks += 1
        start = perf_counter()
        try:
            from . import nhl_reverified
            prior = nhl_reverified.binding(rid, offer, receipt, self.now)
            if prior:
                self._stale.setdefault(receipt["player_id"], []).append((rid, offer, prior))
                if len(prior) >= len(_FIELDS):
                    self._stale_carry[receipt["player_id"]].append((rid, offer, prior[:len(_FIELDS)]))
        except _ERRORS:
            pass
        finally:
            # Keep the ordinary repricing turns first, including later siblings.
            self._stale_cost += perf_counter() - start

    def finish_stale(self, deadline):
        """Only spare time after the primary reader's normal work. Release all page references."""
        work, pages = self._stale, self._pages
        self._stale, self._pages = {}, {}
        start = perf_counter()
        try:
            spare = self.remaining - self._stale_cost
            if spare <= 0 or not pages:
                return
            from . import nhl_reverified
            memo = {}
            for pid, (rows, events, players, at, until) in pages.items():
                stop = min(deadline, until)
                for rid, offer, prior in work[pid]:
                    if perf_counter() - start >= spare or time.monotonic() >= stop:
                        return
                    try:
                        packet = nhl_reverified.issue(offer, prior, rows, events, players, at, memo)
                    except _ERRORS:
                        continue
                    if perf_counter() - start >= spare or time.monotonic() >= stop:
                        return
                    if packet is not None:
                        self.reverified[rid] = packet
        finally:
            self.remaining = max(0., self.remaining - self._stale_cost - (perf_counter() - start))
            self._stale_cost = 0

    def stage_pp(self, rid, offer, receipt, *, stale=False):
        """G3 (SPORTS_NHL_PP_STANDARD_HISTORY_0101): stage a withheld PrizePicks
        standard full-game skater quote for a fresh independent official roster
        and exact fixture check using already-read games in this same build."""
        if not self.pp_enabled or not receipt:
            return
        if self.n < _SLOTS and self._pp_n < _PP_SLOTS:
            self._stage_pp(rid, offer, receipt, stale)

    def _stage_pp(self, rid, offer, receipt, stale):
        try:
            from offer_contracts import nhl_period
            old, proof = receipt["shadow"]["offer"], receipt["identity"]
            if (offer["sport"] != "nhl" or offer["platform"] != "prizepicks"
                    or offer["scope"] != "full_game" or offer["variant"] != "standard"
                    or offer["stat"] not in _PP_LABELS or offer.get("label") != _PP_LABELS[offer["stat"]]
                    or offer.get("role") not in _PP_ROLES or offer.get("pair")
                    or not nhl_period.PROVIDER.fullmatch(str(offer.get("event_id") or ""))
                    or not nhl_period.PROVIDER.fullmatch(str(offer.get("player_id") or ""))
                    or not nhl_period.NUMBER.fullmatch(str(offer.get("offer_id") or ""))
                    or rid != member.row_id("nhl", "prizepicks", offer["offer_id"])
                    or not member._offer_ok("nhl", "prizepicks", offer, self.now, {})
                    or not member._num(offer["line"]) or not old.get("revision")
                    or any(old.get(k) != offer.get(k) for k in ("sport", "platform", "offer_id", "player_id", "event_id",
                                                                "player", "team", "opponent", "start", "stat", "scope",
                                                                "variant", "role"))
                    or receipt.get("status") != "ok" or receipt["quote"].get("fresh") is not True
                    or not identity.instant(receipt["forecast_at"]) <= identity.instant(receipt["captured_at"])
                       < identity.instant(offer["observed_at"]) <= self.now
                    or proof["source"] != "nhl"
                    or proof["role"] not in _PP_ROLES[offer["role"]]
                    or proof["team_id"] == proof["opponent_id"]
                    or (proof.get("proof") or {}).get("roster_basis")
                    or (proof.get("proof") or {}).get("delayed_slot")
                    or identity.instant(proof["source_start"]) != identity.instant(offer["start"])):
                return
            if stale:
                if (old["revision"] != offer["revision"] or old["line"] != offer["line"]
                        or old["sides"] != offer["sides"]
                        or (self.now - identity.instant(receipt["forecast_at"])).total_seconds() <= member.FORECAST_MAX_AGE_S
                        or member.join_problem(offer, receipt, self.now)):
                    return
            else:
                if old["revision"] == offer["revision"] or member.join_problem(old, receipt, self.now):
                    return
            # Receipt vetoes skater/event drift only; never carry forecast, tally, odds, stake or clock.
            binding = rid, offer, tuple(proof[k] for k in _FIELDS)
            self.wait[proof["player_id"]].append(binding)
            self.n += 1
            self._pp_n += 1
            self._pp_pids.add(proof["player_id"])
        except _ERRORS:
            pass

    def stage(self, rid, offer, receipt):
        if self.n < _SLOTS:
            self._stage(rid, offer, receipt, False)
            return
        # A busy slate can have more repricings than the first 64 by start
        # time. At most 128 more checks. Leave time to use a page if one arrives.
        if not self.observed_enabled or self._checked >= 128 or self._later_left <= .008:
            return
        start = perf_counter()
        self._checked += 1
        self._stage(rid, offer, receipt, True)
        elapsed = perf_counter() - start
        self.remaining -= elapsed
        self._later_left -= elapsed

    def _stage(self, rid, offer, receipt, later):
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
            binding = rid, offer, tuple(proof[k] for k in _FIELDS)
            repricing = getattr(self.game_proofs, "repricing", None)
            if repricing is not None:
                repricing.request(rid, offer, old, binding[2])
            if later:
                self._later[proof["player_id"]].append(binding)
                self._later_n += 1
            else:
                self.wait[proof["player_id"]].append(binding)
                self.n += 1
        except _ERRORS:
            pass

    def observe(self, pid, rows, events, players, at, memo, deadline, *, primary=True):
        work = self.wait.pop(pid, ())
        later = self._later.pop(pid, ())
        if not rows or self.remaining <= 0:
            if self.remaining <= 0:
                if work:
                    self._timed_out[pid].extend(work)
                if later:
                    self._timed_out[pid].extend(later)
            return
        if work:
            self._read(work, pid, rows, events, players, at, memo, deadline, False)
        if later and len(self.done) < _SLOTS and self._later_left > 0 and self.remaining > 0:
            self._seen += len(later)
            self._read(later, pid, rows, events, players, at, memo, deadline, True)
        elif later:
            self._timed_out[pid].extend(later)
        if (primary and pid in self._stale and at == member._iso(self.now)
                and isinstance(rows, (list, tuple)) and len(rows) <= 40 and time.monotonic() < deadline):
            self._pages[pid] = (rows, events, players, at, deadline)

    def _read(self, work, pid, rows, events, players, at, memo, deadline, later):
        start = time.monotonic()
        stop = min(start + self.remaining, deadline)
        # The caller's deadline stays on its own monotonic clock. Use the
        # high-resolution interval clock for the much shorter optional work.
        if later:
            began = perf_counter()
            cutoff = began + min(self._later_left, self.remaining)
        for idx, (rid, offer, prior) in enumerate(work):
            if time.monotonic() >= stop or (later and (len(self.done) >= _SLOTS or perf_counter() >= cutoff)):
                self._timed_out[pid].extend(work[idx:])
                break
            try:
                proof = identity.resolve(offer, events, players, now=at, memo=memo)
                if (not proof["resolved"] or tuple(proof[k] for k in _FIELDS) != prior
                        or any(not re.fullmatch(r"nhl:nhl:[1-9][0-9]*", proof[k]) for k in ("player_id", "event_id"))
                        or any(not 0 <= (self.now - identity.instant(proof["proof"][k])).total_seconds()
                               < member.SOURCE_MAX_AGE_S - member.SNAPSHOT_MAX_AGE_S
                               for k in ("player_observed_at", "event_observed_at"))):
                    continue
                is_pp = offer["platform"] == "prizepicks"
                if is_pp:
                    from . import nhl_position
                    facts = proof.get("proof") or {}
                    if (facts.get("roster_basis") or facts.get("delayed_slot")
                            or facts.get("provider_event_id") != offer["event_id"]
                            or facts.get("provider_player_id") != offer["player_id"]
                            or proof["role"] not in _PP_ROLES[offer["role"]]
                            or not nhl_position.unique_roster(offer, proof, players, events)):
                        continue
                # Only the corrected games cross this wire. Keep the shared 80 ms for remaining skaters.
                card = research.card(rows, "nhl", pid, offer["stat"], offer["line"], before=at, known_by=at,
                                     context_filter={"completed": True, "role": "skater"}, game_limit=20, games_only=True)
                games = [[g["event_id"], g["start"], g["opponent"], g["value"]] for g in card["games"]]
                if (not games or any(r.get("source") != "nhl" or r.get("player_id") != pid for r in rows)
                        or any(not re.fullmatch(r"nhl:nhl:[1-9][0-9]*", key) or key == proof["event_id"]
                               or not member._num(v) or v < 0 or int(v) != v for key, _, _, v in games)):
                    continue
                pending = member._bare_row("nhl", rid, offer, self.now, pending=True)
                if is_pp:
                    pending["link"] = {"event_id": proof["event_id"], "player_id": pid}
                pending["research_log"] = {"player_id": pid, "event_id": proof["event_id"], "stat": offer["stat"],
                                           "scope": offer["scope"], "games": games, "history_at": at}
                if later and (time.monotonic() >= stop or perf_counter() >= cutoff):
                    break
                if self.game_proofs is not None:
                    self.game_proofs.observe(pending, proof, at)
                if later:
                    self.done.append(pending)
                else:
                    # Primary work always owns the first slots and the first
                    # bytes on the wire, even if its page arrives last.
                    self.done.insert(self._primary, pending)
                    self._primary += 1
                    del self.done[_SLOTS:]
            except _ERRORS:
                continue
        elapsed = perf_counter() - began if later else time.monotonic() - start
        self.remaining -= elapsed
        if later:
            self._later_left -= elapsed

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
                self.observe(pid, rows, events, players, at, memo, until, primary=False)
        if metrics is not None:
            metrics["nhl_pending_staged"] = self.n
            if self.wait:
                metrics["nhl_pending_box_unseen"] = sum(map(len, self.wait.values()))
            if len(self.done) > before:
                metrics["nhl_pending_warm"] = len(self.done) - before

    def peer_turn(self, siblings, positions):
        if self.wait or self._later or self.remaining <= 0:
            return False
        if not siblings:
            return not self.position_links and not positions
        return (not siblings.wanted and not siblings.anchor_due and not siblings.separate
                and len(siblings.ready) == len(siblings.attempted) == len(positions))

    def forward_peer(self, rows, row, proof, events, players, at, end):
        """UD sometimes posts only 1P. Save a bounded identity receipt, never another game log."""
        from offer_contracts import nhl_peer
        if self.remaining <= 0 or self.position_links is None or len(self.peers) >= nhl_peer.room():
            return
        from .nhl_position import _revision, unique_roster
        start = time.monotonic()
        deadline = min(end, start + self.remaining)
        if start >= deadline:
            return
        try:
            if self._peer_counts is None:
                # One complete snapshot per build. A failed or interrupted scan
                # leaves an empty map, never a partial claim of uniqueness.
                self._peer_counts = {}
                counts = defaultdict(int)
                for source in rows:
                    other = source["offer"]
                    if other["platform"] == "underdog":
                        counts[other["event_id"], other["player_id"]] += 1
                if time.monotonic() >= deadline:
                    return
                self._peer_counts = counts
            o = row["offer"]
            if self._peer_counts.pop((o["event_id"], o["player_id"]), None) != 1 or not _revision(o):
                return
            if not unique_roster(o, proof, players, events):
                return
            packet = nhl_peer.packet(row, proof, at)
            if packet and time.monotonic() < deadline:
                self.peers.append((row, packet))
                self._peer_seals[id(row)] = packet[0]
        except _ERRORS:
            pass
        finally:
            self.remaining -= time.monotonic() - start

    def publish(self, doc, max_rows, max_bytes, *, priced_size=None):
        if not self.position_forms and not self.peers and (not self.done or len(doc["rows"]) >= max_rows):
            return
        # Size rows individually. Do not make another board-sized string and
        # UTF-8 copy merely to add optional history on an already full slate.
        # Match the wire's compact ASCII byte count. Sorting keys cannot
        # affect that count. Reuse one encoder within this 150 ms pass.
        encode = json.JSONEncoder(separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode
        free = max_bytes - 512
        stop = time.monotonic() + .15
        measured = priced_size(doc) if priced_size is not None else None
        if measured is not None:
            # Preserve the exact conservative boundary of the fallback.
            # It charges two extra bytes per key, but omits the outer brace
            # and one byte for the rows list (two when that list is empty).
            free -= measured + 2 * len(doc) - (2 if doc["rows"] else 3)
        else:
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
            if row["row_id"] in seen or (row["offer"]["platform"], row["offer"]["event_id"]) in locked:
                continue
            size = len(encode(row)) + 1
            if size <= free:
                free -= size
                kept.append(row)
                seen.add(row["row_id"])
        if kept:
            doc["rows"].extend(kept)
            counts = doc["counts"]
            # Write optional diagnostics only after the one-shot price size
            # receipt is consumed and the rows fit inside the safety margin.
            if self._checked:
                extra = {r["row_id"] for r in self.done[self._primary:]}
                counts.update(nhl_pending_later_checked=self._checked,
                              nhl_pending_later_bound=self._later_n,
                              nhl_pending_later_seen=self._seen,
                              nhl_pending_later_logs=sum(r["row_id"] in extra for r in kept))
            counts["rows"] = len(doc["rows"])
            counts["nhl_pending_logs"] = len(kept)
            for key in ("research_logs", "awaiting_analysis"):
                counts[key] = counts.get(key, 0) + len(kept)
            for platform in ("underdog", "prizepicks"):
                n_plat = sum(1 for r in kept if r["offer"]["platform"] == platform)
                if n_plat:
                    key = f"prices_{platform}_expected"
                    counts[key] = counts.get(key, 0) + n_plat
        # References come last. A price or a pending log always wins a tight byte budget.
        import os
        from offer_contracts import nhl_position
        packets, split_packets = [], []
        for row, data in self.position_forms:
            target = split_packets if data[1][0] == nhl_position.SPLIT else packets
            target.append(("nhl_position_form", row, data))
        prev_prio = os.getenv("SPORTS_NHL_PREV_PRIORITY_0101", "1").strip().lower() not in ("0", "false", "off", "no")
        if prev_prio:
            packets.extend(split_packets)
        if (doc.get("research_prices") or {}).get("prizepicks"):
            packets.extend(("nhl_peer", row, data) for row, data in self.peers)
        if not prev_prio:
            packets.extend(split_packets)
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
