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
import threading
import time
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


# booksfix-1210 - the books job ran into the scheduler's 600 s timeout on every run (live Dec 10-11: every provider was
# still writing, but the whole pass took > 10 min, so the tail of the order - Bovada / Unibet NBA, then NFL - was cut by
# the kill every time, the lease was left to a dead holder and the scheduler's failure backoff added ~8 min before the
# next start). Now:
#   * RUN_BUDGET_S: one wall-clock budget for the whole job (sports.worker.cmd_books), split into shares per league x
#     tier and, inside a tier, per provider (FanDuel + BetRivers share one: they are read game by game together); an
#     unused share rolls forward. A provider / league whose share runs out stops at the next game boundary, is listed in
#     the summary ("skipped") and keeps its due games for the next run - not a failure: no backoff, no removals. The
#     job then exits 0 well under the scheduler timeout. 0 = no budget (rollback: SPORTS_BOOKS_RUN_BUDGET_S=0).
#   * PROVIDER_BUDGET_S: the most one provider spends on one league in one run, whatever its share.
#   * CALL_TIMEOUT_S: a hard wall-clock cap on ONE network-only provider call (a requests timeout only bounds silence
#     between bytes, a trickling answer never ends): the call runs on a daemon thread; when it has not answered in time
#     it is abandoned (it never touches books.db or the canonical store - those stay on this thread) and recorded as
#     that provider's failure for the run. 0 = calls inline as before.
RUN_BUDGET_S = float(os.environ.get("SPORTS_BOOKS_RUN_BUDGET_S", "240"))
PROVIDER_BUDGET_S = float(os.environ.get("SPORTS_BOOKS_PROVIDER_BUDGET_S", "150"))
CALL_TIMEOUT_S = float(os.environ.get("SPORTS_BOOKS_CALL_TIMEOUT_S", "60"))
_mono = time.monotonic                                  # the budget clock (tests inject a fake one)


class TimeBudget:
    """The books job's wall-clock budget (booksfix-1210). end: monotonic deadline of the whole job (None = unlimited).
    share(weight, total) -> the end of a slice: now + the time left x weight / total, never past the job end, so a
    slice that finishes early leaves its time to the later ones. Records what was skipped and where the time went."""

    def __init__(self, seconds=None, clock=None):
        self.clock = clock or _mono
        seconds = RUN_BUDGET_S if seconds is None else seconds
        self.start = self.clock()
        self.end = self.start + seconds if seconds and seconds > 0 else None
        self.seconds = seconds if seconds and seconds > 0 else None
        self.skipped = []                               # [{provider, league, reason, games_left}]
        self.timing = {}                                # "provider:league" -> {fetch_s, write_s, reads}
        self.resolver_s = {}                            # league -> seconds building the canonical resolver

    def left(self, until=None):
        end = self.end if until is None else until
        return None if end is None else end - self.clock()

    def over(self, until=None):
        left = self.left(until)
        return left is not None and left <= 0

    def share(self, weight=1, total=1, start=None):
        if self.end is None:
            return None
        now = self.clock() if start is None else start
        return min(self.end, now + max(0.0, self.end - now) * weight / max(total, weight, 1e-9))

    def skip(self, provider, league, reason, games_left=None):
        self.skipped.append({"provider": provider, "league": league, "reason": reason, "games_left": games_left})

    def spent(self, provider, league, fetch_s=0.0, write_s=0.0, reads=0):
        t = self.timing.setdefault(f"{provider}:{league}", {"fetch_s": 0.0, "write_s": 0.0, "reads": 0})
        t["fetch_s"] = round(t["fetch_s"] + fetch_s, 2)
        t["write_s"] = round(t["write_s"] + write_s, 2)
        t["reads"] += reads

    def provider_s(self, provider, league):
        t = self.timing.get(f"{provider}:{league}")
        return (t["fetch_s"] + t["write_s"]) if t else 0.0

    def provider_over(self, provider, league, extra=0.0):
        """PROVIDER_BUDGET_S used up by this provider on this league in this run (never with the budget off)."""
        return self.end is not None and self.provider_s(provider, league) + extra >= PROVIDER_BUDGET_S

    def report(self):
        return {"budget_s": self.seconds, "elapsed_s": round(self.clock() - self.start, 1),
                "skipped": list(self.skipped), "timing": dict(self.timing), "resolver_s": dict(self.resolver_s)}


def _bounded(call, *args, timeout=None):
    """One NETWORK-ONLY provider call (events / props / a db-free league batch) with a hard wall-clock cap -> its
    FetchResult (exceptions become a recorded failure, as _guarded). When it has not answered within the cap it is
    abandoned on its daemon thread (nothing it does later is stored: storage is written by the caller, on this thread)
    and FetchResult(error='no answer within N s') with hung=True comes back."""
    cap = CALL_TIMEOUT_S if timeout is None else timeout
    if not cap or cap <= 0:
        return _guarded(call, *args)
    box = {}

    def run():
        box["res"] = _guarded(call, *args)

    th = threading.Thread(target=run, name="books-call", daemon=True)
    try:
        th.start()
    except (RuntimeError, MemoryError):                 # no thread under the job's limits: inline, as before
        return _guarded(call, *args)
    th.join(cap)
    if th.is_alive() or "res" not in box:
        res = FetchResult(error=f"no answer within {cap:g} s (call abandoned)")
        res.hung = True
        return res
    return box["res"]


class _Lease:
    """The pass's lease: renew() before each game / league batch with the REAL clock (a fixed test / replay clock is
    kept) - the former renewal used the pass start, so a live pass's lease always ran out 15 min after it began. A
    renewal never takes a lease another worker holds: when one has it (ours expired and was taken) the pass stops."""

    def __init__(self, db, fixed, now, budget=None, until=None):
        self.db, self.fixed, self.now, self.lost = db, fixed, now, False
        self.budget = budget                            # TimeBudget (booksfix-1210) or None
        self.until = until                              # monotonic end of the current share (None = the job end)

    def out_of_time(self):
        """booksfix-1210: the current share (or the whole job budget) is used up."""
        return self.budget is not None and (self.budget.over() or self.budget.over(self.until))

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


def _prepare(sink, lg, prepared, lease=None):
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
            budget = getattr(lease, "budget", None)
            t0 = budget.clock() if budget is not None else None
            try:
                prep(lg)
            except Exception as e:                      # noqa: BLE001 - reported in the summary, the league is skipped
                prepared[key] = f"{type(e).__name__}: {str(e)[:200]}"
            if budget is not None:                      # booksfix-1210: the build's time is reported and does not eat
                took = budget.clock() - t0              # the share of the reads it was built for (the job end stays)
                budget.resolver_s[key] = round(budget.resolver_s.get(key, 0.0) + took, 2)
                if lease.until is not None:
                    lease.until = min(budget.end, lease.until + took) if budget.end is not None else lease.until + took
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


_END = object()


def _league_batches(prov, db, lg, now):
    """Stream event batches when supported; exceptions still become ordinary provider backoff. booksfix-1210: a
    network-only provider (Bovada, Hard Rock: read_batches never touches db) gets every batch through _bounded - a
    hung batch ends the league read as a failure after CALL_TIMEOUT_S. Others (OddsPapi: its quota guard writes
    books.db) run on this thread as before."""
    net_only = getattr(prov, "network_only", False)
    if not hasattr(prov, "read_batches"):
        yield _bounded(prov.read, db, lg, now) if net_only else _guarded(prov.read, db, lg, now)
        return
    if not net_only:
        try:
            yield from prov.read_batches(db, lg, now)
        except Exception as e:
            yield FetchResult(error=f"{type(e).__name__}: {str(e)[:200]}")
        return
    gen = prov.read_batches(db, lg, now)

    def step():
        return next(gen, _END)
    while True:
        res = _bounded(step)
        if res is _END:
            return
        yield res
        if getattr(res, "hung", False):
            return                                      # abandoned: the generator is never resumed


def _league_reads(db, name, prov, leagues, now, info, sink=None, fixed=True, lease=None, prepared=None):
    """Providers that read a whole league per request (OddsPapi): due per league, every read through the provider's
    own quota guard; a budget refusal is not a failure (no backoff), it just waits for the next due time."""
    from datetime import timedelta as _td
    with_games = [k for k in leagues if k in prov.leagues]
    budget = getattr(lease, "budget", None)
    share_end = getattr(lease, "until", None)
    for i, key in enumerate(with_games):
        lg = config.league(key)
        nd = store.due(db, name, key, "league")
        if nd and dt(nd) > now:
            continue
        if budget is not None:                          # booksfix-1210: this league's part of the provider's share
            if budget.over(share_end):
                budget.skip(name, key, "time budget")
                info.setdefault("time_skipped", {})[key] = "time budget"
                continue
            parts, t = len(with_games) - i, budget.clock()
            lease.until = budget.share(1, parts) if share_end is None else t + max(0.0, share_end - t) / parts
        if not _prepare(sink, lg, {} if prepared is None else prepared, lease):
            continue                                    # the canonical resolver failed: no read of this league
        t0 = budget.clock() if budget is not None else None
        cut = None
        for res in _league_batches(prov, db, lg, now):
            if budget is not None:
                fetched = budget.clock() - t0
                if lease.out_of_time():
                    cut = "time budget"
                elif budget.provider_over(name, key, fetched):
                    cut = "provider time budget"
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
                if budget is not None and getattr(res, "hung", False):
                    budget.skip(name, key, res.error)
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
            if budget is not None:
                t1 = budget.clock()
                budget.spent(name, key, fetch_s=fetched, write_s=t1 - t0 - fetched, reads=1)
                t0 = t1
                if cut:                                 # this batch is stored; the rest of the league waits for the
                    budget.skip(name, key, cut)         # next run: not a failure (no backoff) and no due time set,
                    info.setdefault("time_skipped", {})[key] = cut   # so the league is read again on the next run
                    break
        else:
            store.set_due(db, name, key, "league", now + _td(minutes=prov.interval_min(db, len(with_games), now)))


def _games(db, prov, lg, now, timeout=None):
    """The provider's upcoming games: re-listed when the list is older than EVENTS_EVERY_MIN, else from storage."""
    key = f"events_at:{prov.name}:{lg['key']}"
    last = store.setting(db, key)
    if not last or dt(last) < now - timedelta(minutes=schedule.EVENTS_EVERY_MIN):
        fid = store.start_fetch(db, prov.name, lg["key"], "events", now=now)
        keys = {}

        def listing():
            # Both network steps share the deadline. Only this caller writes
            # the completed result, never a thread abandoned at the deadline.
            answer = prov.events(lg)
            if answer.error is None and answer.events:
                keys.update(canon.keys_for(lg, prov.name, answer.events))
            return answer

        res = _bounded(listing, timeout=timeout)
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
        res = _bounded(providers.probe, book)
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


def _pair_limits(group, key, failed, lease):
    """A slow US book cannot use the whole shared slice waiting for one response.

    Limit one listing to a quarter and a game to half the initial slice, with
    floors for short slices so the normally paced five-tab pull can finish.
    Never increase a configured timeout or re-enable a disabled wall clock.
    """
    budget = getattr(lease, "budget", None)
    if (not budget or budget.end is None or CALL_TIMEOUT_S <= 0
            or {name for name, prov, *_ in group if key in prov.leagues and name not in failed}
            != {"fanduel", "betrivers"}):
        return None, None
    left = budget.left(lease.until)
    return min(CALL_TIMEOUT_S, max(3., left / 4)), min(CALL_TIMEOUT_S, max(12., left / 2))


def _due_work(db, group, key, lg, now, failed, list_timeout=None):
    """The games due now of each provider in `group` for one league, interleaved game by game: sorted by (start, ESPN
    event, tier order), so FanDuel's and BetRivers' reads of the same game run back to back. A provider whose game list
    fails is put in `failed` (its backoff is noted by the caller, as before)."""
    work, pairs = [], {}
    for rank, (name, prov, ladder, info) in enumerate(group):
        if name in failed or key not in prov.leagues:
            continue
        games, err = _games(db, prov, lg, now, timeout=list_timeout)
        if err is not None:
            failed[name] = err
            continue
        for ev, event_key in games:
            if schedule.interval_min(ladder, ev.start, now) is None:
                continue
            if not is_due(store.due(db, name, key, ev.provider_event_id), ladder, ev.start, now):
                continue
            game = event_key if event_key and event_key.startswith("espn:") else f"~{name}:{ev.provider_event_id}"
            if game.startswith("espn:") and _tier(name) == PAIR_TIER:
                pairs.setdefault(game, []).append((name, ev.start))
            work.append(((ev.start, game, rank), name, prov, ladder, info, ev, event_key))
    # Kambi's listed tip can precede FanDuel's by ten minutes. Use the earlier
    # time only to order a unique pair on the same canonical event. Both books'
    # listed starts, due times and timestamps remain their own.
    anchors = {}
    for game, entries in pairs.items():
        if len(entries) != 2:
            continue
        (name_a, start_a), (name_b, start_b) = entries
        if name_a != name_b and abs(dt(start_a) - dt(start_b)) <= timedelta(minutes=30):
            anchors[game] = min(start_a, start_b)
    if anchors:
        work = [((anchors.get(game, start), game, rank), *item) for (start, game, rank), *item in work]
    work.sort(key=lambda w: w[0])
    return work


def _direct_reads(db, group, leagues, now, sink, fixed, lease, prepared=None):
    """Per-game providers ("direct" book feeds, metered "feed") of one priority tier: every due game read once, the
    tier's providers interleaved per game (_due_work). Same ladder, budget guard, failure / backoff and stored rows as
    the former provider-by-provider loop; only the order changes. -> {provider: failed FetchResult}."""
    failed = {}
    prepared = {} if prepared is None else prepared
    budget = getattr(lease, "budget", None)
    share_end = getattr(lease, "until", None)
    for li, key in enumerate(leagues):
        lg = config.league(key)
        stopped = set()                                 # a metered feed that hit its credit guard (this league)
        if budget is not None:                          # booksfix-1210: this league's part of the tier's share
            parts, t = len(leagues) - li, budget.clock()
            lease.until = budget.share(1, parts) if share_end is None else t + max(0.0, share_end - t) / parts
            if lease.out_of_time():                     # nothing left: not even the game lists are read
                for g in group:
                    if g[0] not in failed and key in g[1].leagues:
                        budget.skip(g[0], key, "time budget")
                        g[3].setdefault("time_skipped", {})[key] = "time budget"
                continue
        before = set(failed)
        list_timeout, props_timeout = _pair_limits(group, key, failed, lease)
        work = _due_work(db, group, key, lg, now, failed, list_timeout=list_timeout)
        if budget is not None:                          # a game list that never answered: named in the summary too
            for n in sorted(set(failed) - before):
                if getattr(failed[n], "hung", False):
                    budget.skip(n, key, failed[n].error)
        timed_out = {}                                  # provider -> why its remaining games of the league wait
        gone, read_ok = {}, {}                          # feeds-noblock-1221: 404-withdrawn / real event reads per provider
        done = set()                                    # (provider, game) read in this run
        last_game = None
        for wi, (_k, name, prov, ladder, info, ev, event_key) in enumerate(work):
            if name in failed or name in stopped or name in timed_out:
                continue
            if not _prepare(sink, lg, prepared, lease):
                break                                   # the canonical resolver failed: no read of this league
            if budget is not None:
                # the share is checked between GAMES: a game FanDuel was read for is read at BetRivers too (one pair)
                why = ("time budget" if _k[:2] != last_game and lease.out_of_time() else
                       "provider time budget" if budget.provider_over(name, key) else None)
                if why == "time budget":                # the share is used up: every provider of the tier waits
                    for _w in work[wi:]:
                        if _w[1] not in failed and _w[1] not in stopped:
                            timed_out.setdefault(_w[1], why)
                elif why:
                    timed_out[name] = why
                if name in timed_out:
                    continue
            if prov.kind == "feed":
                ok, why = _budget_ok(db, prov, lg, now)
                if not ok:
                    info["budget"] = why
                    stopped.add(name)
                    continue
            with db.grouped():                          # lease and fetch start: one commit, before the request
                held = lease.renew()
                fid = store.start_fetch(db, name, key, "props", ev.provider_event_id, event_key, now=now) if held else None
            if not held:
                return failed
            t0 = budget.clock() if budget is not None else None
            res = _bounded(prov.props, lg, ev, timeout=props_timeout)
            t1 = budget.clock() if budget is not None else None
            done.add((name, ev.provider_event_id))
            last_game = _k[:2]
            seen = _seen_at(now, fixed)
            complete = res.error is None
            # speed-1217: the read's rows, its result and its next due time are one books.db commit, before the sink
            with db.grouped():
                new, removed = store.save_offers(db, fid, name, key, ev.provider_event_id, event_key, res.offers,
                                                 complete, now=seen)
                store.finish_fetch(db, fid, res, len(res.offers), new, removed, now=now)
                withdrawn = complete and getattr(res, "withdrawn", False)
                if complete:
                    if not withdrawn:                           # feeds-noblock-1221: a 404 event proves nothing about the
                        store.note_result(db, name, res, now=now)   # book: no failure, and no success (streak / last ok)
                    nd = schedule.next_due(ladder, ev.start, now)
                    if withdrawn:                               # feeds-noblock-1221: a 404 event waits its rung
                        gone[name] = gone.get(name, 0) + 1
                    elif not res.offers and prov.kind != "feed":      # props not posted yet (night before): a free
                        nd = min(nd, now + timedelta(minutes=NOT_POSTED_RECHECK_MIN))  # feed is re-checked soon, not
                    # at a long rung. The next due time is written BEFORE the sink (arbfresh-1130 review): a sink that
                    # raised (canonical store locked) left it unset, so the same game was read again on every run,
                    # above its ladder
                    store.set_due(db, name, key, ev.provider_event_id, nd)
            info["fetched"] += 1
            info["offers"] += len(res.offers)
            info["new_quotes"] += new
            info["removed"] += removed
            if not complete:
                failed[name] = res                              # a failure is noted once, by the caller
                if res.offers:
                    try:
                        partial = getattr(sink, "partial", None)
                        if partial:
                            partial(name, lg, event_key, iso(seen))
                    except Exception as exc:                    # noqa: BLE001 - advisory price invalidation only
                        info["price_notice_error"] = type(exc).__name__
                if budget is not None:
                    budget.spent(name, key, fetch_s=t1 - t0, write_s=budget.clock() - t1, reads=1)
                    if getattr(res, "hung", False):
                        budget.skip(name, key, res.error, sum(1 for w in work[wi + 1:] if w[1] == name))
                continue
            if not withdrawn:
                read_ok[name] = read_ok.get(name, 0) + 1
            if sink is not None:
                sink(name, lg, event_key, res.offers, True, iso(seen))
            if not withdrawn:
                _ok_at(db, name, key, seen, now)
            if budget is not None:
                budget.spent(name, key, fetch_s=t1 - t0, write_s=budget.clock() - t1, reads=1)
            if withdrawn and gone[name] >= GONE_STOP and not read_ok.get(name):
                # review: a broken route answers 404 for every event; stop after GONE_STOP of them (the base rule stopped
                # after one) instead of asking every due event of the league before failing
                failed[name] = FetchResult(requests=gone[name], http_status=404,
                                           error=f"every event read answered 404 ({gone[name]})")
        for name, n in gone.items():                    # every event read of this league answered 404: the route, not the
            if n >= 2 and not read_ok.get(name) and name not in failed:          # events, is broken -> a provider failure
                failed[name] = FetchResult(requests=n, http_status=404, error=f"every event read answered 404 ({n})")
        for name, why in timed_out.items():             # not a failure: no backoff, the games stay due (read first
            left = sum(1 for w in work if w[1] == name and (name, w[5].provider_event_id) not in done)   # next run)
            budget.skip(name, key, why, left)
            for g in group:
                if g[0] == name:
                    g[3].setdefault("time_skipped", {})[key] = why
    return failed


GONE_STOP = 3                                       # feeds-noblock-1221 review: 404s in a row (no good read) -> provider fails


def run_once(db, leagues=LEAGUES, now=None, provs=None, probe=True, sink=None, tiers=None, budget=None, until=None):
    """One pass. -> summary dict. Returns {"busy": holder} when another worker holds the lease. sink(provider, lg,
    event_key, offers, complete, observed_at) receives every successful game read - the canonical ingest
    (sports.worker) passes bridge.sink so the same fetch also lands in the sc-1 store; no second request is made.
    tiers: read only these PRIORITY tiers (None = all) - the books job reads the pair tier of EVERY league before the
    other tiers (sports.worker.cmd_books). A sink's prepare(lg) runs before a league's first read (_prepare).
    budget / until (booksfix-1210): the job's TimeBudget (None = a new one of RUN_BUDGET_S for this pass) and the
    monotonic end of this pass's share (None = the budget's end). The share is split evenly over the tiers, inside a
    tier over its league-wide providers and its per-game group (FanDuel + BetRivers read together), unused time rolling
    forward; summary["time"] says what was skipped and where the time went."""
    fixed = now is not None
    now = now or _now()
    if not store.take_lease(db, HOLDER, LEASE_TTL_S, now=now):
        return {"busy": True}
    summary = {"at": iso(now), "providers": {}}
    budget = budget if budget is not None else TimeBudget()
    call_end = until if until is not None else budget.end
    lease = _Lease(db, fixed, now, budget)
    prepared = {}

    def share_of(end, parts):
        if end is None:
            return None
        t = budget.clock()
        return t + max(0.0, end - t) / max(1, parts)
    try:
        load_holds(db, now)                             # inside the try: the lease is released whatever happens
        ordered = _collection_order(db, providers.PROVIDERS if provs is None else provs)
        tier_list = sorted(t for t in {_tier(name) for name, _ in ordered} if tiers is None or t in tiers)
        for ti, tier in enumerate(tier_list):
            group, units = [], []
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
                    units.append((name, prov, info))
                    continue
                ladder = _feed_ladder(db, now) if prov.kind == "feed" else schedule.direct_ladder()
                if ladder is None:
                    info["skipped"] = "no refresh ladder fits the monthly credits"
                    continue
                info["ladder"] = ladder
                group.append((name, prov, ladder, info))
            tier_end = share_of(call_end, len(tier_list) - ti)
            n_units = len(units) + (1 if group else 0)
            for ui, (name, prov, info) in enumerate(units):
                lease.until = share_of(tier_end, n_units - ui)
                _league_reads(db, name, prov, leagues, now, info, sink, fixed, lease, prepared)
                if lease.lost:
                    break
            if group and not lease.lost:
                lease.until = share_of(tier_end, 1)
                for name, failed in _direct_reads(db, group, leagues, now, sink, fixed, lease, prepared).items():
                    info = summary["providers"][name]
                    fails = store.provider_state(db, name)["failures"]
                    failed_at = _seen_at(now, fixed)
                    until_ = _cooldown(fails, failed.blocked, failed_at, failed.not_before)
                    store.note_result(db, name, failed, now=failed_at, cooldown_until=iso(until_))
                    info["error"] = failed.error
                    info["cooling_down_until"] = iso(until_)
            if lease.lost:
                summary["lease_lost"] = True
                break
        if probe and not lease.lost:
            if budget.over():
                budget.skip("probes", None, "time budget")
                summary["probes"] = "skipped: time budget"
            else:
                summary["probes"] = _probe_blocked(db, now)
        errs = {k: v for k, v in prepared.items() if v}
        if errs:
            summary["resolver_error"] = errs            # those leagues' book reads were skipped: no request sent
    finally:
        save_holds(db, now)
        store.release_lease(db, HOLDER)
    summary["time"] = budget.report()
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
    try:
        from . import supplemental_leagues
        supplemental = supplemental_leagues.status(db)
        if supplemental:
            out["supplemental"] = supplemental
    except Exception:
        pass  # Optional diagnostics must not obscure the primary workers' health.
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
