"""Refresh known exchange events within the ordinary worker and request budgets.

An incremental read can never infer removals or advance an entire series.
The cache supplies exact event IDs only. Every actual price is read at the provider.
"""

import math
import os
import re
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta

from . import cache, kalshi, net
from . import kalshi_cycle as cycle
from . import kalshi_pace as pace


def enabled():
    return cycle.enabled() and os.getenv("SPORTS_KALSHI_WINDOW_1215", "1") == "1"


def _boot_retry(db, now, until):
    """A retry issued by cycle.finish, including its five-second margin after a long hold."""
    try:
        row = db.execute("SELECT finished,retry FROM prop_series_cycle "
                         "WHERE id=1 AND state='deferred' AND last_retry=finished").fetchone()
    except sqlite3.Error:
        return None  # No completed pass yet. The shared host and minute gates still apply.
    if row and all(type(v) in (int, float) and math.isfinite(v) for v in row):
        finished, retry = row
        if 0 < finished <= now < retry and finished + 360 <= retry <= max(finished + 360, until + 5):
            return retry
    return None


def waiting(job, now):
    """Skip admission while a peer's hold still forbids the very first read.

    No request, new reservation, counter, block on other jobs or lost retry.
    The transport still takes a slot and rechecks the shared gate at send time.
    """
    if not enabled():
        job.pop("hold_until", None)
        return False
    if job.get("hold_until", 0) > now:
        return True
    job.pop("hold_until", None)
    try:
        path = pace._path()
        if not path.is_file():
            return False
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.025)) as db:
            until = pace._until(db)
            if math.isfinite(until) and until > now:
                job["hold_until"] = until
                return True
            # The scheduler retries at startup even if its saved due time
            # is in the future. Before an earned one-shot, scheduled() would
            # instead select a full sweep. Independent readers pass no job.
            if job.get("starts") == 0 and pace.player_window():
                retry = _boot_retry(db, now, until)
                if retry is not None:
                    job["hold_until"] = retry
                    return True
            # Four requests in the current minute can themselves block the
            # entire sweep. Read but never mutate this budget from the scheduler.
            if os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") == "1":
                last, streak = db.execute("SELECT last_limit,streak FROM kalshi_gate WHERE id=1").fetchone()
                if pace.recovering(db, now, last, streak):
                    n, first = db.execute(
                        "SELECT COUNT(*),MIN(at) FROM kalshi_recent WHERE at>?", (now - 60,)
                    ).fetchone()
                    if n >= 4 and math.isfinite(first) and first <= now:
                        job["hold_until"] = first + 60
                        return True
    except (OSError, ValueError, TypeError, sqlite3.Error):
        pass  # No hint. The mandatory transport gate decides.
    return False


def targets(league, now):
    if not enabled() or league not in ("nba", "nfl"):
        return {}
    stamp = cycle.last_cycle()
    when = stamp.get("next_retry", 0)
    if stamp.get("state") != "deferred" or not 0 < when <= now < when + 1800:
        return {}
    return listed(league, now)


def listed(league, now, resolver=None, *, matchups=None):
    """One upcoming event per series before a second. Resolved schedules outrank the ticker date."""
    from . import identity
    from .contracts import parse_utc
    if league not in ("nba", "nfl"):
        return {}
    # Never reuse quote data or estimate open status from the cache. The
    # previous local evening is eligible around UTC midnight.
    floor = (datetime.fromtimestamp(now, UTC) - timedelta(hours=8)).date().isoformat()
    items = []
    for series in kalshi.SERIES[league]:
        rows = cache.get("kalshi:events", series, 86400)
        if not isinstance(rows, list):
            continue
        tickers = set()
        titles = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("series_ticker") != series:
                continue
            key = row.get("event_ticker")
            if not isinstance(key, str) or not re.fullmatch(series + r"-[A-Z0-9]{7,64}", key):
                continue
            day = kalshi.event_date(key)
            if not day or day < floor:
                continue
            if resolver is not None:
                try:
                    away, home = identity.parse_game(row.get("sub_title"))
                    eid, _ = resolver.event(day, away, home)
                    game = resolver.index.events.get(eid)
                    if game is None or game.status != "scheduled":
                        continue
                    start = parse_utc(game.start_utc).timestamp()
                    if start <= now:
                        continue
                except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                    continue
            else:
                start = day
                if matchups is not None:
                    title = row.get("sub_title")
                    if not isinstance(title, str) or len(title) > 128 or titles.setdefault(key, title) != title:
                        titles[key] = None  # conflicting hints cannot justify a change
            tickers.add((start, key))
        # One upcoming event from every series before a second from any.
        ordered = sorted(tickers)
        items.extend((rank, day, ticker, series) for rank, (day, ticker) in enumerate(ordered))
        if matchups is not None and len(ordered) > 1:
            matchups[series] = [(key, titles[key]) for _, key in ordered[:20] if titles.get(key)]
    return {ticker: series for _, _, ticker, series in sorted(items)[:20]}


def _retry_deadline(checked, when):
    deadline = when + 1800
    if pace.resume_enabled():
        deadline = max(deadline, checked + 3600)
    return deadline


def pending_retry_deadline(checked, when):
    """Boot priority only for this exact ordinary one-shot, never a long provider hold."""
    if not pace.player_window() or when != checked + 360:
        return None
    issued = cycle._read("SELECT finished,retry FROM prop_series_cycle "
                         "WHERE id=1 AND state='deferred' AND last_retry=finished", [])
    return _retry_deadline(checked, when) if issued == [(checked, when)] else None


def scheduled(leagues, now):
    """A *replacement* for one discovery request after an interrupted pass. No additional retry or poll.
    After a completely held sweep, combine both leagues' existing one-shot recovery
    into a single read. Once the hourly retry credit is spent, use only the normal
    scheduled sweep, replacing one discovery request if both leagues have known events.
    A due one-shot with no usable targets must not fall back to normal discovery.
    """
    if not pace.player_window() or len(leagues) != 2 or set(leagues) != {"nba", "nfl"}:
        return None
    previous = cycle.last_cycle()
    state = previous.get("state")
    when = previous.get("next_retry", 0)
    # An already-earned retry can sit behind the archive or a model job for
    # 30+ minutes. Within the original hourly credit, use just the shared
    # single batch rather than falling through to 19 more discovery reads.
    deadline = _retry_deadline(previous.get("checked_at", when), when)
    recovery = state == "deferred" and 0 < when <= now < deadline
    elapsed = now - previous.get("checked_at", now)
    if state not in ("partial", "deferred") or when > now or not 0 <= elapsed <= 86400:
        return None
    # Hot runs can start every 600 s. A 900 s wait after every *attempt*
    # would never end. Reuse a normal slot early only if both leagues have
    # had no successful observation for 900 s and the shared hold has ended.
    if not recovery and elapsed < 900 and not all(stalled(lg, now) for lg in leagues):
        return None
    # A supplemental read does not turn the worker into a permanently partial poll. Return to all 20 series
    # as soon as the last run finished without hitting a limit.
    limits = cycle._read("SELECT last_limit FROM kalshi_gate WHERE id=1", [])
    if (not limits or type(limits[0][0]) not in (float, int)
            or not 0 < limits[0][0] <= now or limits[0][0] < previous["checked_at"] - 900):
        if recovery:
            return {"wanted": {}, "recovery_only": True, "blocked": True, "error": "missing recent limit"}
        return None
    first_series = None
    if state == "partial" and pace.resume_enabled():
        # Both leagues can be repriced by later game workers or by one
        # response in the previous short sweep. In the latter case the
        # identical persisted receive times precede the finish stamp. A
        # normal discovery turn moves that stamp out of the two-minute
        # window so one shared response can only yield the lead once.
        sports = cycle.summary().get("sports", {})
        completed = sports.get(leagues[0], {}).get("last_series_ok")
        prices = [sports.get(lg, {}).get("last_player_price") for lg in leagues]
        finished = previous["checked_at"]
        # MAX(complete) can be recent because one series succeeded while
        # the rest are still waiting. Preserve the existing retry, price
        # and pacing guards, and inspect only the next normal request.
        if (type(completed) in (int, float) and 0 < completed <= now
                and all(type(t) in (int, float) and 0 < t <= now and now - t < 7200 for t in prices)
                and (min(prices) > finished or (prices[0] == prices[1] and 0 <= finished - prices[0] <= 120))
                and (completed < now - 6 * 3600 or cycle.overdue_first(leagues[0], now))):
            return None
        first_series = cycle.peer_only_first(leagues[0], prices, finished, now)
    # Keep bounded matchup hints for both halves of the shared read, never
    # cached prices or markets. The leagues have disjoint series tickers.
    matchups = {}
    pools = [list(listed(lg, now, matchups=matchups if pace.resume_enabled() else None).items()) for lg in leagues]
    if not recovery and not all(pools):
        return None
    if not any(pools):
        return {"wanted": {}, "recovery_only": True, "blocked": True, "error": "no eligible player event IDs"}
    wanted = {}
    for i in range(20):
        for pool in pools:
            if i < len(pool) and len(wanted) < 20:
                k, series = pool[i]
                wanted[k] = series
    plan = {"wanted": wanted, "recovery_only": recovery, "matchups": matchups}
    if first_series:
        plan["first_series"] = first_series
    return plan


def _peer_schedule(con, league, now):
    """Recent local schedule for choosing IDs only. Never fetch data or resolve a price here."""
    from . import adapters, identity, store
    from .contracts import parse_utc

    # As in store._latest_rows, select the current revision before testing
    # freshness. Unchanged fixtures advance last_seen_at, not known_at.
    # No player, membership or price payloads. An incomplete read cannot
    # rule out a second matching game, so decline the whole hint on overflow.
    try:
        cutoff = datetime.fromtimestamp(now - 900, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = con.execute(
            f"SELECT r.payload, {store.SEEN_SQL} AS seen FROM (SELECT rid, MAX(revision) FROM records "
            f"WHERE league=? AND kind IN ('team','event') AND {store.CURRENT_SQL} "
            f"GROUP BY kind, source, source_key) z CROSS JOIN records r "
            f"WHERE r.rid=z.rid AND {store.SEEN_SQL}>=? LIMIT 129", (league, cutoff)).fetchall()
        if not rows or len(rows) > 128:
            return None
        teams, events = {}, []
        for row in rows:
            rec = store._rec(row)
            seen, known = parse_utc(row["seen"]), parse_utc(rec.known_at)
            if (rec.league != league or seen.tzinfo is None or known.tzinfo is None
                    or known > seen or not 0 <= now - seen.timestamp() <= 900):
                return None
            if (rec.KIND == "event" and rec.start_source == "espn"
                    and re.fullmatch(league + r":espn:[0-9]+", rec.event_id)):
                events.append(rec)
            elif rec.KIND == "team" and re.fullmatch(league + r":team:espn:[0-9]+", rec.team_id):
                abbr = rec.abbr.upper()
                if not abbr or abbr in teams:
                    return None
                teams[abbr] = {"abbr": abbr, "id": rec.team_id.split(":")[-1]}
        if teams and events:
            return adapters.Resolver(league, identity.Teams(league, teams.values()), events)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError, sqlite3.Error, zlib.error):
        pass  # Keep the original allocation if local schedule hints are unavailable.
    return None


def dispatch_tickers(plan, resolver, now, *, con=None):
    """Replace a proven started game with an upcoming game in that same series.

    Discovery uses ticker dates before the worker builds the schedule. A
    previous local evening or an early game can fill the entire shared
    request. The second resolver is built only after dispatch, so use
    current local ESPN evidence for that league if available. Never move
    a slot across series or leagues, or replace an unresolved matchup.
    """
    from . import identity
    from .contracts import parse_utc
    from .games.kalshi_lines import teams_of

    wanted, swaps = plan["wanted"], {}
    lead = getattr(resolver, "league", None)
    peer = {"nba": "nfl", "nfl": "nba"}.get(lead)
    schedules = dict.fromkeys(kalshi.SERIES.get(lead, {}), resolver)
    if con is not None and peer and any(
            code in kalshi.SERIES[peer]
            and any(k in wanted for k, _ in hints) and any(k not in wanted for k, _ in hints)
            for code, hints in plan.get("matchups", {}).items()):
        other = _peer_schedule(con, peer, now)
        if other is not None:
            schedules.update(dict.fromkeys(kalshi.SERIES[peer], other))
    for series, candidates in plan.get("matchups", {}).items():
        resolver = schedules.get(series)
        if resolver is None:
            continue
        league = resolver.league
        done, upcoming = [], []
        for key, title in candidates:
            day = kalshi.event_date(key)
            away, home = identity.parse_game(title)
            if not away or not home or teams_of(key) != away + home:
                continue
            try:
                eid, _ = resolver.event(day, away, home)
                game = resolver.index.events.get(eid)
                if (not game or game.league != league or game.start_source != "espn"
                        or game.away_team_id != resolver.teams.resolve(away, day)
                        or game.home_team_id != resolver.teams.resolve(home, day)):
                    continue
                at, known = parse_utc(game.start_utc), parse_utc(game.known_at)
                if at.tzinfo is None or known.tzinfo is None or known.timestamp() > now:
                    continue
                start = at.timestamp()
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if key in wanted and game.status in ("scheduled", "in_progress", "final") and start <= now:
                done.append(key)
            elif key not in wanted and game.status == "scheduled" and start > now:
                upcoming.append((start, key))
        swaps.update(zip(done, (key for _, key in sorted(upcoming))))
    return {swaps.get(key, key): series for key, series in wanted.items()} if swaps else wanted


def player_batch(wanted, *, game_tickers=()):
    """One bounded read. Never replace missing events, partial pages or failed reads with saved prices."""
    from .contracts import now_utc
    if not 1 <= len(wanted) <= 20:
        raise ValueError("outside player request budget")
    with pace.player_turn():
        events = fresh(wanted, game_tickers=game_tickers)
        return {"events": events, "received": now_utc()}


def resolved(read, lg, resolver, now):
    """Saved IDs are discovery hints, never prices. Require independent schedule and roster resolution."""
    from . import adapters, identity
    from .contracts import parse_utc
    from .games.kalshi_lines import teams_of
    batch = adapters.Batch()
    if resolver is None or resolver.league != lg["key"]:
        return batch
    received = read["received"]
    if not 0 <= now - parse_utc(received).timestamp() <= 900:
        return batch
    for series, market in kalshi.SERIES[lg["key"]].items():
        for ev in read["events"].get(series, ()):
            ticker = ev["event_ticker"]
            day = kalshi.event_date(ticker)
            away, home = identity.parse_game(ev.get("sub_title"))
            if not day or not away or not home or teams_of(ticker) != away + home:
                continue
            eid, _ = resolver.event(day, away, home)
            game = resolver.index.events.get(eid)
            if not game or game.status != "scheduled" or parse_utc(game.start_utc).timestamp() <= now:
                continue
            one = adapters.kalshi_offers([ev], lg, received, market, resolver)
            one.records[:] = [r for r in one.records if r.event_id == eid and r.player_id and r.team in (away, home)]
            batch.extend(one)
    return batch


def tradable(batch):
    return sum(r.availability == "open" and any(q.offered and q.ask and 0 < q.ask < 1 for q in r.sides)
               for r in batch.records)


def stalled(league, now):
    """Only a previous real sweep can qualify for sharing. A new or unreadable store keeps normal discovery."""
    if not pace.player_window() or league not in ("nba", "nfl") or waiting({}, now):
        return False
    sport = cycle.summary().get("sports", {}).get(league) or {}
    stamps = [sport.get("last_player_price") or 0, sport.get("last_series_ok") or 0]
    if not all(type(t) in (int, float) and math.isfinite(t) for t in stamps):
        return False
    latest = max(stamps)
    return bool(latest and 900 <= now - latest <= 86400)


def fresh(wanted, *, game_tickers=()):
    params = {"tickers": ",".join(wanted), "status": "open", "with_nested_markets": "true", "limit": 200}
    doc = net.get_json(kalshi.API + "/events", params=params, tries=1, timeout=15, max_bytes=8_000_000)
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("events"), list)
        or doc.get("cursor") not in ("", None)
    ):
        raise ValueError("incomplete exchange retry")
    by_series = defaultdict(list)
    seen = set()
    for ev in doc["events"]:
        key = ev.get("event_ticker") if isinstance(ev, dict) else None
        if (
            not isinstance(key, str)
            or key in seen
            or key not in wanted
            or ev.get("series_ticker") != wanted[key]
            or not isinstance(ev.get("markets"), list)
        ):
            raise ValueError("unexpected exchange event")
        seen.add(key)
        for market in ev["markets"]:
            tick = market.get("ticker") if isinstance(market, dict) else None
            if (
                not isinstance(tick, str)
                or tick in seen
                or not tick.startswith(key + "-")
                # Archived game series may omit the child event field. Still require a full exact ticker
                # prefix, verified game-store anchor and a separate ESPN matchup check before writing.
                or market.get("event_ticker", key if key in game_tickers else None) != key
            ):
                raise ValueError("unexpected exchange market")
            seen.add(tick)
        by_series[wanted[key]].append(ev)
    return by_series
