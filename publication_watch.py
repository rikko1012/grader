"""Notice a loss of player data even if another good board arrives between site checks.

Each new snapshot is checked while its records are already available. Only
small in-memory signatures of the offers survive, independent of matched
athlete IDs. Only times and totals reach the private monitor. No disk,
network, raw provider data, member state or work on the read path.
"""
from __future__ import annotations

import os
import re
from datetime import datetime

DAY = 86400
LIMIT = 12
_EVIDENCE = 7  # low bits: player history, dated model, full matchup


def _limit(item, cs2):
    if not isinstance(item, dict):
        return None
    if cs2:
        if (item.get("exposure_hold") or item.get("hltv_retry") or item.get("available") is False
                or item.get("unavailable") or item.get("side_unavailable")):
            return 0.
        units = item.get("units_model", item.get("units"))
        if not item.get("ap"):
            if item.get("letter_held") or item.get("ga") == "ga-1":
                return 0.
            # The pre-serialization counterpart of the native CS2 no-stake
            # check. record_of exports only A/B letters and renames graded_*.
            if (type(units) in (int, float) and units == 0 and item.get("prop") in ("kills", "hs")
                    and item.get("graded_model") and item.get("graded_at") and item.get("side") in ("More", "Less")
                    and (item.get("model_grade") or item.get("grade")) not in ("A+", "A", "A-", "B+", "B", "B-")):
                return 0.
        if item.get("cap_n"):
            full = item.get("units_full")
            if type(units) in (int, float) and type(full) in (int, float) and units < full:
                return units
        return None
    rec = item.get("rec")
    s = rec.get("scout") if isinstance(rec, dict) else None
    if not isinstance(s, dict):
        return None
    fact = s.get("offer_fact")
    if not isinstance(fact, dict):
        fact = {}
    if (s.get("no_stake") == "model_zero" or s.get("chance_withheld") or s.get("source_hold") or s.get("reliability")
            or fact.get("chance_withheld") or fact.get("actionable") is False or fact.get("stake")):
        return 0.


def hold_revision(prev, index, body, *, cs2=False, held_stats=0):
    """New source vetoes cannot wait behind an older board. Read the existing
    in-memory index once at publication, retaining only the revision number.
    Releasing a veto or replacing a price alone allows the usual warm copy.
    """
    if not prev or prev.get("body") is None:
        return 0
    rev = prev.get("hold_rev", 0)
    if held_stats & ~prev.get("held_stats", 0):
        return rev + 1
    if prev["body"] is body:
        return rev
    old = prev.get("index") or {}
    for key, item in index.items():
        limit = _limit(item, cs2)
        if limit is not None:
            before = _limit(old.get(key), cs2)
            if before is None or limit < before:
                return rev + 1
    return rev


_HISTORY = {None: "no past results", 0: "0 past games"}
_READ = {"history-only": "past results only", "line-only": "line only", "no-forecast": "no forecast found"}


def why(rec):
    """What a published line lacks and how it is marked, in fixed words: the owner's report groups lost lines by it. "" = it has both.
    Never a name, an id or a sentence of the card."""
    try:
        return _why(rec)
    except (AttributeError, TypeError):
        return "unreadable line"


def _why(rec):
    s, o = rec.get("scout") or {}, rec.get("offer") or {}
    n = ((rec.get("history") or {}).get("l10") or {}).get("n")
    out = [_HISTORY.get(n, "past results unreadable")] if type(n) is not int or n <= 0 else []
    if type(s.get("projection")) not in (int, float):
        out.append("no projection")
    elif s.get("ap") == "payout":
        out.append("payout estimate only")
    if not out:
        return ""
    app = f":{o.get('platform')}:"
    out += [f"{word} not linked" for word in ("player", "event") if app in str((rec.get(word) or {}).get("id"))]
    out += [word for field, word in (("view_only", "view only"), ("inventory_only", "listing only"), ("price_ladder_only", "other price"),
                                     ("price_pending", "price pending"), ("stale", "old")) if rec.get(field)]
    if (rec.get("state") or {}).get("kind", "ok") != "ok":
        out.append("state not ok")
    if s.get("chance_withheld"):
        out.append("chance withheld")
    elif s.get("hold"):
        out.append("held")
    out += [_READ[x] for x in (s.get("read_rev"),) if type(x) is str and x in _READ]
    return ", ".join(out)


_TAG = re.compile(r"[A-Za-z0-9._+\-]{1,56}")          # member_coverage's rule for a word that may leave this module
_LOST = {1: "history", 2: "forecast", 3: "history and forecast", 4: "matchup history", 5: "history", 6: "matchup history and forecast",
         7: "history and forecast"}


def _name_losses(prior, result, lost, now):
    """Which markets the lines of an open gap are in, on which app, and what each line looks like now. Kept a day, counts only."""
    log = [e for e in prior.get("lost_lines") or () if 0 <= now - e[1] < DAY]
    waiting, rows = result.get("waiting") or {}, {}
    for key, rec in lost.items():
        missing = waiting.get(key, 0) & ~(result["samples"].get(key) or 0) & _EVIDENCE
        if missing:
            m = rec["market"]
            row = (*(x if type(x) is str and _TAG.fullmatch(x) else "other" for x in (rec["offer"]["platform"], m["stat"], m["period"])),
                   _LOST[missing], why(rec) or "the line looks complete")
            rows[row] = rows.get(row, 0) + 1
    if rows:
        first, old = result["start"], {}
        if log and log[-1][0] == first:
            old = {tuple(r[:-1]): r[-1] for r in log.pop()[3]}
        rows = {k: max(n, old.get(k, 0)) for k, n in {**old, **rows}.items()}
        log.append((first, now, now, [[*k, n] for k, n in sorted(rows.items(), key=lambda x: (-x[1], x[0]))][:LIMIT]))
    if log:
        result["lost_lines"] = log[-LIMIT:]


def _sample(records, counts=None, prior=None, lost=None):
    # The keyed hash is process-local. Never use it to transfer results,
    # identify a player, change a line or carry state across a restart.
    current = {}
    for rec in records:
        if rec.get("price_ladder_only") or rec.get("sleeper_listing_only"):
            continue
        o, m, e = rec.get("offer") or {}, rec.get("market") or {}, rec.get("event") or {}
        if not (o.get("platform") and o.get("offer_id") and e.get("start_utc") and
                o.get("line") is not None and m.get("stat") and m.get("period")):
            continue
        key = hash((o["platform"], o["offer_id"], o["line"], e["start_utc"], m["stat"], m["period"]))
        # The exchange can keep its ID and line while withdrawing both
        # sides. Mirror the member board's removal only on explicit evidence.
        if (o["platform"] in ("polymarket", "kalshi") and rec.get("sport") in ("nba", "nfl")
                and e.get("status") == "scheduled" and (rec.get("state") or {}).get("kind") == "ok"
                and all(isinstance(o.get(s), dict) and o[s].get("offered") is False for s in ("over", "under"))):
            import grade_every
            if grade_every.enabled() and grade_every.empty(rec):
                if counts is not None:
                    counts["unavailable_exchange"] = counts.get("unavailable_exchange", 0) + 1
                continue
        h = ((rec.get("history") or {}).get("l10") or {}).get("n")
        sc = rec.get("scout") or {}
        # A form estimate inferred later from payout proves neither.
        full = type(h) is int and h > 0
        alt = ((rec.get("research_sample") or {}).get("l10") or {}).get("n")
        # A player-only log may graduate to full verified history. The
        # reverse loses matchup evidence, even if the same games remain.
        bits = (int(full or (type(alt) is int and alt > 0)) + 4 * full
                + 2 * bool(sc.get("forecast_at") and sc.get("model_version")))
        # Pack an opaque exact revision above the three evidence bits. No
        # second board index, provider data, or changes to gap eligibility.
        rev = o.get("revision")
        if o.get("revision_kind") == "exact" and type(rev) is str and rev:
            bits |= (hash(rev) & ((1 << 55) - 1) or 1) << 3
        if lost is not None and (((prior.get("samples") or {}).get(key) or 0) | ((prior.get("waiting") or {}).get(key) or 0)) & ~bits & _EVIDENCE:
            lost[key] = rec
        # Never attribute a loss to one of two rows with the very same ID.
        current[key] = bits if key not in current else None
    return current


def _next(prior, current, now):
    start = prior.get("start")
    history = [x for x in prior.get("closed", ()) if 0 <= now - x[0] < DAY]
    count = prior.get("count", 0)
    gone = prior.get("retired", 0)
    waiting = {}
    revised = {}
    prev_revised = prior.get("revised") or {}
    for k, bits in (prior.get("waiting") or {}).items():
        received = current.get(k)
        if received is None:
            gone += 1
        elif received & bits != bits:
            waiting[k] = bits
            still = prev_revised.get(k, 0) & ~received
            if still:
                revised[k] = still
    old = prior.get("samples") or {}
    for k, bits in current.items():
        last = old.get(k)
        if not last or bits is None:
            continue
        lost = last & ~bits & _EVIDENCE
        if lost:
            if k not in waiting:
                count += 1
            waiting[k] = waiting.get(k, 0) | lost
            # Retain only missing components that disappeared at the
            # revision boundary. A later reprice cannot explain an old gap.
            if last >> 3 and bits >> 3 and last >> 3 != bits >> 3:
                revised[k] = revised.get(k, 0) | lost
    if start and (now < start or (now == start and not waiting)):
        return dict(prior, unread=True)
    result = {"samples":current}
    if waiting:
        result.update(start=start or now, count=count, retired=gone, waiting=waiting)
        if revised:
            result["revised"] = revised
    elif start and start < now:
        history.append((start, now, count, gone))
    if history:
        result["closed"] = history[-LIMIT:]
    return result


def advance(prev, records, now):
    if os.environ.get("SCOUT_PUBLICATION_WATCH", "1") == "0":
        return {}
    prior = (prev or {}).get("publication_watch") or {}
    try:
        counts, lost = {}, {} if os.environ.get("SCOUT_COVERAGE_NAMES", "1") != "0" else None
        result = _next(prior, _sample(records, counts, prior, lost), now)
        if not result.get("unread"):
            result.update(counts)
            if lost is not None:
                try:
                    _name_losses(prior, result, lost, now)
                except Exception:                       # the names only explain a gap, they never decide whether there is one
                    pass
        return result
    except Exception:  # a malformed observation cannot prevent publication
        return dict(prior, unread=True)


def _alternates(doc, now, index, extras, pages, views):
    """Compare worker selection with the current, validated member response.
    Raw group counts include conflicts and locks, never count them as missing.
    None means this source did not prove the status of the last incident.
    """
    source = (doc.get("sources") or {}).get("prizepicks") or {}
    receipt = source.get("ladder")
    if not receipt or source.get("ok") is not True or not source.get("combined") or source.get("carried"):
        return None
    from workspace_expansion_ladder import _ts
    seen = _ts(source["checked_at"])
    if not 0 <= now - seen < 300:
        return None
    if receipt.get("state") != "read" or _ts(receipt["at"]) != seen:
        return "unread"
    if doc.get("omitted_offers") or (doc.get("invalid_rows") or {}).get("offers"):
        return "incomplete"
    selection = doc.get("pp_ladder") or {}
    state = selection.get("state")
    if state == "unmatched" or not state or _ts(selection["at"]) != seen:
        return "unmatched"
    if state == "limited":
        return "limited"
    if state == "empty":
        return "ok"
    counts = selection.get("counts") or {}
    if state != "read" or any(type(counts.get(k)) is not int or counts[k] < 0
                              for k in ("linked_groups", "extra_groups", "more_groups")):
        return "unread"
    # Verify transport against the selected groups before removing locked
    # events. Search counts come from the existing single decompression.
    for channel in ("linked", "extra"):
        rows = selection.get(channel) or []
        if (len(rows) != counts[channel+"_groups"] or
                sum(len(r[-1]) for r in rows) != counts.get(channel+"_prices")):
            return "incomplete"
    if pages and (pages.get("source_groups") != counts["more_groups"] or
                  pages.get("source_prices") != counts.get("more_prices")):
        return "incomplete"
    # Exact eligibility may narrow between capture and render. A whole
    # category absent needs investigation, not automatic re-admission.
    if views and ((counts["extra_groups"] and not extras) or
                  (counts["more_groups"] and not (pages or {}).get("all"))):
        return "review"
    if counts["linked_groups"] and not any(v.get("ladder") for v in index.values()):
        return "review"
    return "ok"


def alternates(gap, prev, doc, now, index, extras, pages, views):
    """Keep a short receipt when an alternate-line issue begins and ends
    entirely between scheduled checks. Only a matched new read clears it."""
    if os.getenv("SCOUT_PUBLICATION_WATCH", "1") == "0":
        return
    prior = (prev or {}).get("publication_watch") or {}
    try:
        state = _alternates(doc, now, index, extras, pages, views)
    except Exception:
        state = "unread"
    old = prior.get("alt_open")
    closed = list(prior.get("alt_closed") or [])
    if state == "ok":
        if old and old[0] < now:
            closed.append((old[0], now, old[1]))
        elif old:
            gap["alt_open"] = old
    elif state:
        gap["alt_open"] = (old[0] if old else now, state)
    elif old and 0 <= now - old[0] < DAY:
        gap["alt_open"] = old
    closed = [row for row in closed if 0 <= now-row[0] < DAY]
    if closed:
        gap["alt_closed"] = closed[-LIMIT:]


def _losses(state):
    """Only aggregate the missing bits of this exact, successful publication."""
    waiting = state.get("waiting")
    if not waiting or state.get("unread"):
        return {}
    samples = state.get("samples") or {}
    history = forecast = both = sample_left = 0
    for key, needed in waiting.items():
        received = samples.get(key)
        if type(received) is not int or type(needed) is not int:
            return {}
        # A partial recovery keeps the original requirements in waiting.
        # Count only what the most recent refresh has yet to restore.
        missing = needed & ~received
        if not 1 <= missing <= 7:
            return {}
        if missing & 5:
            if missing & 2:
                both += 1
            else:
                history += 1
            if received & 1:
                sample_left += 1
        else:
            forecast += 1
    # The first three counts partition active. The final count is a subset
    # whose player-only logs still exist after losing full matchup evidence.
    report = {"losses": {"history_only": history, "dated_forecast_only": forecast,
                         "both": both, "retained_player_sample": sample_left}}
    if state.get("revised"):
        report["revised_at_loss"] = len(state["revised"])
    return report


def summary(snap):
    state = snap.get("publication_watch") or {}
    if not (state.get("closed") or state.get("waiting") or state.get("unread")
            or state.get("alt_open") or state.get("alt_closed") or state.get("unavailable_exchange")):
        return {}
    # Major sports supply an ISO build timestamp. A retained board may
    # refresh its local cache time without publishing a new source result.
    at = snap.get("built_at") or snap.get("at")
    if isinstance(at, str):
        try:
            dt = datetime.fromisoformat(at.replace("Z", "+00:00"))
            at = dt.timestamp() if dt.tzinfo is not None else None
        except (OSError, ValueError, OverflowError):
            at = None
    return {**{k:state[k] for k in ("alt_open", "alt_closed", "unavailable_exchange") if state.get(k)},
            **_losses(state), **({"lost_lines": state["lost_lines"]} if state.get("lost_lines") else {}),
            "active": len(state.get("waiting") or {}),
            "since": state.get("start"), "at": at,
            "retired": state.get("retired", 0), "closed": state.get("closed") or [],
            "unread": bool(state.get("unread"))}


def _time(t, now):
    return type(t) in (int, float) and 0 < t <= now


def judge(sport, report, mem, now, level, note, pending, clear_s, *, read_until=None):
    """Closed episodes require verified recovery across fresh looks before
    using the existing daily coverage digest. Retirement is not recovery."""
    signal = (report or {}).get("publication") or {}
    rid = "coverage_" + sport
    if (not signal or signal.get("unread") or signal.get("active") or
            pending or level not in ("good", "look")):
        mem.get("publication_clear", {}).pop(rid, None)
    if not signal:
        return level, note, pending
    if signal.get("unread"):
        return "wrong", note + ". The publication check failed", True
    unavailable = signal.get("unavailable_exchange")
    if type(unavailable) is int and unavailable > 0:
        note += f". Exchange offers with both sides unavailable {unavailable}"
    # A loss observed during the local scan can begin after its start.
    # Do not use this later clock to confirm a recovery or extend a timer.
    observed = read_until if type(read_until) in (int, float) and now <= read_until < float("inf") else now
    if signal.get("alt_open"):
        mem.get("publication_clear", {}).pop(rid, None)
        first_alt, why = signal["alt_open"]
        action = {"unmatched":"do not match this refresh", "unread":"could not be read",
                  "limited":"exceeded the response limit", "incomplete":"have incomplete source rows",
                  "review":"need an eligibility check"}.get(why, "need verification")
        note += ". PrizePicks alternate lines " + action
        level = "wrong" if level == "wrong" or not _time(first_alt, observed) or now-first_alt >= 60 else "look"
        pending = True
    n, first = signal.get("active"), signal.get("since")
    if n and (type(n) is not int or n < 0 or not _time(first, observed)):
        return "wrong", note + ". The publication check is incomplete", True
    if n:
        state = "wrong" if level == "wrong" or now - first >= 60 else "look"
        revised = signal.get("revised_at_loss")
        if type(revised) is int and 0 < revised <= n:
            note += (f". Player data missing on {n} offers at the same line"
                     f". The quote changed on {revised} when the data dropped")
        else:
            note += f". Player data missing on {n} unchanged offers"
        # Only display a complete partition of this publication's open gaps.
        # A retained player sample is a subset, never a fourth loss.
        losses = signal.get("losses")
        if isinstance(losses, dict):
            counts = [losses.get(k) for k in ("history_only", "dated_forecast_only", "both")]
            if all(type(x) is int and x >= 0 for x in counts) and sum(counts) == n:
                labels = ("History only", "Forecast only", "History and forecast")
                note += "".join(f". {label} {x}" for label, x in zip(labels, counts) if x)
        return state, note, True
    episodes = []
    for begin, stop, count, gone in (signal.get("closed") or [])[-LIMIT:]:
        if not (_time(begin, now) and _time(stop, now) and now - DAY < begin < stop):
            continue
        if type(count) is not int or type(gone) is not int or not 0 <= gone <= count or count == 0:
            continue
        episodes.append((begin, stop, count, gone))
    for begin, stop, _ in (signal.get("alt_closed") or [])[-LIMIT:]:
        if _time(begin, now) and _time(stop, now) and now - DAY < begin < stop:
            episodes.append((begin, stop, None, 0))
    if not episodes:
        return level, note, pending
    episodes.sort(key=lambda row:row[1])
    begin, stop, count, gone = episodes[-1]
    extra = f". Recent publication gaps {len(episodes)}"
    extra += f". Last affected {count} offers" if count else ". Last involved PrizePicks alternate lines"
    if gone:
        extra += f", {gone} left before recheck"
    if pending or level not in ("good", "look"):
        return level, note + extra, pending
    ready = mem.setdefault("publication_clear", {})
    at = signal.get("at")
    if not _time(at, now) or not stop <= now:
        ready.pop(rid, None)
        return level, note + extra, pending
    last = ready.get(rid)
    if not (isinstance(last, list) and len(last) == 3 and last[0] == stop and
            _time(last[1], now) and _time(last[2], now)):
        ready[rid] = [stop, now, at]
    elif now - last[1] >= clear_s and at > last[2]:
        # Coalesce nearby outages. Use the time of confirmed recovery,
        # never the time a single fresh price was first observed.
        saved = mem.setdefault("coverage_recovered", {})
        pairs = saved.get(rid) or []
        end = max((pair[1] for pair in pairs if isinstance(pair, list) and len(pair) == 2
                   and _time(pair[1], now)), default=0)
        starts = [b for b, _, c, left in episodes if b > end and not left]
        if starts:
            saved[rid] = [*pairs, [min(starts), now]][-LIMIT:]
    return "look", note + extra, pending
