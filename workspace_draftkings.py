"""ESPN DraftKings reference lines in the existing board, never executable prices."""
import json
import math
import time
import copy

import workspace_books as wb
import workspace_game_books


def _implied(a):
    """American odds -> implied chance, or None."""
    try:
        a = float(a)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(a) or -100 < a < 100:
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
    if doc.get('league') != sport:
        return 503, {'error': 'snapshot_identity'}
    index = {}
    for r in recs:
        key = (r['event']['id'], r['player']['id'], r['market']['stat'], wb._per(r['market']['period']))
        index.setdefault(key, []).append(r)
    out, seen, stale, newest, no_price = [], set(), 0, None, 0
    read_at = None                  # health-1 (qa-1210): the newest quote read at all, so a stale board says since when
    for e in doc.get('events', []):
        start = wb._ts(e.get('start_utc'))
        if start is None or start <= now or not str(e.get('id', '')).startswith('espn:'):
            continue
        for p in e.get('reference_props', []):
            at = wb._ts(p.get('seen_at'))
            if at is not None and at <= now:
                read_at = max(read_at or at, at)
            if doc.get('stale') or at is None or not 0 <= now-at <= 5400:
                stale += 1
                continue
            key = (sport+':'+e['id'], f"{sport}:player:espn:{p.get('player_id')}", p.get('market'), wb._per(p.get('period')))
            bases = index.get(key)
            if not bases or p.get('kind') not in ('line', 'milestone'):
                continue
            if not [a for a in list(p.get('reported_prices') or []) + [p.get('price_over'), p.get('price_under')] if _implied(a) is not None]:
                # QA 2026-12-10 books-5: ESPN's DraftKings NFL player lines come with no odds (live 2026-12-10: 1,808 of 1,808 with
                # reported_prices [] and no price_over / price_under; NBA's carry them): a reference line with no price is left off,
                # so a sport with none counts 0 and its tab is hidden
                no_price += 1
                continue
            try:
                line = float(p.get('line'))
            except (ValueError, TypeError):
                continue
            if not math.isfinite(line) or line < 0:
                continue
            identity = (key, line, p['kind'])
            if line is None or identity in seen:
                continue
            seen.add(identity)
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
            r['offer'].update(reported_prices=p.get('reported_prices') or [],
                              price_side_known=False, reference_kind=p['kind'],
                              revision=str(p.get('revision_id') or r['offer']['revision']))
            r['extra'].update(reference_only=True, price_comparable=False, source='ESPN-supplied DraftKings')
            out.append(r)
            newest = max(newest or at, at)
    return 200, {'sport': sport, 'book': 'draftkings', 'label': 'DraftKings', 'kind': 'sportsbook',
                 'records': out, 'feed': {'state': 'ok' if out else 'stale' if stale else 'empty',
                                        'at': wb._iso(newest if out else read_at if stale else newest), 'stale_after_s': 5400},
                 'coverage': {'matched': len(out), 'stale': stale, 'no_price': no_price},
                 'platforms': {'draftkings': {'label': 'DraftKings', 'short': 'DK', 'slip': False,
                                             'kind': 'sportsbook', 'price_comparable': False}}}
