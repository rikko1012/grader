"""es-stale-1211: when an esports row stops being actionable on member pages (owner rule: no stale data is ever shown as actionable).

Stale = the row's SOURCE / FORECAST time is older than its stage limit. Never a file mtime, never the time the file was read. A row
that goes stale keeps its true timestamps and its computed numbers (no grading or model change); only its actionable parts are
hidden: the letter and stake on the board, Auto-build legs, slip re-checks, POTD and posts. No status label is added (owner rule:
hide, don't label). During a whole-source outage the last good data stays with its true time and simply stops being actionable.

Limits come from each stage's cadence. Where ops_freshness already alerts on the same clock, the member limit is that alert's limit, so
a member page stops acting on a row no later than ops declares the stage late:
  - LOL_QUOTE_MAX_AGE_S 1800: the LoL board row's quote re-read time (market_state.last_seen, copied into board.json at each board
    write). Healthy worst case at the member read = board write gap (LINK_EVERY_S 600 + 60 s loop sleep + the stages before the
    board, the lpf-1 child alone up to 600 s) + the market poll cadence (EVERY_S 120 +/- 10 s) ~ 1,400 s. 1,800 s is ops'
    lol_markets fail limit (the polls are declared failed there). The slip re-check keeps its own stricter 15-minute quote rule.
  - LOL_FORECAST_MAX_AGE_S 2700: the LoL worker's last successful forecast cycle (board.json forecasts_at). A saved forecast row is
    re-confirmed every cycle without a new save, so its own forecast_at is NOT a freshness clock. Cycle every LINK_EVERY_S 600 s +
    the lpf-1 child up to 600 s: ops' lol_forecasts warn limit.
  - DOTA_PASS_MAX_AGE_S 2400: the Dota forecast worker's last SUCCESSFUL pass (pass_status.json ok_at). A forecast is appended
    only when its inputs change, so made_at is not a freshness clock; each successful pass re-checks every listed offer (writes,
    keeps or withdraws). PASS_EVERY 300 s, a pass is killed after 1,800 s: ops' dota_forecast_pass warn limit.
  - LOL_MONEYLINE_MAX_AGE_S 900: the LoL series-winner document's observed_at. The worker reads Polymarket every 300 s
    (worker.moneylines_loop); three times that cadence, the ops_freshness rule for a stage limit.
"""
from datetime import datetime, timezone

import ops_freshness

LOL_QUOTE_MAX_AGE_S = ops_freshness.LIMITS["lol_markets"][1]           # 1800
LOL_FORECAST_MAX_AGE_S = ops_freshness.LIMITS["lol_forecasts"][0]      # 2700
DOTA_PASS_MAX_AGE_S = ops_freshness.LIMITS["dota_forecast_pass"][0]    # 2400
LOL_MONEYLINE_EVERY_S = 300                                            # lol/center/worker.moneylines_loop sleep
LOL_MONEYLINE_MAX_AGE_S = 3 * LOL_MONEYLINE_EVERY_S                    # 900
FUTURE_SKEW_S = 60          # a source time this far ahead of our clock is not trusted (the slip re-check's own -60 s rule)


def ts(v):
    """ISO text (Z / offset / naive = UTC) or epoch seconds -> epoch seconds, else None (missing is never 'fresh')."""
    return ops_freshness.ts(v)


def until(source_at, max_age):
    """Epoch until which a row with this source time is actionable, or None when the time is missing / unreadable."""
    t = ts(source_at)
    return None if t is None else t + max_age


def fresh(source_at, max_age, now_ts):
    """True while the source time is known, not ahead of our clock by more than FUTURE_SKEW_S, and at most max_age old."""
    t = ts(source_at)
    return t is not None and -FUTURE_SKEW_S <= now_ts - t <= max_age


def lol_row_until(quote_at, board):
    """Epoch until which one LoL board row is actionable (None = not actionable now). board: the worker's board.json document.
    A board written by a worker that records its forecast cycle (key 'forecasts_at') also needs that cycle to be recent; a board
    from before that field existed is judged on the quote alone. A cycle that never succeeded (key present, None) = not actionable."""
    q = until(quote_at, LOL_QUOTE_MAX_AGE_S)
    if q is None:
        return None
    if isinstance(board, dict) and "forecasts_at" in board:
        f = until(board.get("forecasts_at"), LOL_FORECAST_MAX_AGE_S)
        if f is None:
            return None
        q = min(q, f)
    return q


def lol_row_fresh(quote_at, board, now_ts):
    u = lol_row_until(quote_at, board)
    t = ts(quote_at)
    return u is not None and t is not None and now_ts - t >= -FUTURE_SKEW_S and now_ts <= u


def clock():
    """The wall clock these rules read (one place, so a test can move time without touching any file)."""
    return datetime.now(timezone.utc).timestamp()
