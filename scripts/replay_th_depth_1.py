"""th-depth-1 before/after replay (READ ONLY): ATP / WTA full-match tennis count forecasts, TENNIS_HISTORY_DEPTH off vs on.

Run in the scout-sports-api Shell (the expansion data dir must be mounted):  python scripts/replay_th_depth_1.py [--days 14]

For every saved (never archived) forecast in tennis forecasts.db with scope full_game, competition atp / wta and the
count model (finite-score-dirichlet / population shrink), it rebuilds the facts AS OF the forecast's made_at minute from
the competition store (known_at <= that minute) and the catalog, then fits twice:
  off = the live path (newest 20 games, catalog best-of only)  -> 'reproduced' = same sample + same p_over as saved
  on  = th-depth-1 (60 games read, formats.json best-of, up to 20 format-matched games)
It reports sample changes, the higher-chance side flips, and on settled rows (latest review over/under) the hit rate
of the higher-chance side, off vs on, one row per (event, offer_id, line) = its last forecast. Nothing is written:
both databases are opened read-only (SQLite mode=ro) and research.json / forecasts.json are never touched.
Caveat: today's catalog has already pruned matches older than 100 days, so the 'off' rebuild of an old forecast can
differ from what was live (see 'reproduced'); formats.json only exists from the release that writes it on.
"""
import argparse
from contextlib import closing
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sports import expansion_board as boards, expansion_forecasts as model, expansion_history as history  # noqa: E402
from sports.contracts import parse_utc  # noqa: E402
from sports.expansion import isolated_database  # noqa: E402
from sports.expansion_formats import context as match_context, tour_rule  # noqa: E402

COUNT_MODELS = ('finite-score-dirichlet', 'finite-score-population-shrink')
LETTERS = ('A+', 'A', 'A-', 'B+', 'B')


def ro(path):
    return sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)


def minute(stamp):
    return parse_utc(stamp).replace(second=0, microsecond=0).isoformat().replace('+00:00', 'Z')


def facts_for(f, deep, catalogs, formats):
    ident = f['identity']
    comp = ident['competition']
    path = isolated_database(boards.root('tennis').parent, comp)
    before = minute(min(f['made_at'], f['start']))
    games = history.history_games(str(path), history._file_signature(path), ident['player_id'], f['stat'],
                                  f['history_scope'], before, *((history.HISTORY_DEPTH,) if deep else ()))
    if comp not in catalogs:
        cat = path.parent / 'matches.json'
        catalogs[comp] = json.loads(cat.read_text(encoding='utf-8')) if cat.stat().st_size <= 5_000_000 else {}
        formats[comp] = history.load_formats(path.parent)
    enriched = []
    for g in games:                                   # mirrors expansion_research._publish (best_of / surface only)
        past = catalogs[comp].get(g['event_id'], {})
        indexed = deep and not past and g['event_id'] in formats[comp]
        if indexed:
            past = formats[comp][g['event_id']]
        best_of = match_context(comp, past).get('best_of')
        if best_of is None:
            best_of = (tour_rule(comp, past) or {}).get('best_of')
        enriched.append({**g, 'best_of': best_of, 'surface': past.get('surface'),
                         **({'format_index': True} if indexed and best_of is not None else {})})
    context = dict(f.get('context_used') or {})
    facts = {'identity': ident, 'scope': f['history_scope'], 'context': context,
             'event': {'event_id': ident['event_id'], 'status': 'scheduled', 'start': f['start']},
             'games': enriched[:20]}
    if f.get('format_rule'):
        facts['format_rule'] = f['format_rule']
    if deep:
        want = context.get('best_of') or (f.get('format_rule') or {}).get('best_of')
        extra = []
        if want in (3, 5):                            # same room rule as expansion_research (fit()'s filters)
            ctx = {**context, 'best_of': want}
            support = model.tennis_full_support(f['stat'], want)
            kept = lambda g: model.history_input_kept(g, ident, 'tennis', f['stat'], 'full_game', ctx, support)
            room = history.HISTORY_EXTRA - sum(map(kept, enriched[:20]))
            extra = [{**g, 'deep': True} for g in enriched[20:] if kept(g)][:max(0, room)]
        if extra:
            facts['history_extra'] = extra
    return facts


def fit(f, deep, catalogs, formats):
    os.environ['TENNIS_HISTORY_DEPTH'] = '1' if deep else '0'
    offer = {'sport': 'tennis', 'stat': f['stat'], 'scope': f['scope'], 'line': f['line'], 'start': f['start'],
             'platform': f['platform']}
    out, reason = model.fit(offer, facts_for(f, deep, catalogs, formats), f['made_at'])
    return out, reason


def side(out):
    if out is None:
        return None, None
    nonpush = 1 - out['p_push']
    po, pu = out['p_over'] / nonpush, out['p_under'] / nonpush
    return ('over', po) if po >= pu else ('under', pu)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=14)
    ap.add_argument('--limit', type=int, default=5000)
    a = ap.parse_args()
    since = (datetime.now(timezone.utc) - timedelta(days=a.days)).isoformat().replace('+00:00', 'Z')
    db = boards.root('tennis') / 'forecasts.db'
    catalogs, formats = {}, {}
    rep = {'rows': 0, 'reproduced': 0, 'refused_on': 0, 'sample_up': 0, 'sample_same': 0, 'side_flip': 0,
           'chance_band_change': 0, 'formats_index_events': {k: len(history.load_formats(
               isolated_database(boards.root('tennis').parent, k).parent)) for k in ('atp', 'wta')}}
    last = {}
    # Bounded memory (the service runs near its limit): the cursor is streamed in made_at order, one payload parsed at
    # a time, and each forecast's latest review is looked up by its index (reviews_forecast) - never a full-table load.
    with closing(ro(db)) as c, closing(ro(db)) as rc:
        cur = c.execute("SELECT id, payload FROM forecasts WHERE competition IN ('atp','wta') AND start >= ? "
                        "ORDER BY json_extract(payload, '$.made_at') LIMIT ?", (since, a.limit))
        for fid, payload in cur:
            f = json.loads(payload)
            if 'archived' in f or f.get('scope') != 'full_game' or f.get('distribution') not in COUNT_MODELS:
                continue
            try:
                off, _ = fit(f, False, catalogs, formats)
                on, _ = fit(f, True, catalogs, formats)
            except (OSError, ValueError, sqlite3.Error):
                continue
            rep['rows'] += 1
            if off and off['sample'] == f['sample'] and abs(off['p_over'] - f['p_over']) < 1e-12:
                rep['reproduced'] += 1
            if on is None:
                rep['refused_on'] += 1
                continue
            if off is None:
                continue
            rep['sample_up' if on['sample'] > off['sample'] else 'sample_same'] += 1
            (so, po), (sn, pn) = side(off), side(on)
            rep['side_flip'] += so != sn
            rep['chance_band_change'] += model.policy.letter_for(po) != model.policy.letter_for(pn)
            got = rc.execute('SELECT payload FROM reviews WHERE forecast_id=? ORDER BY made_at DESC LIMIT 1',
                             (fid,)).fetchone()
            outcome = json.loads(got[0]).get('outcome') if got else None
            if outcome in ('over', 'under'):
                last[(f['identity']['event_id'], f['offer_id'], f['line'])] = (f['made_at'], so, po, sn, pn, outcome)
    settled = list(last.values())

    def score(i_side, i_p, lettered):
        picked = [x for x in settled if not lettered or model.policy.letter_for(x[i_p]) in LETTERS]
        won = sum(x[i_side] == x[5] for x in picked)
        return {'n': len(picked), 'won': won, 'hit': round(won / len(picked), 4) if picked else None}
    rep['settled_props'] = len(settled)
    rep['hit_off_all'], rep['hit_on_all'] = score(1, 2, False), score(3, 4, False)
    rep['hit_off_letter_band'], rep['hit_on_letter_band'] = score(1, 2, True), score(3, 4, True)
    rep['note'] = ('letter band = policy.letter_for(chance) A+..B, payout-agnostic (the offer sides / payout are not '
                   'saved in the forecast); one row per (event, offer_id, line), last forecast; no CI - small n')
    print(json.dumps(rep, indent=1))


if __name__ == '__main__':
    main()
