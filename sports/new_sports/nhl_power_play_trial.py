"""Bounded worker-only prospective trial of NHL power-play scoring and participation."""

import time
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from forecast_feedback import nhl_receipts as contract
from forecast_feedback import opportunity as op
from forecast_feedback import period_receipts, single_offer

from . import (
    discover,
    identity,
    period_outcomes,
    research,
    settle,
    splits,
    store,
    usage_trials,
)
from . import nhl_power_play as model
from . import period_model as proof

VERSION = op.version(
    "nhl-power-play-1",
    __file__,
    model.__file__,
    contract.__file__,
    proof.__file__,
    op.__file__,
    research.__file__,
    splits.__file__,
    period_outcomes.__file__,
    period_receipts.__file__,
    single_offer.__file__,
    identity.__file__,
    settle.__file__,
    store.__file__,
    usage_trials.__file__,
)
MAX_EVENTS = 48
MAX_PAIRS = 96
SECONDS = 0.8


class _Defer(Exception):
    """Leave the entire unsealed offer for the next invocation."""


def _seal(rec, current, result, group, expires):
    locator = {
        k: rec[k]
        for k in (
            "sport",
            "event",
            "players",
            "team",
            "opponent",
            "team_tag",
            "opponent_tag",
            "stat",
            "scope",
            "start",
        )
    }
    locator.update(expires=expires, proof=rec["identity_digest"], home=current["home"], season=current["season"])
    quote = ("standard", rec["sides"], rec["observed_at"]) if group == "two_sided" else None
    row = op.prediction(
        sport="nhl",
        event=rec["event"],
        player=rec["players"][0],
        stat=rec["stat"],
        period=rec["scope"],
        platform=rec["platform"],
        offer=rec["offer"],
        revision=rec["revision"],
        line=rec["line"],
        base=rec["predictions"]["p1"]["projection"],
        model=contract.CONTROL,
        variant=VERSION + ":" + group,
        baseline_at=rec["as_of"],
        known=rec["as_of"],
        start=rec["start"],
        result=result,
        ref=locator,
        locator=locator,
        quote=quote,
    )
    if quote is None:
        terms = {"platform": rec["platform"], "sides": rec["sides"], "variant": "standard"}
        row = single_offer.tag(row, terms, rec["observed_at"], 300)
    row.update(
        power_play_protocol=contract.PROTOCOL,
        fixture=current,
        history_digest=rec["input_digest"],
        identity_digest=rec["identity_digest"],
        revisions_digest=rec["revisions_digest"],
        quote_until=op.iso(min(op.ts(expires), op.ts(rec["start"]), op.ts(rec["observed_at"]) + 300)),
    )
    proof.require(contract.valid(row) and len(op.encode(row)) <= 6000, "invalid_power_play_receipt")
    return row


def _ready(doc, now, dropped):
    ready = {}
    for row in doc["rows"]:
        try:
            o = row["offer"]
            if o.get("stat") != model.MARKET or o.get("scope") != "full_game":
                continue
            group = period_receipts.kind("nhl", o)
            proof.require(group and op.ts(o["observed_at"]) >= op.ts(contract.COMMITTED), "unregistered_quote")
            proof.eligible("nhl", row, doc["built_at"], now)
            proof.require(row["quote"].get("missing_reason") != "quote_differs", "undisplayed_control")
            key = usage_trials._key("nhl", row)
            if key in ready:
                ready[key] = None
                dropped["ambiguous_offer"] += 1
                continue
            proto = dict(
                zip(op.IDENTITY[:-1], key), version=contract.CONTROL, candidate_version=VERSION + ":" + group
            )
            ready[key] = (row, group, proto)
        except proof.Skip as exc:
            dropped[str(exc)] += 1
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
            dropped["invalid_snapshot"] += 1
    return [item for item in ready.values() if item]


def _read(directory, eid, stamp):
    whole = settle.event_rows(directory / "history.db", "nhl", eid, stamp)
    detail = settle.event_rows(directory / "splits" / "history.db", "nhl", eid, stamp)
    return whole, detail, model.game(whole, detail, eid, proof.instant(stamp))


def _results(directory, journal, deadline, now):
    """The exact original skater, start and both teams must reconcile again at result time."""
    due = op.due(journal, "nhl", clock=lambda: now.timestamp(), limit=48)
    sealed = op.sealed_times(journal, "nhl", [ref for ref, _ in due])
    checked, outcomes = [], []
    stamp = now.isoformat()

    @lru_cache(maxsize=2)
    def event(eid):
        return _read(directory, eid, stamp)

    for ref, locator in due:
        if time.monotonic() >= deadline:
            break
        if (
            ref not in sealed
            or op.digest(["nhl", locator]) != ref
            or locator["sport"] != "nhl"
            or locator["stat"] != model.MARKET
            or locator["scope"] != "full_game"
        ):
            continue
        rec = dict(locator, issued_at=op.iso(sealed[ref]))
        raw, detail, joined = event(rec["event"])
        value = None
        if joined and joined["season"] == rec["season"] and str(joined["home"]) == rec["home"]:
            result = period_outcomes.numeric(rec, raw, detail, {}, stamp)
            if result["status"] == "final":
                value = result["result"]
        # Never turn incomplete games into a zero or void. Recheck later corrections.
        outcomes.append(op.resolution("nhl", locator, value, stamp, pending=value is None))
        checked.append(ref)
    return outcomes, checked


def run(root, *, budget=SECONDS, clock=lambda: datetime.now(UTC), known=None):
    """Use only a live, freshly published board. Never score a historical replacement quote."""
    directory = Path(root) / "nhl"
    journal = directory / contract.STORE
    if budget <= 0 or not contract.enabled() or not (directory / "history.db").is_file():
        return {}
    started = time.monotonic()
    deadline = started + min(SECONDS, budget)
    now = clock()
    if now.timestamp() < op.ts(contract.COMMITTED):
        return {}
    from . import member

    def seconds():
        return clock().timestamp()

    report = {}
    if (journal / op.FILE).is_file():
        # Archive corrections and pending rechecks keep their own elapsed time allowance.
        outcomes, checked = _results(directory, journal, started + (deadline - started) * 0.25, now)
        report = op.write(journal, outcomes=outcomes, checked=checked, clock=seconds)
        if report.get("paused") or time.monotonic() >= deadline:
            return report
    doc = member.read_snapshot(root, "nhl", now, cache=False)
    if (
        not doc
        or doc.get("sport") != "nhl"
        or not op.ts(contract.COMMITTED) <= op.ts(doc["built_at"]) <= now.timestamp()
        or now.timestamp() - op.ts(doc["built_at"]) > member.SNAPSHOT_MAX_AGE_S
    ):
        return dict(report, snapshot="unavailable")
    dropped = Counter()
    ready = _ready(doc, now, dropped)
    seen = op.recorded(journal, [proto for _, _, proto in ready])
    todo = [(row, group) for row, group, proto in ready if op.identity(proto) not in seen]
    report.update(eligible=len(ready), seen=len(seen), excluded=dict(dropped))
    if not todo or time.monotonic() >= deadline:
        if todo:
            report["deferred"] = len(todo)
        return report
    # Keep one team's requested games adjacent to reuse reconciled boxes.
    todo.sort(
        key=lambda pair: tuple(pair[0]["offer"].get(k) or "" for k in ("start", "event_id", "team", "player_id"))
    )
    known = known if known is not None else discover.load(directory, doc["built_at"])
    verify = proof.history_pair(directory, "nhl", doc, known=known)
    events = 0

    @lru_cache(maxsize=MAX_EVENTS)
    def load(eid):
        nonlocal events
        if time.monotonic() >= deadline or events >= MAX_EVENTS:
            raise _Defer
        events += 1
        return _read(directory, eid, doc["built_at"])[2]

    def recent(pid):
        if time.monotonic() >= deadline:
            raise _Defer
        return store.history(directory / "history.db", "nhl", pid, 20, as_of=doc["built_at"])

    @lru_cache(maxsize=4)
    def opponents(anchors, opponent):
        return model.opponent_games(anchors, opponent, recent, proof.instant(doc["built_at"]))

    work = []
    for offset, (row, group) in enumerate(todo):
        try:
            if time.monotonic() >= deadline or len(work) >= MAX_PAIRS:
                raise _Defer
            rec = verify(row)
            if time.monotonic() >= deadline:
                raise _Defer
            current = model.fixture(rec, known)
            result = model.estimate(rec, row["research_log"]["games"], current, load, opponents)
            work.append(_seal(rec, current, result, group, row["quote"]["expires_at"]))
        except _Defer:
            report["deferred"] = len(todo) - offset
            break
        except proof.Skip as exc:
            dropped[str(exc)] += 1
        except (ValueError, TypeError, IndexError, AttributeError, KeyError, OverflowError):
            dropped["cannot_verify"] += 1
    if work:
        journal.mkdir(exist_ok=True)
        report.update(op.write(journal, work, clock=seconds))
    report.update(excluded=dict(dropped), event_reads=events, cache_hits=load.cache_info().hits)
    return report
