"""Append-only log of every slip Auto-build generated (owner 2026-11-16: "go over every 4 man ever generated" found that only each
member's latest batch was kept, so Auto-build could not be reviewed). One JSON line per DISTINCT slip, written once per shared build
(workspace_api._generate runs once per option set per GEN_TTL, however many members ask), never per request.

What a line holds: when, the options asked for, and each leg's identity as generated (sport, platform, row id, player, stat, period,
line, side, line type, printed chance, ranked chance, letter, start, the match keys the pick log settles under). No member id.
Read back only through slip_audit (admin, paged). Never read on a member path; a failed write never costs a member their slips.

AUTOBUILD_LOG=0 turns it off (no deploy). The file stops growing at MAX_BYTES (said once in the server log).

Audit 2026-11-28: _SEEN lived in the process only, so every restart wrote the slips of the next builds again (33 repeated slip ids
in a 600-slip admin sample). The first write of a process now reads the signatures of the file's last TAIL_BYTES (bounded) into
_SEEN. A non-CS2 leg also carries its settle ref (the same settle_key / ref a tracked receipt gets), so slip_audit can settle it
from that sport's own results; lines written before this carry none and stay unsettled there."""
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict

VERSION = "abl-1"
NAME = "autobuild_log.jsonl"
MAX_BYTES = 150 * 1024 * 1024
SEEN_MAX = 50000
_LOCK = threading.Lock()
_SEEN = OrderedDict()                   # slip signatures already written by this process (a restart may repeat a slip: readers dedupe)
_FULL = [False]
TAIL_BYTES = 4 * 1024 * 1024            # how much of an existing log a new process reads to learn the slips already written
_SEEDED = set()                         # log paths whose tail this process has read


def signature(platform, entry_type, keys):
    return "|".join([str(platform), str(entry_type)] + sorted(str(k) for k in keys))


# Do not key a receipt by row id alone. Offers can move in place and a
# re-forecast can change the allocation without changing the line at all.
# Observation timestamps, settlement lookups and member filters are excluded.
EVIDENCE = ("projection", "p_push", "multiplier", "model_staked", "revision", "pkey", "price_basis")
ORDER_EVIDENCE = ("selection_score", "selection_evidence")
IDENTITY = ("sport", "event", "book", "row_id", "stat", "period", "line", "line_type", "start", "side",
            "model", "p", "grade", "rank_p", "rank_p_c1", "awper_hs", *EVIDENCE)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()[:32]


SCREEN_FLAGS = ("market_decided", "board", "unpriced")


def screen_inputs(leg):
    """Private receipt only. Do not infer absent inputs on a historical read."""
    q = leg.get("rank_p_exact")
    if (type(q) not in (int, float) or not 0 < q <= 1 or round(q, 4) != leg.get("rank_p")
            or not all(type(leg.get(k)) is bool for k in SCREEN_FLAGS)):
        return {}
    return {"rank_p_exact": q, **{k: leg[k] for k in SCREEN_FLAGS}}


def policy_inputs(value):
    """Strict allowlist for the private audit. Never fill old receipts from current settings."""
    flags = ("selection_enabled", "value_enabled", "reference_conflict", "same_event")
    if (not isinstance(value, dict) or value.get("version") != "draft-inputs-1"
            or set(value) != {"version", "path", "reference_by_losses", *flags}
            or not all(type(value[k]) is bool for k in flags)):
        return {}
    rates, path = value["reference_by_losses"], value["path"]
    if rates is not None and (not isinstance(rates, list) or not 1 <= len(rates) <= 8
                              or not all(type(v) in (int, float) and 0 <= v <= 10000 for v in rates)
                              or rates[0] <= 0 or any(a < b for a, b in zip(rates, rates[1:]))):
        return {}
    if path == "linked_research":
        if not value["same_event"]:
            return {}
    elif not value["selection_enabled"]:
        if path != "disabled":
            return {}
    elif not rates or path != ("shared_game_research" if value["same_event"] else "distinct_game_reference"):
        return {}
    return {"entry_policy": value}


def _line_sig(rec):
    # Keep every historical signature byte-identical when no matched cell was used.
    def signature(leg):
        fields = [leg.get(field) for field in IDENTITY]
        ev = leg.get("selection_evidence")
        if isinstance(ev, dict) and ev:
            fields.extend([leg.get("selection_score"), {k: v for k, v in ev.items() if k not in ("as_of", "label")}])
        # A tighter rank can change the complete entry check even when the old
        # four-decimal display is identical. Legacy receipts retain their old IDs.
        if proof := screen_inputs(leg):
            fields.extend([rec.get("source"), proof])
        return _digest(fields)
    parts = sorted(signature(leg) for leg in rec.get("legs") or [])
    mode = (rec.get("mode"),) if rec.get("mode") else ()    # bm-1: the same legs reached through a build mode are their own line
    policy = policy_inputs(rec.get("entry_policy"))
    return _digest([rec.get("platform"), rec.get("entry_type"), parts, *mode, *policy.values()])


def _remember(key):
    _SEEN[key] = 1
    _SEEN.move_to_end(key)
    while len(_SEEN) > SEEN_MAX:
        _SEEN.popitem(last=False)


def _seed(path):
    """Read the signatures of the log's last TAIL_BYTES into _SEEN, once per path per process (caller holds _LOCK)."""
    key = str(path)
    if key in _SEEDED:
        return
    _SEEDED.add(key)
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return
    lines = data.splitlines()
    if size > TAIL_BYTES:
        lines = lines[1:]                   # the first line may be cut by the seek
    for ln in lines[-SEEN_MAX:]:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict) and isinstance(rec.get("legs"), list) and all(isinstance(l, dict) for l in rec["legs"]):
            _remember((key, _line_sig(rec)))


def _safe(fn, l):
    try:
        return fn(l)
    except Exception:                    # a missing settle ref never costs the line
        return None


def enabled():
    return os.environ.get("AUTOBUILD_LOG", "1").strip() != "0"


def quote_proof(leg):
    """UTC epoch seconds, independent of decision identity. Never infer a
    receipt from the build time or supply missing clocks on historical rows."""
    if "seen_at" not in leg or "quote_until" not in leg:
        return {}
    from slip_quality import _leg_epoch, quote_end
    seen, end = _leg_epoch(leg["seen_at"]), quote_end(leg)
    return {"seen_at": seen, "quote_until": end} if 0 < seen < end else {}


def _leg(l, slug=None, settle=None):
    d = {"sport": l.get("sport"), "book": l.get("book"), "row_id": l.get("row_id"), "side": l.get("side"), "line": l.get("line"),
         "line_type": l.get("line_type"), "player": l.get("player"), "team": l.get("team"), "stat": l.get("stat"), "period": l.get("period"),
         "event": l.get("event"), "start": l.get("start"), "p": l.get("p"), "rank_p": round(l["rank_p"], 4) if isinstance(l.get("rank_p"), float) else l.get("rank_p"),
         "grade": l.get("grade"), "model": l.get("model_version")}
    d.update((k, l[k]) for k in EVIDENCE if l.get(k) is not None)
    q = l.get("rank_p")
    if type(q) in (int, float) and 0 < q <= 1:
        d.update(rank_p_exact=q, **{k: bool(l.get(k)) for k in SCREEN_FLAGS})
    d.update(quote_proof(l))
    if l.get("selection_evidence") and l.get("selection_score") is not None:
        d.update(selection_score=l["selection_score"], selection_evidence=l["selection_evidence"])
    if (l.get("band") or {}).get("n"):          # what the rank read (admin only: no member answer carries it)
        d["band"] = l["band"]
    if l.get("awper_hs"):
        d["awper_hs"] = True
    if l.get("rank_p_c1") is not None:          # c1 shadow rank (slip_rank_c1, AUTOBUILD_RANK_C1_LOG=1 only): logged, never used to rank
        d["rank_p_c1"] = l["rank_p_c1"]
    if slug:
        d["match_slug"] = slug
    if settle:
        d["settle"] = settle
    return d


EMPTY_NAME = "autobuild_empty.jsonl"    # builds that gave no slip: what was asked and why, nothing of the member
EMPTY_MAX_BYTES, EMPTY_REPEAT_S = 5 * 1024 * 1024, 600
_EMPTY = OrderedDict()                  # {what was asked + reason: when it was last written}: the same empty build is one line per 10 min


def record_empty(path, at, o, mode, reason, source="generate"):
    """One line for a shared build that gave no slip (audit 2026-12-17: such builds left no trace). o: the route's options. -> written?"""
    if not enabled():
        return False
    rec = {"v": "abe-1", "at": at, "source": source, "mode": mode, "platform": o.get("platform"), "entry_type": o.get("entry_type"), "asked": o.get("count"),
           "n": o.get("size"), "sports": list(o.get("sports") or ()), "reason": str(reason or "")[:300]}
    key, now = _digest([str(path)] + [v for k, v in rec.items() if k != "at"]), time.monotonic()
    with _LOCK:
        if now - _EMPTY.get(key, -EMPTY_REPEAT_S) < EMPTY_REPEAT_S:
            return False
        try:
            if os.path.exists(path) and os.path.getsize(path) > EMPTY_MAX_BYTES:
                return False
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, separators=(",", ":")) + "\n")
        except OSError:
            return False
        _EMPTY[key] = now
        _EMPTY.move_to_end(key)
        while len(_EMPTY) > 500:
            _EMPTY.popitem(last=False)
    return True


def record(path, at, options, slips, slug_of=None, source="generate", settle_of=None):
    """Append the slips not written before. slips: slip_quality.build's own slips ({"platform", "entry_type", "legs", "all_hit", ...}).
    slug_of(leg) -> the pick log's match slug of a CS2 leg (or None); settle_of(leg) -> {"key", "ref", "start"} of a non-CS2 leg
    (or None). -> how many lines were written."""
    if not enabled() or not slips:
        return 0
    staged = {}
    order = []
    with _LOCK:
        _seed(path)
        for position, s in enumerate(slips, 1):
            legs = s.get("legs") or []
            rec = {"v": VERSION, "at": at, "source": source, "platform": s.get("platform"), "entry_type": s.get("entry_type"), "n": len(legs),
                   "same_match": bool(s.get("same_match")), "all_hit": round(s["all_hit"], 4) if isinstance(s.get("all_hit"), float) else s.get("all_hit"),
                   "options": options, "legs": [_leg(l) for l in legs],
                   **policy_inputs(s.get("_entry_policy")),
                   # bm-1 (slip_modes): how the member asked for it, and the listed pairs that joined its same-game legs
                   **({"mode": s["mode"]} if s.get("mode") else {}),
                   **({"pairs": [{k: p.get(k) for k in ("a", "b", "id", "rel", "stats", "rho", "table")} for p in s["pairs"]]} if s.get("pairs") else {})}
            sig = _line_sig(rec)
            order.append(sig)
            key = (str(path), sig)
            if key in _SEEN:
                _SEEN.move_to_end(key)
                continue
            if key in staged:
                continue
            for d, leg in zip(rec["legs"], legs):
                if d["sport"] == "cs2" and slug_of:
                    slug = _safe(slug_of, leg)
                    if slug:
                        d["match_slug"] = slug
                elif d["sport"] != "cs2" and settle_of:
                    settle = _safe(settle_of, leg)
                    if settle:
                        d["settle"] = settle
            rec.update(decision_id=sig, position=position)
            staged[key] = rec
        if not staged:
            return 0
        # A cohort of newly logged receipts can contain gaps if another batch
        # already generated some of those entries. Never count these as wagers.
        batch = _digest([at, source, order])
        lines = [json.dumps(dict(r, batch=batch, batch_size=len(order)), default=str, separators=(",", ":"))
                 for r in staged.values()]
        data = ("\n".join(lines) + "\n").encode("utf-8")
        try:
            with open(path, "a+b") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                if size:
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        data = b"\n" + data  # recover after an interrupted final record
                if size + len(data) > MAX_BYTES:
                    if not _FULL[0]:
                        _FULL[0] = True
                        print(f"autobuild_log: {path} reached the {MAX_BYTES}-byte write limit", flush=True)
                    return 0
                f.seek(0, os.SEEK_END)
                f.write(data)
        except OSError:
            return 0
        for key in staged:
            _remember(key)
    return len(staged)
