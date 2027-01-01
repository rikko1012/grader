"""Preserve finished PP skater games across one NHL worker gap. No quotes, predictions or clocks are renewed here."""
import hashlib
import time
from functools import lru_cache

from offer_contracts import new_sports_prices as wire, nhl_full as contract, nhl_period
from . import nhl_full_witness as witness


BEFORE = witness.BEFORE
PASS = "_nhl_full_pass"
SOURCE = "_nhl_capture"
PROOFS = "_nhl_full_proofs"
MAX_CAPTURE = 4 * 1024 * 1024


def preceding(directory, parsed, *, audit=None):
    """Record the immediately preceding complete file even if the quote reader was down.

    The optional second update requires positive evidence at the middle
    capture. A changed ladder or a withdrawal still needs a new worker pass.
    """
    parsed.pop(witness.FIELD, None)
    if not isinstance(parsed.get("research_prices"), dict):
        if audit is not None and witness.enabled():
            audit.update(nhl_continuity="inventory", nhl_continuity_ms=0)
        return
    parsed["research_prices"].pop(BEFORE, None)
    if not contract.enabled():
        return
    try:
        with (directory / "offers.json").open("rb") as f:
            raw = f.read(MAX_CAPTURE + 1)
    except OSError:
        raw = b""
    has_parent = 0 < len(raw) <= MAX_CAPTURE
    if has_parent:
        parsed["research_prices"][BEFORE] = hashlib.sha256(raw).hexdigest()
    if witness.enabled():
        started = time.perf_counter()
        try:
            reason = witness.record(parsed, raw) if has_parent else ("size" if raw else "missing")
        except Exception:
            parsed.pop(witness.FIELD, None)
            reason = "error"
        if audit is not None:
            audit["nhl_continuity"] = reason
            audit["nhl_continuity_ms"] = round(1000 * (time.perf_counter() - started))


def _games(log):
    # In particular never copy a point, forecast, side, letter or stake.
    return {k: v for k, v in log.items() if k != "point"}


def _single(block, seen, *, raw=False):
    """The normal board keeps the first duplicate. Don't base any extra evidence on such a capture."""
    if (block["sport"], block["platform"], block["seen"]) != ("nhl", wire.PP, seen):
        return False
    ids, groups = set(), set()
    fields = tuple(wire.OFFER.index(k) for k in ("event_id", "player_id", "scope", "stat"))
    for compact, _, analysis in wire.groups("nhl", block["other"]):
        oid = compact[wire.OFFER.index("offer_id")]
        group = tuple(compact[n] for n in fields)
        if oid in ids or group in groups or (raw and analysis is not None):
            return False
        ids.add(oid)
        groups.add(group)
    return True


def issue(doc, source, limit):
    """Only the worker sees fresh identity evidence. Seal eligible games after all ordinary work has its bytes."""
    from .price_options import _size
    try:
        deadline = time.perf_counter() + .30
        proof = source[PROOFS]
        if not proof or not contract.enabled():
            return
        block = doc["research_prices"][wire.PP]
        checked, seen = doc["built_at"], block["seen"]
        receipt = [source[SOURCE], seen, checked, doc["source"]["last_success"]]
        at, history = wire.ts(checked), wire.ts(doc["source"]["last_success"])
        observed = wire.ts(seen)
        if (not history <= at < history + 21600 or not observed <= at < observed + wire.LIFE
                or doc["feeds"][wire.PP]["at"] != seen or not _single(source, seen, raw=True)):
            return
        base_size = _size(doc)
        room = limit - 1024 - base_size - _size({PASS: [receipt, {}]})
        # Several markets and teammates share a game. Never cache an offer,
        # result or cutoff, or share this cache with another worker pass.
        game_time = lru_cache(maxsize=1024, typed=True)(contract._game_time)
        cutoff = min(at, observed)
        def collect(left, *, both=False):
            mask, notes = (3 if both else 1), {}
            for compact, prices, analysis in wire.groups("nhl", block["other"]):
                if left < 100 or time.perf_counter() >= deadline:
                    break
                if compact[-1] != mask or not analysis or analysis[2] or not analysis[3] or analysis[1] != checked:
                    continue
                oid = compact[wire.OFFER.index("offer_id")]
                if oid not in proof or wire.is_period("nhl", compact):
                    continue
                p, o, log = proof[oid], wire.unpack("nhl", seen, compact), _games(analysis[3])
                # Goalies have ordinary histories but no skater role mapping.
                # Reject them before accessing skater-only evidence. Otherwise
                # one valid goalie aborts issuance for every player in the file.
                if not o or not contract.eligible(o, log, cutoff, game_time=game_time, both=both):
                    continue
                facts = p["proof"]
                evidence = [p["role"], p["team_id"], p["opponent_id"], p["source_start"],
                            facts["event_observed_at"], facts["player_observed_at"]]
                if (p["checked_at"] != checked or p["resolved"] is not True or p["sport"] != p["source"]
                        or p["source"] != "nhl" or facts.get("roster_basis") or facts.get("delayed_slot")
                        or any(facts["provider_" + k] != o[k] or p[k] != log[k] for k in ("event_id", "player_id"))
                        or not nhl_period._valid(o, p["event_id"], p["player_id"], evidence, at)):
                    continue
                stop = min(contract.end(receipt, evidence), wire.ts(o["start"]))
                if stop <= at + wire.ANALYSIS_LIFE:
                    continue
                note = [evidence, contract.seal(receipt, compact, prices[1], evidence, log, both=both)]
                size = _size(note) + len(oid) + 5
                if size <= left:
                    notes[oid] = note
                    left -= size
            return notes, left

        notes, left = collect(room)
        if notes:
            doc[PASS] = [receipt, notes]  # private to this generation, stripped before renewal or transport
        if not contract.both_enabled() or left < 100 or time.perf_counter() >= deadline:
            return

        # The caller finishes the original named games before spending any
        # remaining bytes or time on v2. Both passes share this one deadline.
        def supplement(reserved):
            try:
                if time.perf_counter() >= deadline:
                    return
                extra, _ = collect(left - reserved - _size({contract.BOTH_FIELD: {}}), both=True)
                if extra:
                    notes[contract.BOTH_FIELD] = extra  # private subkey, never an offer id
                    doc[PASS] = [receipt, notes]
            except contract.BAD:
                return

        # Synchronous size for the immediately following named-game check.
        # The outer braces of the new field replace one comma in this nonempty doc.
        used = base_size + (_size({PASS: doc[PASS]}) - 1 if notes else 0)
        return used, supplement
    except contract.BAD:
        return


def renew(doc, prior, source, now, limit, *, through=None):
    """An expired worker generation is evidence only. Never recover a quote, a missing worker log or a changed ladder."""
    from .price_options import _size
    try:
        if PASS not in prior:
            return "no_receipt"
        old, current = (d["research_prices"][wire.PP] for d in (prior, doc))
        receipt, notes = prior[PASS]
        origin, seen, checked, history = receipt
        first, latest, at = wire.ts(seen), wire.ts(current["seen"]), wire.ts(checked)
        if (not contract.enabled() or prior["feeds"][wire.PP]["at"] != seen or doc["feeds"][wire.PP]["at"] != current["seen"]
                or prior["built_at"] != checked or history != prior["source"]["last_success"]):
            return "revision"
        if (not at + wire.ANALYSIS_LIFE < now < at + contract.LIFE
                or not first <= latest < first + wire.LIFE or not latest <= now < latest + wire.LIFE):
            return "clock"
        approved = deadline = None

        def check_time():
            if deadline is not None and witness.expired(deadline):
                raise witness.BudgetExpired

        if origin != (source[SOURCE] if latest == first else source.get(BEFORE)):
            if not through or latest == first or not witness.enabled():
                return "predecessor"
            cpu, wall, read_wall = witness.renewal_limits()
            deadline = witness.budget(cpu, wall)
            approved = witness.read(through["doc"], through["size"], origin, checked, source, read_wall)
            if not approved:
                return "unverified"
            check_time()
        if not _single(source, current["seen"], raw=True) or not _single(old, seen):
            return "ambiguous"
        # The two-step check has one clock for both sides. Publish only after
        # both traversals finish, so contention cannot select a prefix of rows.
        target = {} if deadline is not None else current
        check_time()
        # The prices can be several MiB. Charge the full compact JSON document
        # exactly, encoding the prices just once and replacing only the null token.
        prices_size = _size(doc["research_prices"])
        board_size = _size(dict(doc, research_prices=None)) - len("null") + prices_size
        left = min(wire.MAX_WIRE - prices_size, limit - 512 - board_size)
        def attach(notes, room, field, *, both=False):
            mask = 3 if both else 1
            left = room - _size({field: [receipt, current["seen"], {}]})
            check_time()
            if left <= 0:
                return 0
            pos = wire.OFFER.index("offer_id")
            previous = {c[pos]: (c, p[1], a) for c, p, a in wire.groups("nhl", old["other"]) if c[pos] in notes}
            kept = {}
            for compact, prices, analysis in wire.groups("nhl", current["other"]):
                if deadline is not None:
                    check_time()
                    if left < 100:
                        break
                oid = compact[pos]
                if (compact[-1] != mask or analysis is not None or oid not in previous
                        or approved is not None and oid not in approved):
                    continue  # includes every earlier lock
                old_terms, choices, proof = previous[oid]
                evidence, stamp = notes[oid]
                if (old_terms != compact or choices != prices[1] or not proof or proof[2] or proof[1] != checked
                        or now >= contract.end(receipt, evidence)
                        or proof[0] != wire.digest(["nhl", seen, old_terms, *proof[1:]])):
                    continue
                games = _games(proof[3])
                if stamp != contract.seal(receipt, compact, choices, evidence, games, both=both):
                    continue
                item = [evidence, stamp, games]
                size = _size(item) + len(oid) + 5
                if size <= left:
                    kept[oid] = item
                    left -= size
            if kept:
                target[field] = [receipt, current["seen"], kept]
            return left

        left = attach(notes, left, contract.FIELD)
        extra = notes.get(contract.BOTH_FIELD)
        if left > 100 and isinstance(extra, dict) and extra and contract.both_enabled():
            attach(extra, left, contract.BOTH_FIELD, both=True)
        if deadline is not None:
            check_time()
            current.update(target)
        if contract.FIELD not in target and contract.BOTH_FIELD not in target:
            return "capacity" if left <= 0 else "no_match"
        if deadline is not None:
            return "two_updates"
        return "same" if first == latest else "one_update"
    except witness.BudgetExpired:
        if through is not None:
            through["renew_cut"] = True
        return "budget"
    except contract.BAD:
        return "invalid"
