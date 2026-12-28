"""Read-only price-based drafts. Never submits bets or promises future returns.

2026-11-30 (ad-readiness): the stake split is one pure function (split_stakes: integer cents, the same arithmetic the Price
check page shows for any budget), a refused draft says why (DraftRefused: reason + the legs that moved, with the old and new
price), a row priced with Grader's chance is never drafted as a book-supported bet, a straight-bet draft uses the page's own
display age limit (DRAFT_EV_MAX_AGE_S), and every generated draft is queued for the existing record (workspace_ev_log)."""
import math
import time
from decimal import Decimal, ROUND_DOWN

# The age limit for a straight-bet (EV) draft: None = the limit the page shows the row under (the sheet's method.ev_stale_s),
# so a row that is listed can be drafted and one that is not listed cannot. Owner decision 2026-11-30 (orchestrator default:
# "prices rechecked immediately before the draft, using the display freshness limit"). The dialog shows each price's age.
DRAFT_EV_MAX_AGE_S = None
DRAFT_ARB_MAX_AGE_S = None          # None = method.arb_max_age_s (gradecore.market_tools.ARB_MAX_AGE_S, 300 s)


class DraftRefused(ValueError):
    """A draft that cannot be made right now. reason: started / withdrawn / changed / price_changed / stale / not_bettable /
    no_margin / model. legs: [{book, book_label, side, was, now, age_s}] for the prices involved (was / now are decimal odds)."""

    def __init__(self, message, reason, legs=None):
        super().__init__(message)
        self.reason = reason
        self.legs = legs or []

    def doc(self):
        return {"error": str(self), "reason": self.reason, "legs": self.legs}


def _milli(odds):
    """Decimal odds -> integer thousandths, rounded DOWN (a price is never read as paying more than it does)."""
    return int((Decimal(str(odds)) * 1000).to_integral_value(rounding=ROUND_DOWN))


def split_stakes(total, a, b):
    """Split `total` dollars between an Over at decimal odds `a` and an Under at `b` in whole cents so the smaller of the two
    returns is as large as possible, then floor that return to a cent. -> ([stake_a, stake_b] as Decimal, minimum return as
    Decimal) or None when no positive margin is left after rounding (or a stake would be zero).

    Integer arithmetic only (cents x thousandths), so web/upgrade-hub.js mtSplit gives the identical answer for any budget."""
    t = int((Decimal(str(total)) * 100).to_integral_value(rounding=ROUND_DOWN))
    am, bm = _milli(a), _milli(b)
    if t <= 0 or am <= 1000 or bm <= 1000:
        return None
    lo = t * bm // (am + bm)
    best = max((lo, lo + 1), key=lambda s: (min(s * am, (t - s) * bm), -s))
    sa, sb = best, t - best
    gross = min(sa * am, sb * bm) // 1000
    if sa <= 0 or sb <= 0 or gross <= t:
        return None
    c = Decimal(".01")
    return [Decimal(sa) * c, Decimal(sb) * c], Decimal(gross) * c


def offer_matches(leg, row):
    """Both slip_quality and the generator wire use revision. Older inputs
    use rev. A reused ID and the same line alone cannot attest a new payout."""
    if not row or row.get("reference_only"):
        return False
    if "line" in leg and "line" in row and leg["line"] != row["line"]:
        return False
    if "revision" in leg and "rev" in leg and leg["revision"] != leg["rev"]:
        return False
    if "revision" not in row:  # legacy price documents did not carry a revision
        return True
    return leg.get("revision", leg.get("rev")) == row["revision"]


def _price_rows(rows, wanted=None):
    # Never choose one of two contradictory quotes by input order. Keep only
    # the selected keys when pricing a finished slip, not a second board.
    out = {}
    for row in rows:
        k = row.get("key"), row.get("side")
        if wanted is None or k in wanted:
            if out.setdefault(k, row) != row:
                out[k] = None
    return out


def _price_key(leg):
    return "|".join((str(leg["sport"]), str(leg["book"]), str(leg["row_id"]))), leg["side"]


def positive_pool(legs, doc, horizon=20):
    """Intersect the ordinary eligible pool with exact positive-EV sides.

    Keep published model numbers untouched. Only the search ranking uses the
    book consensus. No model-only, opposite-side or fallback leg fills a batch.
    """
    from workspace_books import _ts
    from workspace_ev import price_limits
    from slip_quality import quote_end
    from offer_sizing import selection_enabled
    guarded = selection_enabled()
    limits = price_limits()
    built = _ts(doc.get('as_of'))
    elapsed = time.time()-built if built is not None else float('inf')
    if not 0 <= elapsed <= 60:
        return []

    def fresh(r):
        sources = r.get('sources') or []
        times = [_ts(r[k]) for k in ('lock_utc', 'start_utc', 'offer_until') if r.get(k) is not None]
        return all(t and math.isfinite(t) and t > built + elapsed + horizon for t in times) and bool(sources) and all(
            type(s.get('age_s')) in (int, float) and 0 <= s['age_s']
            and s['age_s']+elapsed+horizon < limits.get(s.get('kind'), 0) for s in sources)

    rows = _price_rows(doc.get('rows') or ())
    out = []
    for leg in legs:
        if quote_end(leg) <= built + elapsed + horizon:
            continue
        if leg.get('board'):          # gen-2: price-based slips keep to the sport's own live letters
            continue
        r = rows.get(_price_key(leg))
        if (not offer_matches(leg, r) or r.get('basis') != 'market'
                or type(r.get('ev')) not in (int, float) or not math.isfinite(r['ev']) or r['ev'] <= 0
                or type(r.get('p_market')) not in (int, float) or not 0 < r['p_market'] < 1 or not fresh(r)):
            continue
        if r.get('line') == leg['line'] and leg.get('line_type') == 'standard' and leg.get('multiplier') in (None, 1, 1.0):
            priced = dict(leg, rank_p=r['p_market'])
            if guarded:
                priced["market_decided"] = True
            # Research order belongs to normal Auto-build only. This copy
            # must use the exact consensus even when both sources exist.
            priced.pop("selection_score", None)
            priced.pop("selection_evidence", None)
            out.append(priced)
    return out


def ev_expiry(legs, doc):
    """Earliest actual book or offer deadline, including the generator's
    existing lead before lock. Every selected leg needs its own evidence."""
    from slip_quality import LEAD_S, quote_end
    from workspace_books import _ts
    from workspace_ev import price_limits
    built = _ts(doc.get('as_of'))
    if built is None or not math.isfinite(built) or not legs:
        return None
    limits = price_limits()
    rows = _price_rows(doc.get('rows') or (), {_price_key(leg) for leg in legs})
    out = []
    for leg in legs:
        r = rows.get(_price_key(leg))
        if not offer_matches(leg, r) or not r.get("sources"):
            return None
        if "quote_until" in leg:
            # A newer board can shorten a price without changing the kickoff.
            end = quote_end(leg)
            if not end:
                return None
            out.append(end)
        for field in ("lock_utc", "start_utc", "offer_until"):
            if r.get(field) is not None:
                at = _ts(r[field])
                if at is None or not math.isfinite(at):
                    return None
                out.append(at)
        start = leg.get("start") or r.get("lock_utc") or r.get("start_utc")
        if start is not None:
            at = _ts(start)
            if at is None or not math.isfinite(at):
                return None
            out.append(at - LEAD_S)
        for s in r["sources"]:
            age = s.get("age_s")
            if s.get("kind") not in limits or type(age) not in (int, float) or not math.isfinite(age) or age < 0:
                return None
            out.append(built + limits[s['kind']] - age)
    return min(out) if out else None


def _leg_now(l, now):
    from workspace_books import quote_time
    seen = quote_time(l.get('seen_at')) or None
    return {'book': l.get('book'), 'book_label': l.get('book_label'), 'side': l.get('side'), 'now': l.get('odds'),
            'age_s': None if seen is None else round(now - seen, 1)}


def draft(doc, mode, leg_id, books, budget, now=None, expected=None):
    """Generate an exact current sportsbook single or a separate matched pair.

    Candidate rows must already pass the market engine's event/stat/period,
    pricing-family and settlement-rule checks. Recheck time and rounded stakes.
    """
    from workspace_books import quote_time
    now = time.time() if now is None else now
    try:
        total = Decimal(str(budget)).quantize(Decimal('.01'), rounding=ROUND_DOWN)
        if not total.is_finite() or not Decimal('1') <= total <= Decimal('100000'):
            raise ValueError
    except Exception:
        raise ValueError('Choose a total stake from $1 to $100,000.') from None
    if mode not in ('ev', 'arb'):
        raise ValueError('Choose EV or arbitrage.')
    rows = [r for d in doc.get('sports', {}).values() for r in d.get('arbitrage' if mode == 'arb' else 'ev', [])]
    def matches(r):
        target = ','.join(l['book'] for l in r['legs']) if mode == 'arb' else r['book']+':'+r['side']
        return r['leg_id'] == leg_id and books == target
    row = next((r for r in rows if matches(r)), None)
    was = {}
    for x in expected if isinstance(expected, list) else ():
        if isinstance(x, (list, tuple)) and len(x) == 3:
            was[(x[0], x[1])] = x[2]
    if row is None:
        model = [r for d in doc.get('sports', {}).values() for r in d.get('ev_model', [])
                 if mode == 'ev' and r.get('leg_id') == leg_id and r['book'] + ':' + r['side'] == books]
        if model:
            raise DraftRefused("This price is priced with Grader's chance, not by other books, so no bet slip is made from it.", 'model')
        moved = next((r for r in rows if r.get('leg_id') == leg_id), None)
        if moved is not None and mode == 'arb':
            legs = [dict(_leg_now(l, now), was=was.get((l['book'], l['side']))) for l in moved['legs']]
            raise DraftRefused('The best prices for this line moved to other books. Refresh prices and generate again.', 'changed', legs)
        legs = [{'book': b, 'side': sd, 'was': o, 'now': None} for (b, sd), o in was.items()]
        raise DraftRefused('This opportunity is no longer available. Refresh prices.', 'withdrawn', legs)
    if row.get("reference_only"):
        raise DraftRefused('Comparison prices cannot be used to generate a slip.', 'not_bettable')
    if row.get('basis', 'market') != 'market' or row.get('chance_from') in ('Grader', 'Scout'):
        raise DraftRefused("This price is priced with Grader's chance, not by other books, so no bet slip is made from it.", 'model')
    start = quote_time(row.get('start_utc'))
    lock = quote_time(row['lock_utc']) if row.get('lock_utc') is not None else start
    if min(start, lock) <= now:
        raise DraftRefused('This game has started or its start time is unavailable.', 'started')
    legs = row['legs'] if mode == 'arb' else [row]
    snapshot = quote_time(doc['as_of']) if 'as_of' in doc else now
    if not 0 < snapshot <= now:
        raise DraftRefused('The price sheet clock is unavailable. Refresh prices and generate again.', 'stale')
    if mode == 'ev' and 'consensus_until' in row and quote_time(row['consensus_until']) <= now:
        raise DraftRefused('The other books’ prices have expired. Refresh prices and generate again.', 'stale')
    if any('expires_at' in item and quote_time(item['expires_at']) <= now
           for item in ([row, *legs] if mode == 'arb' else legs)):
        raise DraftRefused('This price has expired. Refresh prices and generate again.', 'stale')
    if expected is not None and expected != [[l['book'],l['side'],l['odds']] for l in legs]:
        changed = [dict(_leg_now(l, now), was=was.get((l['book'], l['side']))) for l in legs
                   if was.get((l['book'], l['side'])) != l['odds']]
        raise DraftRefused('The price changed. Refresh prices and generate again.', 'price_changed', changed)
    m = doc.get('method', {})
    if mode == 'arb':
        limit = DRAFT_ARB_MAX_AGE_S or m.get('arb_max_age_s', 300)
    else:
        limit = DRAFT_EV_MAX_AGE_S or m.get('ev_stale_s', 1800)
    for l in legs:
        seen = quote_time(l.get('seen_at'))
        if l.get('kind') != 'sportsbook' or l.get('flags') or l.get('reference_only'):
            raise DraftRefused('A price cannot be used as a standalone sportsbook bet.', 'not_bettable', [_leg_now(l, now)])
        if not 0 < seen <= snapshot or not 0 <= now-seen < limit:
            raise DraftRefused(f'A price is older than {round(limit / 60)} minutes. Refresh prices and generate again.', 'stale',
                               [_leg_now(x, now) for x in legs])
        if not isinstance(l.get('odds'), (int, float)) or not math.isfinite(l['odds']) or l['odds'] <= 1:
            raise ValueError('A valid price is missing.')
    if mode == 'arb':
        if len(legs) != 2 or {l['side'] for l in legs} != {'over', 'under'} or legs[0]['book'] == legs[1]['book']:
            raise ValueError('A matched pair needs opposite sides at two books.')
        got = split_stakes(total, legs[0]['odds'], legs[1]['odds'])
        if got is None:
            raise DraftRefused('No positive margin remains after rounding the stakes.', 'no_margin', [_leg_now(l, now) for l in legs])
        stakes, gross = got
    else:
        if not row.get('ev', 0) > 0:
            raise ValueError('This price no longer has positive expected value.')
        stakes, gross = [total], None
    return {'mode': mode, 'checked_at': now, 'total_stake': float(total),
            'minimum_return': float(gross) if gross is not None else None,
            'profit_if_either_wins': float(gross-total) if gross is not None else None,
            'age_limit_s': limit,
            'note': ('Separate bets, not a parlay. Amounts assume both quoted prices are accepted. Pushes and voids follow the books\' matching rules.' if mode == 'arb' else 'One straight bet at the quoted price. Expected value is an estimate, not a guaranteed return.'),
            'basis': None if mode == 'arb' else {'p_cal': row.get('p_cal'), 'needs': row.get('needs'), 'chance_from': row.get('chance_from'),
                                                'families': row.get('families'), 'per_100': row.get('per_100')},
            'slips': [dict(book=l['book'], book_label=l['book_label'], side=l['side'], odds=l['odds'],
                          american=l.get('american'), stake=float(s), seen_at=l['seen_at'],
                          age_s=round(now - quote_time(l['seen_at']), 1), line_type=l.get('line_type'),
                          **{k: row.get(k) for k in ('sport','event','event_id','player','stat','stat_label','period_label','line','leg_id','start_utc')})
                      for l,s in zip(legs,stakes)]}


def log_draft(out, now=None):
    """Queue a generated draft for the existing record (workspace_ev_log, tool "arb" for a pair, "price" for a straight bet),
    with params "draft" so it never mixes with the shared builds' rows. No member id. Never raises."""
    try:
        import workspace_ev_log
        legs = out.get('slips') or []
        if not legs:
            return 0
        row = {'id': 'draft|' + str(legs[0].get('leg_id')) + '|' + '+'.join(f"{l['book']}:{l['side']}" for l in legs)
                     + '|' + format(out.get('total_stake'), '.2f'),
               'leg': legs[0].get('leg_id'), 'sport': legs[0].get('sport'), 'player': legs[0].get('player'),
               'stat': legs[0].get('stat_label'), 'period': legs[0].get('period_label'), 'start_utc': legs[0].get('start_utc'),
               'line': legs[0].get('line'), 'mode': out.get('mode'), 'total_stake': out.get('total_stake'),
               'minimum_return': out.get('minimum_return'), 'draft': True,
               'quotes': [{k: l.get(k) for k in ('book', 'side', 'odds', 'stake', 'age_s', 'line_type')} for l in legs]}
        return workspace_ev_log.record('arb' if out.get('mode') == 'arb' else 'price', [row], params='draft', now=now)
    except Exception:                                  # noqa: BLE001 - the record never breaks a draft
        return 0
