"""The books job (FanDuel / BetRivers own feeds, OddsPapi when enabled, health probes of refusing books), run by the
sports scheduler's light "books" job (python -m sports.worker books, every minute on a game day; pending() decides in
books.db alone whether anything is due) - or, with SPORTS_BOOKS_JOB=0, inside the canonical ingest cycle (source
"books"). Not a scheduler of its own. Every successful game read
is stored here (immutable quote history, books.db) AND handed to the sink, which writes the same quotes to the sc-1
store the UI and the model read (books/bridge.py). The Odds API is not polled here: the canonical Odds API path is
sports/books/sources.oddsapi_ingest (credit ledger, resolved events and players).

    python -m sports.worker books nba nfl         the scheduled books job (scheduler "books")
    python -m sports.books.worker                 manual: ONE pass (books + game data), then exit
    python -m sports.books.worker --leagues nba   limit leagues

Each pass, under an expiring lease (a second worker finds the lease taken and does nothing - no overlapping jobs):
  1. per provider: skip when not configured (e.g. no ODDS_API_KEY) or cooling down after errors;
  2. refresh its NBA / NFL game list at most every EVENTS_EVERY_MIN and map games to ESPN ids (events.py);
  3. fetch each game whose schedule says it is due (schedule.py ladders: soon games often, distant games rarely,
     started games never), all of a game's markets batched in one call where the provider allows it;
  4. store offers (store.save_offers: immutable quote rows on change, last-seen time on every observation, removals
     only after a complete read) and set the game's next due time.
A metered per-game "feed" provider (none registered now: The Odds API moved to sources.oddsapi_ingest) would get its
ladder from the plan (plan.py), every call checked against the daily allowance and the reserve. OddsPapi reads a whole
league per request through its own account-wide quota guard (_league_reads). Errors back off per provider
(60 s doubling to 30 min; a refusal - 401 / 403 - waits 6 h). Polite pacing per host is in net.py. Member requests and
the Grader board only ever read storage.
"""
import argparse
import os
import socket
import sys
from datetime import datetime, timedelta, timezone

from .. import config, net
from . import events as canon
from . import plan, providers, schedule, store
from .base import Event, FetchResult
from .store import dt, iso

HOLDER = f"{socket.gethostname()}:{os.getpid()}"
# arbfresh-1130: 5 min (was 15). The scheduler kills the books job over its memory cap with SIGKILL, so its `finally`
# never released the lease and every later run found it "busy" until it expired: with the renewal stuck at the pass
# start (bug below) that was 15 min of no book reads after each kill (live: FanDuel / BetRivers 18 min old, the
# arbitrage page empty). Now a dead holder on this host is taken over at once (store.take_lease), the lease is renewed
# with the real clock before every game / league batch, and a holder on another host (a deploy) blocks at most 5 min.
# The longest step between renewals is one game read (FanDuel: 5 tabs x 30 s timeout) plus its sink.
LEASE_TTL_S = 5 * 60
BLOCKED_COOLDOWN_H = 6
MAX_BACKOFF_S = 30 * 60
LEAGUES = ("nba", "nfl")


# a direct (credit-free) book game read that came back with NO props is re-read after this many minutes instead of the
# ladder's next rung when that is longer (72-168 h out = every 12 h; 24-72 h was every 3 h until the 2026-11-06 site audit
# N1 made it 8 min): props show up within ~30 min of being posted (owner audit bug 4)
NOT_POSTED_RECHECK_MIN = float(os.environ.get("SPORTS_BOOKS_NOT_POSTED_RECHECK_MIN", "30"))

def _now():
    return datetime.now(timezone.utc)


class _Lease:
    """The pass's lease: renew() before each game / league batch with the REAL clock (a fixed test / replay clock is
    kept) - the former renewal used the pass start, so a live pass's lease always ran out 15 min after it began. A
    renewal never takes a lease another worker holds: when one has it (ours expired and was taken) the pass stops."""

    def __init__(self, db, fixed, now):
        self.db, self.fixed, self.now, self.lost = db, fixed, now, False

    def renew(self):
        if not self.lost:
            t = self.now if self.fixed else _now()
            self.lost = not store.take_lease(self.db, HOLDER, LEASE_TTL_S, now=t, take_dead=False)
        return not self.lost


# Collection priority (arbfresh-1130, owner: "make eligible prices refresh reliably"). Only FanDuel x BetRivers can form
# an arbitrage pair for US members (gradecore/book_rules.py families + same_bet_at_line; workspace_markets.NOT_FOR_US =
# unibet_au, pointsbet_au), so they are read first, game by game back to back (their two legs close in age); then
# Bovada / OddsPapi; the AU books last. Inside a tier the oldest attempted source still goes first (61d8ccb9: an
# interrupted large batch cannot always lead). No ladder or request count changes: the same games are read, sooner.
PRIORITY = {"fanduel": 0, "betrivers": 0, "bovada": 1, "oddspapi": 1, "hardrockbet": 1, "unibet_au": 2,
            "pointsbet_au": 2}
PAIR_TIER = 0                                           # sports.worker.cmd_books: this tier of every league first,
OTHER_TIERS = tuple(sorted({*PRIORITY.values(), 1} - {PAIR_TIER}))     # then these (1 = any unlisted provider)


def _tier(name):
    if name == "hardrockbet" and os.environ.get("SPORTS_HARDROCK_RELAY") == "1":
        return -1                 # local spool first; never wait behind slow external feeds
    return PRIORITY.get(name, 1)


def _ok_at(db, name, league, seen, now):
    """Per book and league: the observation time of its last successful read (ops: admin feeds.books_worker)."""
    store.set_setting(db, f"ok_at:{name}:{league}", iso(seen), now=now)


def _cooldown(failures, blocked, now, not_before=None):
    """Next attempt: 6 h after a refusal, else 60 s doubling to 30 min - and never before the provider's own
    Retry-After time (not_before), however long it is."""
    if blocked:
        until = now + timedelta(hours=BLOCKED_COOLDOWN_H)
    else:
        until = now + timedelta(seconds=min(MAX_BACKOFF_S, 60 * 2 ** max(0, failures)))
    nb = dt(not_before) if not_before else None
    return max(until, nb) if nb else until


def _prepare(sink, lg, prepared):
    """arbfresh-1130 review: the sink's preflight (bridge.sink's prepare: builds the canonical resolver - ESPN events /
    rosters) BEFORE the league's first provider read, once per league and pass (`prepared`: league -> None or the
    error). A failure skips that league's book reads for the pass - no request is sent, as when the resolver was built
    before the pass (main) - instead of a read whose sink then failed before the game's next due time was written (the
    same game was re-read on every run while ESPN was down). Not a provider failure: no backoff is noted. -> ok."""
    key = lg["key"]
    if key not in prepared:
        prepared[key] = None
        prep = getattr(sink, "prepare", None) if sink is not None else None
        if prep is not None:
            try:
                prep(lg)
            except Exception as e:                      # noqa: BLE001 - reported in the summary, the league is skipped
                prepared[key] = f"{type(e).__name__}: {str(e)[:200]}"
    return prepared[key] is None


def _guarded(call, *args):
    """One provider call -> its FetchResult; an unexpected exception (a non-JSON 200, a parse error) becomes a recorded
    failure (error set, so the fetch row is finished and the provider backs off) instead of aborting the whole pass
    and every later provider (bug sweep 2026-11-06 #37)."""
    try:
        return call(*args)
    except Exception as e:                              # noqa: BLE001 - recorded as the provider's failure
        return FetchResult(error=f"{type(e).__name__}: {str(e)[:200]}")


def load_holds(db, now):
    """Retry-After holds saved by an earlier pass (or process) -> net.hold, so no request goes out before them."""
    # the pattern is a PARAMETER: a literal '%' with a params tuple breaks psycopg2 on the Postgres backend (bug #39)
    for r in db.all("SELECT key, value FROM sports_book_settings WHERE key LIKE ?", ("hold:%",)):
        t = dt(r["value"])
        if t and t > now:
            net.hold(r["key"][len("hold:"):], t.timestamp())


def save_holds(db, now):
    for host, until in net.holds().items():
        store.set_setting(db, f"hold:{host}", datetime.fromtimestamp(until, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"), now=now)


def _seen_at(now, fixed):
    """Observation time of a response = when it was READ (LINE_CORRECTNESS.md R8), not the pass start; a caller's
    fixed clock (tests, replays) is kept."""
    return now if fixed else _now()


def _league_batches(prov, db, lg, now):
    """Stream event batches when supported; exceptions still become ordinary provider backoff."""
    if not hasattr(prov, "read_batches"):
        yield _guarded(prov.read, db, lg, now)
        return
    try:
        yield from prov.read_batches(db, lg, now)
    except Exception as e:
        yield FetchResult(error=f"{type(e).__name__}: {str(e)[:200]}")


def _league_reads(db, name, prov, leagues, now, info, sink=None, fixed=True, lease=None, prepared=None):
    """Providers that read a whole league per request (OddsPapi): due per league, every read through the provider's
    own quota guard; a budget refusal is not a failure (no backoff), it just waits for the next due time."""
    from datetime import timedelta as _td
    with_games = [k for k in leagues if k in prov.leagues]
    for key in with_games:
        lg = config.league(key)
        nd = store.due(db, name, key, "league")
        if nd and dt(nd) > now:
            continue
        if not _prepare(sink, lg, {} if prepared is None else prepared):
            continue                                    # the canonical resolver failed: no read of this league
        for res in _league_batches(prov, db, lg, now):
            if lease is not None and not lease.renew():
                return                                  # another worker holds the lease now: stop, write nothing
            fid = store.start_fetch(db, name, key, "league", now=now)
            if res.budget_denied:
                store.finish_fetch(db, fid, res, now=now)
                info.setdefault("budget", {})[key] = res.budget_denied
                store.set_due(db, name, key, "league", now + _td(minutes=60))
                break
            if res.error is not None:
                store.finish_fetch(db, fid, res, now=now)
                fails = store.provider_state(db, name)["failures"]
                until = _cooldown(fails, res.blocked, now, res.not_before)
                store.note_result(db, name, res, now=now, cooldown_until=iso(until))
                info["error"], info["cooling_down_until"] = res.error, iso(until)
                return
            seen = dt(res.observed_at) if res.observed_at else _seen_at(now, fixed)
            if seen is None or seen > _seen_at(now, fixed) + _td(seconds=30):
                raise ValueError("invalid provider observation time")
            keys = canon.keys_for(lg, name, res.events, now=now) if res.events else {}
            store.record_events(db, name, key, res.events, keys, now=seen)
            by_ev = {}
            for o in res.offers:
                by_ev.setdefault(o["provider_event_id"], []).append(o)
            new = removed = 0
            for ev in res.events:
                n, r = store.save_offers(db, fid, name, key, ev.provider_event_id, keys.get(ev.provider_event_id),
                                         by_ev.get(ev.provider_event_id, []), True, now=seen)
                new, removed = new + n, removed + r
                if sink is not None:
                    sink(name, lg, keys.get(ev.provider_event_id), by_ev.get(ev.provider_event_id, []), True, iso(seen))
            store.finish_fetch(db, fid, res, len(res.offers), new, removed, now=now)
            store.note_result(db, name, res, now=now)
            _ok_at(db, name, key, seen, now)
            info["fetched"] += 1
            info["offers"] += len(res.offers)
            info["new_quotes"] += new
            info["removed"] += removed
            if res.unmapped:
                warnings = info.setdefault("unmapped_markets", {}).setdefault(key, [])
                warnings.extend(res.unmapped[:max(0, 20 - len(warnings))])
        else:
            store.set_due(db, name, key, "league", now + _td(minutes=prov.interval_min(db, len(with_games), now)))


def _games(db, prov, lg, now):
    """The provider's upcoming games: re-listed when the list is older than EVENTS_EVERY_MIN, else from storage."""
    key = f"events_at:{prov.name}:{lg['key']}"
    last = store.setting(db, key)
    if not last or dt(last) < now - timedelta(minutes=schedule.EVENTS_EVERY_MIN):
        fid = store.start_fetch(db, prov.name, lg["key"], "events", now=now)
        res = _guarded(prov.events, lg)
        keys = canon.keys_for(lg, prov.name, res.events) if res.events else {}
        if res.error is None:
            store.record_events(db, prov.name, lg["key"], res.events, keys, now=now)
            store.set_setting(db, key, iso(now), now=now)
        store.finish_fetch(db, fid, res, n_offers=len(res.events), now=now)
        if res.error is not None:
            return None, res
    rows = db.all("SELECT * FROM sports_book_events WHERE provider = ? AND league = ? AND start > ? ORDER BY start",
                  (prov.name, lg["key"], iso(now)))
    return [(Event(r["provider_event_id"], r["league"], r["name"], r["home"], r["away"], r["start"]), r["event_key"])
            for r in rows], None


def _feed_ladder(db, now):
    """The Odds API ladder for today (re-planned once a day from the real schedule)."""
    day = now.strftime("%Y-%m-%d")
    if store.setting(db, "odds_api_ladder_day") != day:
        try:
            ladder = plan.choose_ladder(plan.estimate(plan.games(LEAGUES, now), now))
        except Exception:
            ladder = "minimal"
        store.set_setting(db, "odds_api_ladder", ladder or "none", now=now)
        store.set_setting(db, "odds_api_ladder_day", day, now=now)
    v = store.setting(db, "odds_api_ladder", "minimal")
    return None if v == "none" else v


def _spent_today(db, provider, now):
    r = db.one("SELECT COALESCE(SUM(credits_used), 0) AS n FROM sports_book_fetches WHERE provider = ? AND "
               "started_at >= ?", (provider, now.strftime("%Y-%m-%dT00:00:00Z")))
    return int(r["n"] or 0)


def _budget_ok(db, prov, lg, now):
    """Odds API only: would one more game call stay inside today's allowance and above the reserve?"""
    from .theoddsapi import credits_per_event
    cost = credits_per_event(lg)
    if _spent_today(db, prov.name, now) + cost > plan.daily_allowance():
        return False, "daily credit allowance reached"
    left = store.provider_state(db, prov.name)["credits_remaining"]
    if left is not None and left - cost < plan.reserve():
        return False, f"credits remaining {left} at the reserve"
    return True, ""


def _probe_blocked(db, now):
    out = {}
    for book in providers.BLOCKED:
        name = f"direct:{book}"
        last = store.setting(db, f"probe_at:{book}")
        if last and dt(last) > now - timedelta(hours=providers.PROBE_EVERY_H):
            continue
        fid = store.start_fetch(db, name, None, "probe", now=now)
        res = providers.probe(book)
        store.finish_fetch(db, fid, res, now=now)
        store.note_result(db, name, res, now=now)
        store.set_setting(db, f"probe_at:{book}", iso(now), now=now)
        out[book] = "blocked" if res.blocked else ("ok" if res.error is None else res.error)
    return out


def is_due(next_due_at, ladder, start, now):
    """Is a game due on `ladder` at `now`? Never read, or its stored due time has passed - or that due time lies
    further ahead than the game's CURRENT rung allows. A due time is written with the rung in force at the read
    (next_due), so one set under a longer rung - the old "full" ladder before a deploy (2026-11-06: games 1-4 h out held
    to a 30-min due time while the direct ladder says 3-5 min), SPORTS_BOOKS_LADDER changed, or a game crossing into a
    shorter rung (8 h -> 2 h) - would otherwise keep the game back for up to that whole longer interval."""
    every = schedule.interval_min(ladder, start, now)
    if every is None:
        return False
    if not next_due_at:
        return True
    nd = dt(next_due_at)
    return nd <= now or nd - now > timedelta(minutes=every)


def pending(db, leagues=LEAGUES, now=None, provs=None, probe=True):
    """Would run_once send any request now? A cheap books.db-only check (no request, no canonical read, no lease) so
    the books job (sports.worker books, every minute on a game day) exits at once between due times. True when a
    configured provider that is not cooling down has a game list older than EVENTS_EVERY_MIN, a game inside its
    ladder that is due or never read, a league read due (OddsPapi), a metered feed (always re-checked by run_once), or
    a blocked-book probe due."""
    now = now or _now()
    for name, prov in (providers.PROVIDERS if provs is None else provs).items():
        if not prov.configured()[0]:
            continue
        st = store.provider_state(db, name)
        if st["cooldown_until"] and dt(st["cooldown_until"]) > now:
            continue
        mine = [k for k in leagues if k in prov.leagues]
        if not mine:
            continue
        if prov.kind == "feed":
            return True
        if prov.kind == "feed_league":
            if any(not store.due(db, name, k, "league") or dt(store.due(db, name, k, "league")) <= now for k in mine):
                return True
            continue
        ladder = schedule.direct_ladder()
        for key in mine:
            last = store.setting(db, f"events_at:{name}:{key}")
            if not last or dt(last) < now - timedelta(minutes=schedule.EVENTS_EVERY_MIN):
                return True
            for r in db.all("SELECT e.start, s.next_due_at FROM sports_book_events e LEFT JOIN sports_book_schedule s "
                            "ON s.provider = e.provider AND s.league = e.league AND s.provider_event_id = "
                            "e.provider_event_id WHERE e.provider = ? AND e.league = ? AND e.start > ?",
                            (name, key, iso(now))):
                if is_due(r["next_due_at"], ladder, r["start"], now):
                    return True
    if probe:
        for book in providers.BLOCKED:
            last = store.setting(db, f"probe_at:{book}")
            if not last or dt(last) <= now - timedelta(hours=providers.PROBE_EVERY_H):
                return True
    return False


def _collection_order(db, provs):
    """Priority tier first (PRIORITY: the pair-eligible US books, then Bovada / OddsPapi, then the AU books), then the
    oldest attempted source first inside a tier - interrupted large batches cannot always lead.

    Fetch starts are committed before network/save work. Unlike last_ok_at this
    also rotates a source whose first batch was interrupted before completion.
    Existing due times, cooldowns and credit guards still decide whether to read.
    """
    def attempted(item):
        row = db.one("SELECT started_at FROM sports_book_fetches WHERE provider = ? ORDER BY id DESC LIMIT 1",
                     (item[0],))
        return row["started_at"] if row else ""
    return sorted(provs.items(), key=lambda item: (_tier(item[0]), attempted(item)))


def _due_work(db, group, key, lg, now, failed):
    """The games due now of each provider in `group` for one league, interleaved game by game: sorted by (start, ESPN
    event, tier order), so FanDuel's and BetRivers' reads of the same game run back to back. A provider whose game list
    fails is put in `failed` (its backoff is noted by the caller, as before)."""
    work = []
    for rank, (name, prov, ladder, info) in enumerate(group):
        if name in failed or key not in prov.leagues:
            continue
        games, err = _games(db, prov, lg, now)
        if err is not None:
            failed[name] = err
            continue
        for ev, event_key in games:
            if schedule.interval_min(ladder, ev.start, now) is None:
                continue
            if not is_due(store.due(db, name, key, ev.provider_event_id), ladder, ev.start, now):
                continue
            game = event_key if event_key and event_key.startswith("espn:") else f"~{name}:{ev.provider_event_id}"
            work.append(((ev.start, game, rank), name, prov, ladder, info, ev, event_key))
    work.sort(key=lambda w: w[0])
    return work


def _direct_reads(db, group, leagues, now, sink, fixed, lease, prepared=None):
    """Per-game providers ("direct" book feeds, metered "feed") of one priority tier: every due game read once, the
    tier's providers interleaved per game (_due_work). Same ladder, budget guard, failure / backoff and stored rows as
    the former provider-by-provider loop; only the order changes. -> {provider: failed FetchResult}."""
    failed = {}
    prepared = {} if prepared is None else prepared
    for key in leagues:
        lg = config.league(key)
        stopped = set()                                 # a metered feed that hit its credit guard (this league)
        for _k, name, prov, ladder, info, ev, event_key in _due_work(db, group, key, lg, now, failed):
            if name in failed or name in stopped:
                continue
            if not _prepare(sink, lg, prepared):
                break                                   # the canonical resolver failed: no read of this league
            if prov.kind == "feed":
                ok, why = _budget_ok(db, prov, lg, now)
                if not ok:
                    info["budget"] = why
                    stopped.add(name)
                    continue
            if not lease.renew():
                return failed
            fid = store.start_fetch(db, name, key, "props", ev.provider_event_id, event_key, now=now)
            res = _guarded(prov.props, lg, ev)
            seen = _seen_at(now, fixed)
            complete = res.error is None
            new, removed = store.save_offers(db, fid, name, key, ev.provider_event_id, event_key, res.offers,
                                             complete, now=seen)
            store.finish_fetch(db, fid, res, len(res.offers), new, removed, now=now)
            info["fetched"] += 1
            info["offers"] += len(res.offers)
            info["new_quotes"] += new
            info["removed"] += removed
            if not complete:
                failed[name] = res                              # a failure is noted once, by the caller
                continue
            store.note_result(db, name, res, now=now)
            nd = schedule.next_due(ladder, ev.start, now)
            if not res.offers and prov.kind != "feed":          # props not posted yet (night before): a free
                nd = min(nd, now + timedelta(minutes=NOT_POSTED_RECHECK_MIN))  # feed is re-checked soon, not at a long rung
            # the next due time is written BEFORE the sink (arbfresh-1130 review): a sink that raised (canonical store
            # locked) left it unset, so the same game was read again on every run, above its ladder
            store.set_due(db, name, key, ev.provider_event_id, nd)
            if sink is not None:
                sink(name, lg, event_key, res.offers, True, iso(seen))
            _ok_at(db, name, key, seen, now)
    return failed


def run_once(db, leagues=LEAGUES, now=None, provs=None, probe=True, sink=None, tiers=None):
    """One pass. -> summary dict. Returns {"busy": holder} when another worker holds the lease. sink(provider, lg,
    event_key, offers, complete, observed_at) receives every successful game read - the canonical ingest
    (sports.worker) passes bridge.sink so the same fetch also lands in the sc-1 store; no second request is made.
    tiers: read only these PRIORITY tiers (None = all) - the books job reads the pair tier of EVERY league before the
    other tiers (sports.worker.cmd_books). A sink's prepare(lg) runs before a league's first read (_prepare)."""
    fixed = now is not None
    now = now or _now()
    if not store.take_lease(db, HOLDER, LEASE_TTL_S, now=now):
        return {"busy": True}
    summary = {"at": iso(now), "providers": {}}
    lease = _Lease(db, fixed, now)
    prepared = {}
    try:
        load_holds(db, now)                             # inside the try: the lease is released whatever happens
        ordered = _collection_order(db, providers.PROVIDERS if provs is None else provs)
        for tier in sorted(t for t in {_tier(name) for name, _ in ordered} if tiers is None or t in tiers):
            group = []
            for name, prov in ordered:
                if _tier(name) != tier:
                    continue
                info = summary["providers"].setdefault(name, {"fetched": 0, "offers": 0, "new_quotes": 0,
                                                              "removed": 0})
                ok, why = prov.configured()
                if not ok:
                    info["skipped"] = why
                    continue
                st = store.provider_state(db, name)
                if st["cooldown_until"] and dt(st["cooldown_until"]) > now:
                    info["cooling_down_until"] = st["cooldown_until"]
                    continue
                if prov.kind == "feed_league":
                    _league_reads(db, name, prov, leagues, now, info, sink, fixed, lease, prepared)
                    if lease.lost:
                        break
                    continue
                ladder = _feed_ladder(db, now) if prov.kind == "feed" else schedule.direct_ladder()
                if ladder is None:
                    info["skipped"] = "no refresh ladder fits the monthly credits"
                    continue
                info["ladder"] = ladder
                group.append((name, prov, ladder, info))
            if group and not lease.lost:
                for name, failed in _direct_reads(db, group, leagues, now, sink, fixed, lease, prepared).items():
                    info = summary["providers"][name]
                    fails = store.provider_state(db, name)["failures"]
                    until = _cooldown(fails, failed.blocked, now, failed.not_before)
                    store.note_result(db, name, failed, now=now, cooldown_until=iso(until))
                    info["error"] = failed.error
                    info["cooling_down_until"] = iso(until)
            if lease.lost:
                summary["lease_lost"] = True
                break
        if probe and not lease.lost:
            summary["probes"] = _probe_blocked(db, now)
        errs = {k: v for k, v in prepared.items() if v}
        if errs:
            summary["resolver_error"] = errs            # those leagues' book reads were skipped: no request sent
    finally:
        save_holds(db, now)
        store.release_lease(db, HOLDER)
    return summary


def verify(db, provider_names=None, leagues=LEAGUES, now=None):
    """Owner check: fetch the NEXT upcoming game of each league from each configured provider ONCE (ignoring the
    ladder, still under the lease and the Odds API reserve), store it, and return what came back per book / stat.
    The Odds API cost is at most markets x 1 region per game (11-12 credits)."""
    fixed = now is not None
    now = now or _now()
    if not store.take_lease(db, HOLDER, LEASE_TTL_S, now=now):
        return {"busy": True}
    out = {}
    lease = _Lease(db, fixed, now)
    try:
        for name in provider_names or list(providers.PROVIDERS):
            if not lease.renew():                       # arbfresh-1130: renewed per provider, never past another holder
                out["lease_lost"] = True
                break
            prov = providers.PROVIDERS[name]
            ok, why = prov.configured()
            if not ok:
                out[name] = {"skipped": why}
                continue
            if prov.kind == "feed_league":                       # one guarded read per league
                for key in [k for k in leagues if k in prov.leagues]:   # a league the provider never reads: no request
                    lg = config.league(key)
                    fid = store.start_fetch(db, name, key, "league", now=now)
                    res = prov.read(db, lg, now)
                    keys = canon.keys_for(lg, name, res.events, now=now) if res.events else {}
                    if res.error is None and not res.budget_denied:
                        store.record_events(db, name, key, res.events, keys, now=now)
                        for ev in res.events:
                            store.save_offers(db, fid, name, key, ev.provider_event_id, keys.get(ev.provider_event_id),
                                              [o for o in res.offers if o["provider_event_id"] == ev.provider_event_id],
                                              True, now=now)
                    store.finish_fetch(db, fid, res, len(res.offers), now=now)
                    books = {}
                    for o in res.offers:
                        books.setdefault(o["book"], set()).add(o["market"])
                    out[f"{name}:{key}"] = {"games": len(res.events), "offers": len(res.offers), "error": res.error,
                                            "budget": res.budget_denied, "requests_billed": res.credits_used,
                                            "mapped_to_espn": sum(1 for k in keys.values() if k.startswith("espn:")),
                                            "books": {b: sorted(m) for b, m in books.items()},
                                            "unmapped_markets": res.unmapped[:20]}
                continue
            for key in leagues:
                lg = config.league(key)
                games, err = _games(db, prov, lg, now)
                if err is not None:
                    out[f"{name}:{key}"] = {"error": err.error, "blocked": err.blocked}
                    continue
                mapped = [(e, k) for e, k in games if k and k.startswith("espn:")]
                if not mapped:
                    out[f"{name}:{key}"] = {"error": "no upcoming game mapped to ESPN"}
                    continue
                ev, event_key = mapped[0]
                if prov.kind == "feed":
                    left = store.provider_state(db, name)["credits_remaining"]
                    from .theoddsapi import credits_per_event
                    if left is not None and left - credits_per_event(lg) < 0:
                        out[f"{name}:{key}"] = {"error": f"only {left} credits left"}
                        continue
                fid = store.start_fetch(db, name, key, "props", ev.provider_event_id, event_key, now=now)
                res = prov.props(lg, ev)
                new, removed = store.save_offers(db, fid, name, key, ev.provider_event_id, event_key, res.offers,
                                                 res.error is None, now=now)
                store.finish_fetch(db, fid, res, len(res.offers), new, removed, now=now)
                store.note_result(db, name, res, now=now)
                books = {}
                for o in res.offers:
                    books.setdefault(o["book"], set()).add(o["market"])
                out[f"{name}:{key}"] = {"game": ev.name, "start": ev.start, "event_key": event_key,
                                        "offers": len(res.offers), "error": res.error,
                                        "credits_used": res.credits_used, "credits_remaining": res.credits_remaining,
                                        "books": {b: sorted(m) for b, m in books.items()}}
    finally:
        store.release_lease(db, HOLDER)
    return out


def error_view(last_ok_at, last_error, last_error_at):
    """audit-refresh-1210 (admin ops only): is a book's last recorded error still current? A successful read never
    clears last_error (store.note_result keeps it), so on its own it read as an ongoing outage while the book was
    reading fine. 'recovered' only when both times are known and the last good read is newer than the error
    (recovered_at = that read); 'ongoing' when the error is the newer one or no read ever succeeded; 'time_unknown'
    when the error carries no time; None when there is no error."""
    if not last_error:
        return {"error_state": None, "recovered_at": None}
    e, ok = dt(last_error_at), dt(last_ok_at)
    if e is None:
        return {"error_state": "time_unknown" if ok else "ongoing", "recovered_at": None}
    if ok is not None and ok > e:
        return {"error_state": "recovered", "recovered_at": last_ok_at}
    return {"error_state": "ongoing", "recovered_at": None}


def ops_state(db, now=None, job=None):
    """Admin / ops only (feeds.books_worker on /admin/ops; never a member page): is the books job reading? The lease
    (holder, expiry, whether its holder process is gone), per book its priority tier, last successful read per league,
    last attempt, cooldown and error, and - from the scheduler - the job's over-cap kills and last exit."""
    now = now or _now()
    out = {"lease_ttl_s": LEASE_TTL_S, "lease": None, "providers": {}}
    row = store.lease(db)
    if row:
        exp = dt(row["expires_at"])
        out["lease"] = {"holder": row["holder"], "expires_at": row["expires_at"],
                        "expires_in_s": round((exp - now).total_seconds()) if exp else None,
                        "holder_gone": store.holder_dead(row["holder"])}
    for name in providers.PROVIDERS:
        st = store.provider_state(db, name)
        last = db.one("SELECT started_at FROM sports_book_fetches WHERE provider = ? ORDER BY id DESC LIMIT 1", (name,))
        ok = {k: store.setting(db, f"ok_at:{name}:{k}") for k in LEAGUES}
        out["providers"][name] = {"tier": _tier(name), "last_ok_at": st["last_ok_at"],
                                  "last_ok_by_league": ok,
                                  "age_min_by_league": {k: (round((now - dt(v)).total_seconds() / 60, 1) if v else None)
                                                        for k, v in ok.items()},
                                  "last_attempt_at": last["started_at"] if last else None,
                                  "cooldown_until": st["cooldown_until"], "failures": st["failures"],
                                  "last_error": st["last_error"], "last_error_at": st.get("last_error_at"),
                                  **error_view(st["last_ok_at"], st["last_error"], st.get("last_error_at")),
                                  "blocked": bool(st["blocked"])}
    if job:
        out["job"] = {k: job.get(k) for k in ("cap_mb", "over_cap", "starts", "last_exit", "last_peak_rss_mb",
                                              "peak_rss_mb", "last_ok_at")}
    return out


def main(argv=None):
    """Manual, ONE pass only (books + game data). The scheduled collector is the canonical ingest loop
    (python -m sports.worker loop, the sports service's ingest-loop child), which calls run_once / collect.tick itself;
    a second forever-loop here would be a duplicate poller, so there is none."""
    p = argparse.ArgumentParser(prog="python -m sports.books.worker")
    p.add_argument("--once", action="store_true", help="kept for compatibility: a run is always one pass")
    p.add_argument("--leagues", default=",".join(LEAGUES))
    p.add_argument("--no-games", action="store_true", help="books only (skip the game-data job)")
    a = p.parse_args(argv)
    leagues = tuple(x.strip() for x in a.leagues.split(",") if x.strip())
    db = store.connect()
    try:
        print(run_once(db, leagues), flush=True)
    finally:
        db.close()
    if not a.no_games:
        from ..games import collect, store as gstore
        gdb = gstore.connect()
        try:
            print({"games": collect.tick(gdb, leagues)}, flush=True)
        finally:
            gdb.close()


if __name__ == "__main__":
    main(sys.argv[1:])
