"""Collector evidence for one intervening PP capture between a worker and a live quote.

The existing writer has B's bytes in hand while publishing C. Record which
full-game ladders survived B -> C unchanged. A reader must independently
match the worker's A receipt and A -> C terms. Never follow a second hop
from B, or inherit any analysis, timestamps or eligibility from a quote.
"""
import hashlib
import json
import os
import sys
from time import perf_counter, thread_time

from offer_contracts import new_sports_prices as wire, nhl_full as contract


SWITCH = "SCOUT_NHL_FULL_TWO_UPDATES_1231"
GAP_SWITCH = "SPORTS_NHL_GAP_HISTORY_0101"
FIELD = "nhl_pp_continuity_v1"  # local inventory only, outside research_prices
MARKER = json.dumps(FIELD).encode("ascii")
BEFORE = "nhl_preceding_file"
MAX_INPUT = 2 * 1024 * 1024
MAX_PACKET = 1280
MAX_CHAIN = 6
MAX_PACKET_CHAIN = 8192
PEAK_LIMIT = 110 * 1024 * 1024
# Reuse the collector's group limits. Serialized bytes, expanded prices,
# proof size and CPU are independently bounded even on a full slate.
MIN_FULL, MAX_FULL = 400, wire.MAX_GROUPS
MAX_TOTAL = MAX_FULL + wire.MAX_PERIOD_GROUPS
MAX_RUNGS = 8400  # even a sub-2 MiB file can expand into tens of thousands of small lists
# CPU belongs to this thread. A low-priority job can spend most of a
# timeslice waiting for another worker. Still bound the real wait separately.
WRITE_SECONDS = .18
WRITE_WALL_SECONDS = 3.
READ_SECONDS = .10
# This sub-step runs inside the renewal limit, including its wait time.
READ_WALL_SECONDS = .75
# One shared limit for confirming the intermediate inventory and rechecking
# both full-game sides. Keep the inner read, writer and all proof clocks separate.
RENEW_SECONDS = .40
RENEW_WALL_SECONDS = 1.50
BAD = contract.BAD + (RecursionError, RuntimeError)
OID = wire.OFFER.index("offer_id")
SCOPE = wire.OFFER.index("scope")
IDENTITY = ("event_id", "player_id", "scope", "stat")
GROUP = tuple(wire.OFFER.index(key) for key in IDENTITY)


def enabled():
    # Keep desktop importers on the existing path by default.
    default = "1" if sys.platform == "linux" else "0"
    return os.getenv(SWITCH, default) == "1" and contract.enabled()


def gap_enabled():
    """SPORTS_NHL_GAP_HISTORY_0101 (default ON): preserve cryptographic multi-hop continuity
    across 3+ collector captures inside the 300 s window when a worker publication is >3 min old."""
    return os.getenv(GAP_SWITCH, "1") == "1" and enabled()


def _peak_bytes():
    """Current resident bytes at the allocation gate (historical probe name)."""
    # The all-league parser has already released its input. VmHWM counts
    # that buffer forever; ru_maxrss may also include the scheduler parent.
    # Do not substitute either for an unavailable current reading.
    if sys.platform == "linux":
        try:
            with open("/proc/self/status", encoding="ascii", errors="replace") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        key, count, unit = line.split()
                        if key == "VmRSS:" and unit == "kB" and count.isdecimal():
                            return int(count) * 1024
                        break
        except (OSError, ValueError):
            pass
        return None
    try:
        import psutil
        return psutil.Process().memory_info().rss
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError):
        return None


class BudgetExpired(Exception):
    """A time cut is eligible for one retry. Invalid evidence is not."""


def budget(cpu, wall):
    return thread_time() + cpu, perf_counter() + wall


def renewal_limits():
    """Choose both clocks once per two-update renewal. The writer is independent."""
    if os.getenv("SPORTS_NHL_PP_COLUMN_WINDOW_0101", "1") == "1":
        return RENEW_SECONDS, RENEW_WALL_SECONDS, READ_WALL_SECONDS
    return min(RENEW_SECONDS, .18), min(RENEW_WALL_SECONDS, .50), min(READ_WALL_SECONDS, .25)


def expired(stop):
    return thread_time() >= stop[0] or perf_counter() >= stop[1]


def _check(stop):
    if expired(stop):
        raise BudgetExpired


def _fingerprint(doc, proof, stop):
    # Bind the entire inventory without another board-sized serialization.
    # archive.save uses ASCII and default separators. Each array replaces []
    # in the header. Subsequent chunks have a two-byte ", " separator.
    digest = hashlib.sha256()
    def add(value):
        _check(stop)
        data = json.dumps(value, sort_keys=True, allow_nan=False).encode("ascii")
        # The 64-row JSON boundaries are part of the stored receipt. Preserve
        # those bytes exactly. Smaller writes avoid a thread handoff for
        # every chunk while another reader waits on the hockey lock.
        view = memoryview(data)
        for offset in range(0, len(view), 2047):
            digest.update(view[offset:offset + 2047])
        return len(data)

    header = {k: v for k, v in doc.items() if k != FIELD}
    header.update(offers=[], research_prices=dict(doc["research_prices"], other=[]))
    size = add(header)
    for rows in doc["offers"], doc["research_prices"]["other"]:
        digest.update(str(len(rows)).encode("ascii"))
        for start in range(0, len(rows), 64):
            size += add(rows[start:start+64]) - (2 if start == 0 else 0)
            if size > MAX_INPUT:
                raise ValueError("capture size")
    return wire.digest([FIELD, digest.hexdigest(), proof]), size


class Duplicate(ValueError):
    """A duplicate field, offer or market invalidates the whole inventory."""


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise Duplicate("duplicate capture field")
    return obj


def decode_current(raw):
    """Keep ordinary price parsing, but require unambiguous evidence for a second hop."""
    if len(raw) > MAX_INPUT or MARKER not in raw:
        return json.loads(raw), False
    unique = True

    def checked(items):
        nonlocal unique
        obj = dict(items)
        if len(obj) != len(items):
            unique = False
        return obj

    doc = json.loads(raw, object_pairs_hook=checked)
    return doc, unique and isinstance(doc, dict) and FIELD in doc


def _catalog(doc, stop):
    """Require a complete raw inventory. Never silently trim a duplicate or a tail."""
    block, primary = doc["research_prices"], doc["offers"]
    seen, rows = block["seen"], block["other"]
    if (type(doc["inventory_v"]) is not int or doc["inventory_v"] != 1
            or (doc["sport"], doc["platform"], doc["built_at"]) != ("nhl", wire.PP, seen)
            or (block["sport"], block["platform"]) != ("nhl", wire.PP)
            or not isinstance(primary, list) or len(primary) > 512
            or type(doc["inventory_rows"]) is not int or doc["inventory_rows"] != len(primary)
            or type(doc["received"]) is not int or doc["received"] < len(primary)
            or not isinstance(block["main"], dict) or not isinstance(rows, list)
            or not MIN_FULL <= len(rows) <= MAX_TOTAL
            or len(block[BEFORE]) != 64 or bytes.fromhex(block[BEFORE]).hex() != block[BEFORE]):
        raise ValueError("incomplete inventory")
    ids, groups, full = set(), set(), {}
    def remember(oid, group):
        # member.row_id stringifies IDs. Reject mixed-type aliases before
        # testing one-to-one ownership of either the ID or the market.
        if not all(isinstance(k, str) and k and k == k.strip() for k in (oid, *group)):
            raise ValueError("invalid identity")
        if oid in ids or group in groups:
            raise Duplicate("ambiguous inventory")
        ids.add(oid)
        groups.add(group)

    for o in primary:
        if (o["sport"], o["platform"], o["observed_at"]) != ("nhl", wire.PP, seen):
            raise ValueError("different capture")
        remember(o["offer_id"], tuple(o[k] for k in IDENTITY))
    periods = rungs = 0
    for i, (terms, prices, analysis) in enumerate(rows):
        if i % 32 == 0:
            _check(stop)
        if (analysis is not None
                or not isinstance(terms, list) or len(terms) != len(wire.OFFER) + 1
                or type(terms[-1]) is not int or terms[-1] not in (1, 2, 3)
                or not isinstance(prices, list) or len(prices) != 2
                or not isinstance(prices[1], list) or not 0 < len(prices[1]) <= wire.MAX_PRICES):
            raise ValueError("incomplete ladder")
        oid = terms[OID]
        rungs += len(prices[1])
        if rungs > MAX_RUNGS:
            raise ValueError("large price inventory")
        remember(oid, tuple(terms[k] for k in GROUP))
        if terms[SCOPE] == "full_game":
            full[oid] = i, terms, prices
        elif terms[SCOPE] == "first_period":
            periods += 1
        else:
            raise ValueError("unexpected period")
    if (not MIN_FULL <= len(full) <= min(MAX_FULL, wire.MAX_GROUPS) or periods > wire.MAX_PERIOD_GROUPS
            or doc["received"] < len(primary) + len(full)):
        raise ValueError("unexpected inventory size")
    return full


def _intersection(raw, doc, current, stop):
    if MARKER not in raw:
        return  # No marker on the preceding publication, including an opt-out.
    old = json.loads(raw, object_pairs_hook=_unique)
    stamp, prior = old[FIELD]
    previous = _catalog(old, stop)
    middle = old["built_at"]
    if (not 0 < wire.ts(doc["built_at"]) - wire.ts(middle) < wire.LIFE
            or stamp != _fingerprint(old, prior, stop)[0]):
        return
    bits = bytearray((len(doc["research_prices"]["other"]) + 7) // 8)
    for oid, (i, terms, prices) in current.items():
        _check(stop)
        if oid not in previous:
            continue
        _, old_terms, old_prices = previous[oid]
        # Python's list equality treats True, 1 and 1.0 as interchangeable.
        # Compare the typed JSON representations of every term and rung.
        if json.dumps([old_terms, old_prices[1]], allow_nan=False) != json.dumps([terms, prices[1]], allow_nan=False):
            continue
        # Reconstruct B's exact typed price seal at B's original time.
        # C's public price is checked by the ordinary loader on every use.
        o = wire.unpack("nhl", middle, old_terms)
        if o and old_prices[0] == wire.seal(o, old_prices[1]):
            bits[i // 8] |= 1 << (i % 8)
    if any(bits):
        result = [old["research_prices"][BEFORE], middle, bits.hex()]
        if gap_enabled() and isinstance(prior, list) and len(prior) in (3, 4):
            ancestors = [prior[:3]]
            if len(prior) == 4 and isinstance(prior[3], list):
                ancestors.extend(prior[3])
            old_mask_len = 2 * ((len(old["research_prices"]["other"]) + 7) // 8)
            now_ts, mid_ts = wire.ts(doc["built_at"]), wire.ts(middle)
            chain = []
            for hop in ancestors[:MAX_CHAIN]:
                _check(stop)
                if not isinstance(hop, list) or len(hop) != 3:
                    continue
                anc_parent, anc_mid, anc_mask = hop
                if (not isinstance(anc_parent, str) or len(anc_parent) != 64
                        or bytes.fromhex(anc_parent).hex() != anc_parent
                        or not isinstance(anc_mid, str) or not isinstance(anc_mask, str)
                        or len(anc_mask) != old_mask_len):
                    continue
                anc_ts = wire.ts(anc_mid)
                if not (0 < now_ts - anc_ts < wire.LIFE and anc_ts < mid_ts):
                    continue
                anc_bits = bytes.fromhex(anc_mask)
                if anc_bits.hex() != anc_mask:
                    continue
                hop_bits = bytearray(len(bits))
                for oid, (i, _, _) in current.items():
                    if bits[i // 8] & (1 << (i % 8)):
                        old_i = previous[oid][0]
                        if anc_bits[old_i // 8] & (1 << (old_i % 8)):
                            hop_bits[i // 8] |= 1 << (i % 8)
                if any(hop_bits):
                    chain.append([anc_parent, anc_mid, hop_bits.hex()])
            if chain:
                result.append(chain)
        return result


def record(doc, raw):
    """Use only the predecessor bytes just read for the ordinary one-step guard."""
    if len(raw) > MAX_INPUT:
        return "size"
    try:
        stop = budget(WRITE_SECONDS, WRITE_WALL_SECONDS)
        resident = _peak_bytes()
        if type(resident) is not int or not 0 < resident <= PEAK_LIMIT:
            return "memory"
        current = _catalog(doc, stop)
        fallback = "seed"
        try:
            proof = _intersection(raw, doc, current, stop)
        except Duplicate:
            fallback, proof = "previous_duplicate", None
        except BAD:
            fallback, proof = "previous_invalid", None  # Start a new chain. Never fill a missing capture.
        _check(stop)
        stamp, size = _fingerprint(doc, proof, stop)
        packet = [stamp, proof]
        extra = len(json.dumps({FIELD: packet}))  # "{}" replaces ", " in a nonempty object
        pkt_limit = 0 if MAX_PACKET == 0 else (MAX_PACKET_CHAIN if isinstance(proof, list) and len(proof) == 4 else MAX_PACKET)
        if extra > pkt_limit or size + extra > min(MAX_INPUT, wire.MAX_WIRE):
            return "size"
        _check(stop)
        doc[FIELD] = packet
        return "recorded" if proof else fallback
    except BudgetExpired:
        return "time"
    except Duplicate:
        return "duplicate"
    except BAD:
        return "inventory"
    except Exception:
        # This optional packet must never veto the current price write.
        return "error"


def read(doc, size, origin, checked, source, read_wall=None):
    """Decode against the raw order only. The priced board may have dropped or reordered groups."""
    try:
        if (size > MAX_INPUT or FIELD not in doc or doc["research_prices"]["other"] is not source["other"]
                or doc["research_prices"][BEFORE] != source[BEFORE] or doc["built_at"] != source["seen"]):
            return
        stop = budget(READ_SECONDS, renewal_limits()[2] if read_wall is None else read_wall)
        stamp, proof = doc[FIELD]
        if not isinstance(proof, list) or len(proof) not in (3, 4):
            return
        parent, middle, mask = proof[:3]
        rows = doc["research_prices"]["other"]
        count = len(rows)
        want_len = 2 * ((count + 7) // 8)
        if not MIN_FULL <= count <= MAX_TOTAL:
            return
        checked_ts, middle_ts, doc_ts = wire.ts(checked), wire.ts(middle), wire.ts(doc["built_at"])
        chosen_mask = None
        if parent == origin and checked_ts < middle_ts < doc_ts:
            chosen_mask = mask
        elif gap_enabled() and len(proof) == 4 and isinstance(proof[3], list):
            for hop in proof[3][:MAX_CHAIN]:
                if not isinstance(hop, list) or len(hop) != 3:
                    continue
                anc_parent, anc_mid, anc_mask = hop
                if anc_parent == origin and checked_ts < wire.ts(anc_mid) < middle_ts < doc_ts:
                    chosen_mask = anc_mask
                    break
        if (not isinstance(chosen_mask, str) or len(chosen_mask) != want_len
                or stamp != _fingerprint(doc, proof, stop)[0]):
            return
        _check(stop)
        bits = bytes.fromhex(chosen_mask)
        full = _catalog(doc, stop)
        valid = {oid for oid, (i, _, _) in full.items() if bits[i // 8] & (1 << (i % 8))}
        _check(stop)
        if valid and bits.hex() == chosen_mask and len(valid) == sum(b.bit_count() for b in bits):
            return valid
    except BAD:
        return
