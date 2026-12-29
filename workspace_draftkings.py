"""ESPN DraftKings reference lines in the existing board, never executable prices."""
import json
import time
import copy

from price_contracts import draftkings_prices
import workspace_books as wb
import workspace_game_books


def _implied(a):
    """American odds -> implied chance, or None."""
    a = draftkings_prices.american(a)
    if a is None:
        return None
    return 100.0 / (a + 100.0) if a > 0 else -a / (-a + 100.0)


def _cap_reported(r, prices):
    """cap-3 for a DraftKings line: the feed does not say which reported price is the Over, so the line counts as priced far from
    even when EITHER side's de-vigged chance is above the cap (the same 65% as workspace_books.cap_held). One or no price = nothing
    to read, as on a pick'em line. Display only: the board's saved chance is never changed."""
    ps = [x for x in (_implied(a) for a in (prices or [])) if x is not None]
    s = r['scout']
    if len(ps) != 2 or not s.get('side'):
        return
    t = ps[0] + ps[1]
    if max(ps) / t <= wb.CAP_MAX_SIDE_MARKET + 1e-12:
        return
    s.pop('letter_held', None)
    s.pop('units_model', None)                  # ua-1: no stake here, so no model stake either
    s.update(side=None, p_side=None, grade=None, units=None, stake_reason=None,
             hold={'label': wb.CAP_HOLD_LABEL, 'reason': wb.CAP_TEXT},
             validation={'kind': 'research', 'label': wb.CAP_HOLD_LABEL, 'detail': wb.CAP_TEXT},
             read_rev='x-' + wb._sha(s.get('read_rev'), wb.CAP_VERSION)[:16])


def build(srv, sport, now=None):
    return _scan(srv, sport, now, count_only=False)


def open_count(srv, sport, now):
    """Use the current shared inputs. A cached display tab cannot prove a quote is still offered."""
    if wb.withdrawn('draftkings'):
        return None
    status, summary = _scan(srv, sport, now, count_only=True)
    if status != 200 or wb.withdrawn('draftkings'):
        return None
    feed = summary['feed']
    wb._LINES[(sport, 'draftkings')] = (None, feed['state'], (), feed['at'])
    return summary['open'] if feed['state'] in wb.HEALTHY else None


def _scan(srv, sport, now, *, count_only):
    now = time.time() if now is None else now
    if sport not in ('nba', 'nfl'):
        return 400, {'error': 'unsupported sport'}
    recs, _ = wb.records(srv, sport)
    if recs is None:
        return 503, {'error': 'board_unavailable'}
    status, body = workspace_game_books.shared(srv, sport)
    if status != 200:
        return status, {'error': 'draftkings_unavailable'}
    doc = json.loads(body)
    if doc.get('league') != sport or doc.get('source', 'ESPN') != 'ESPN':
        return 503, {'error': 'snapshot_identity'}
    current = draftkings_prices.current(doc, sport, now)
    index = {}
    for r in recs:
        if r.get('sport') != sport or r['event'].get('status', 'scheduled') != 'scheduled':
            continue
        start = draftkings_prices.timestamp(r['event'].get('start_utc'))
        if start is None or start <= now:
            continue
        key = (r['event']['id'], r['player']['id'], r['market']['stat'], wb._per(r['market']['period']))
        index.setdefault(key, []).append((start, r))
    out, seen, stale, newest, no_price = [], set(), 0, None, 0
    opened = 0
    read_at = None                  # health-1 (qa-1210): the newest quote read at all, so a stale board says since when
    for e in doc.get('events', []):
        if not isinstance(e, dict):
            continue
        start = draftkings_prices.timestamp(e.get('start_utc'))
        for p, at, expired in draftkings_prices.references(e, sport, now):
            if at is not None and at <= now:
                read_at = max(read_at or at, at)
            if not current or expired:
                stale += 1
                continue
            key = (sport+':'+e['id'], f"{sport}:player:espn:{p.get('player_id')}", p.get('market'), wb._per(p.get('period')))
            # A reused id or a rescheduled game must not inherit the saved read.
            # One minute allows for feeds that omit seconds from the same tip.
            bases = [r for t, r in index.get(key, ()) if abs(t - start) <= 60]
            if not bases:
                continue
            if not p['reported_prices']:
                # books-5: an ESPN threshold without a price never opens a book tab.
                no_price += 1
                continue
            line = float(p['line'])
            identity = (key, line, p['kind'])
            if identity in seen:
                continue
            seen.add(identity)
            newest = max(newest or at, at)
            if count_only:
                # derive keeps this base's event but replaces its offer entirely.
                # Its DFS price expiry does not belong to the ESPN reference.
                base, _ = wb._pick_base(bases, line, nearest=False)
                end = wb._lock_epoch({'event': base['event']})
                if end is None or end > now:
                    opened += 1
                continue
            unknown = {'offered': False, 'price': None, 'payout': None}
            r = wb.derive('draftkings', 'DraftKings', 'sportsbook', sport, bases, line,
                          unknown, unknown, None, at, identity)
            same = next((b for b in bases if r['extra'].get('same_line_as') and b['offer'].get('offer_id') == r['extra']['base'].get('offer_id')
                         and b['offer'].get('line') == line), None)
            if same is not None:
                # owner 2026-11-13 ("draftking section should grades and look like the other sections"): the exact same player, event,
                # stat, period and line already has Grader's saved grade on the board; this DraftKings line shows it as every other
                # extra book does (side, chance, letter; no stake: stakes are set for that entry only). Nothing is graded here.
                sc = copy.deepcopy(same['scout'])
                sc.update(units=None, stake_reason=f"Same line and saved chance as {same['offer']['platform_label']}; stakes are set for that entry only.")
                sc.pop('units_model', None)     # ua-1: one stake per line
                r['scout'] = sc
                _cap_reported(r, p.get('reported_prices'))
            else:
                # another line: Grader's projection only (no chance is read at a DraftKings-only line), as other books show it
                r['scout'].update(grade=None, units=None, side=None, p_side=None, hold=None)
                r['scout'].pop('units_model', None)
            r['market_chance'] = None
            r['market']['line_type'] = 'alternate' if p['kind'] == 'milestone' else 'book line'
            # American reference prices have their own fields. Never copy them
            # into the executable decimal offer, a payout, or a slip.
            r['offer'].update(reported_prices=p['reported_prices'],
                              price_over=p['price_over'], price_under=p['price_under'],
                              price_side_known=p['price_side_known'], reference_kind=p['kind'],
                              revision=str(p.get('revision_id') or r['offer']['revision']))
            r['extra'].update(reference_only=True, price_comparable=False, source='ESPN-supplied DraftKings')
            out.append(r)
    feed = {'state': 'ok' if seen else 'stale' if stale else 'empty',
            'at': wb._iso(newest if seen else read_at if stale else newest), 'stale_after_s': 5400}
    if count_only:
        return 200, {'open': opened, 'feed': feed}
    return 200, {'sport': sport, 'book': 'draftkings', 'label': 'DraftKings', 'kind': 'sportsbook',
                 'records': out, 'feed': feed,
                 'coverage': {'matched': len(out), 'stale': stale, 'no_price': no_price,
                              # feeds-noblock-1221: ESPN publishes these thresholds with no odds at all (line-only
                              # references, e.g. every NFL prop on Dec 21), not a failed read
                              'line_only': no_price},
                 'platforms': {'draftkings': {'label': 'DraftKings', 'short': 'DK', 'slip': False,
                                             'kind': 'sportsbook', 'price_comparable': False}}}
