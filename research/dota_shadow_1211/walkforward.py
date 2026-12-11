"""WF-1211: chronological walk-forward for the two shadow cohorts (MAP 3 Kills, Underdog fantasy Maps 1-2).
Development evidence only. It is never a DOTA-M3-1 / DOTA-FAN-L1 look and never a release input.

The rules below were written before the script was first run.

Data: the frozen read-only snapshot (snapshot.py; sha256 in snapshot.sha256). Availability is RECONSTRUCTED at match end
(dota_projection_data.fallback_timing on every map, the c2 / DEV-1 rule). The live worker's timed_maps rule leaves past
cutoffs with almost no history after the 2026-12-02/03 backfill, so it cannot be replayed.

Folds: cutoffs C = 2026-11-13, 11-20, 11-27, 12-04 (00:00Z). At each C the engine is fitted ONLY on maps available before
C (dota_cohort2.fit_bundle: lean examples, chronological 70/30 holdout, residuals from the holdout). The fantasy bundle
(dota_fantasy.fit) uses the same maps and last hits. The fold then forecasts the series that STARTED in [C, C + 7 d).
Every forecast is made as of the series start minus 1 s (History.before: available before it, own series excluded). No
number is fitted on the fold's test series or on anything later.

MAP 3 units: every (series, player) with a played map 3 and a full scoreboard. The model is dota_map3.pmf_for: the
engine per-map rate plus the map-3 residual bootstrap. C1 = Poisson(the mean of the last 10 maps).
- Real lines: PrizePicks MAP 3 Kills snapshots (dota.prop_line_snapshots). Identity: the description names the OPPONENT
  (prizepicks.py reads it so; "Play MAP 3" names none -> unmatched), the exact player nickname on the other side, in exactly
  one DLTV series starting in [listed start - 8 h, listed start + 15 min].
  Amendment after the first run (2026-12-11, before any real-line number was seen): the first run joined the description
  as the player's own team and matched 0 of 845 rows; nothing else changed. Per (series,
  player) the last line observed before map 3's own DLTV start is used. Unplayed map 3 = unknown_rule (PrizePicks), counted
  and never scored. Ties are void.
- Synthetic lines (LABELLED, not real): floor(the last-10-map mean) + 0.5.
- Distribution: log P(actual) model vs C1, and the level bias (actual minus the per-map rate) on maps 1, 2 and 3.
- P(map 3 played) Brier: every best-of-3 test series, engine map_played_probability vs the format base rate.

Fantasy units: every (series, player) with K/A/D/LH on maps 1 and 2 (dota_fantasy.project). C1 = DOTA-FAN-1's frozen
history baseline.
- Real lines: Underdog "MAPS 1-2 Fantasy Points" from the locally saved boards (ops logs: 2026-12-03 and 2026-12-11
  slates). Identity: both team names exact, the series starting in [start - 15 min, start + 6 h], and the exact player
  nickname on that side.
- Synthetic lines (LABELLED): floor(2 x the last-10 fantasy mean) + 0.5 (DEV-F1's definition).

Metrics at a line, on decided legs (not void, not unknown):
- p = P(over) / (P(over) + P(under)).
- Paired per-leg log-loss differences: model minus C0 (0.5, the line-anchored baseline), and model minus C1.
- Brier, the hit rate of the model's chosen side among the offered sides, Over / Under counts.
- Reliability in 10-point bins.
- 95% intervals are match-clustered (gradecore.scorecard.cluster_ci, B 2000, seed 7, cluster = DLTV series).

Reading rule: "beats C0" only when the upper bound of the model-minus-C0 interval is below 0. Otherwise the result is
"no demonstrated edge over the line in this sample".

usage: python research/dota_shadow_1211/walkforward.py <snapshot dir> <out json> [board json ...]
"""
import gzip
import hashlib
import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CUTOFFS = ['2026-11-13', '2026-11-20', '2026-11-27', '2026-12-04']
FOLD_DAYS = 7


def ts(v):
    t = datetime.fromisoformat(str(v).replace('Z', '+00:00').replace(' ', 'T'))
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def norm(x):
    from dota_history import norm_name
    return norm_name(x)


def ll(p, y):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -math.log(p if y else 1 - p)


def ci(values, groups):
    from gradecore.scorecard import cluster_ci
    m, lo, hi = cluster_ci(values, groups)
    return {'mean': m, 'ci95': [lo, hi], 'n': len(values), 'clusters': len(set(map(str, groups)))}


def bins(ps, ys, width=0.1):
    out = defaultdict(lambda: [0, 0.0, 0])
    for p, y in zip(ps, ys):
        b = min(int(p / width), int(1 / width) - 1)
        out[b][0] += 1
        out[b][1] += p
        out[b][2] += y
    return [{'bin': [round(b * width, 2), round((b + 1) * width, 2)], 'n': n, 'stated': s / n, 'hit': h / n}
            for b, (n, s, h) in sorted(out.items())]


def line_metrics(legs):
    """legs: dicts with p (P over | decided), y (over hit), c1 (P over | decided or None), sides, series."""
    if not legs:
        return {'decided': 0}
    g = [l['series'] for l in legs]
    d0 = [ll(l['p'], l['y']) - ll(0.5, l['y']) for l in legs]
    c1legs = [l for l in legs if l.get('c1') is not None]
    d1 = [ll(l['p'], l['y']) - ll(l['c1'], l['y']) for l in c1legs]
    picks = []
    for l in legs:
        offered = l['sides']
        side = 'over' if l['p'] >= 0.5 else 'under'
        if side not in offered:
            side = offered[0] if len(offered) == 1 else side
        chance = l['p'] if side == 'over' else 1 - l['p']
        picks.append((side, chance, l['y'] if side == 'over' else 1 - l['y'], l['series']))
    hit = [x[2] for x in picks]
    return {'decided': len(legs), 'series': len(set(map(str, g))), 'over_rate': sum(l['y'] for l in legs) / len(legs),
            'logloss_model': sum(ll(l['p'], l['y']) for l in legs) / len(legs), 'logloss_c0': math.log(2),
            'model_minus_c0': ci(d0, g), 'model_minus_c1': ci(d1, [l['series'] for l in c1legs]) if c1legs else None,
            'brier_model': sum((l['p'] - l['y']) ** 2 for l in legs) / len(legs),
            'picked_hit': ci(hit, [x[3] for x in picks]), 'picked_stated': sum(x[1] for x in picks) / len(picks),
            'picked_sides': dict(Counter(x[0] for x in picks)),
            'reliability_p_over': bins([l['p'] for l in legs], [l['y'] for l in legs])}


def decided_p(s):
    d = s['p_over'] + s['p_under']
    return None if d <= 0 else s['p_over'] / d


def main(snap_dir, out_path, boards):
    t0 = time.time()
    import numpy as np
    import dota_cohort2
    import dota_fantasy as F
    import dota_map3 as M
    from dota_projection import History, ROLE_NAMES
    from dota_projection_data import fallback_timing
    from dota_projection_fit import pmf_summary
    raw = gzip.open(Path(snap_dir) / 'snapshot.json.gz', 'rb').read()
    sha = hashlib.sha256(raw).hexdigest()
    snap = json.loads(raw)
    maps = [fallback_timing(g) for g in snap['maps']]
    by_series = defaultdict(list)
    for g in maps:
        by_series[g['series_id']].append(g)
    game_start = {int(k): v[0] for k, v in snap['game_start'].items()}
    lh_index = F.lh_index_from_rows(snap['last_hits'])
    series = {r[0]: dict(zip(('series_id', 'status', 'best_of', 'score1', 'score2', 'started_at', 'ended_at', 'team1_id',
                               'team1_name', 'team2_id', 'team2_name'), r)) for r in snap['series']}
    teams = {r[0]: {norm(x) for x in r[1:] if x} for r in snap['teams']}
    for s in series.values():
        s['aliases'] = {1: teams.get(s['team1_id'], set()) | ({norm(s['team1_name'])} if s['team1_name'] else set()),
                        2: teams.get(s['team2_id'], set()) | ({norm(s['team2_name'])} if s['team2_name'] else set())}
    history = History(maps)
    out = {'spec': 'WF-1211 (docstring of this file, frozen before the first run)',
           'script_sha256': hashlib.sha256((Path(__file__).read_bytes()).replace(b'\r\n', b'\n')).hexdigest(),
           'snapshot_sha256': sha, 'snapshot_read_at': snap['read_at'], 'availability': 'reconstructed (match end), unverified',
           'folds': []}

    # ---------------------------------------------------------------- real PrizePicks MAP 3 lines -> (series, player)
    pp = defaultdict(list)
    pp_counts = Counter()
    for (proj, obs, ppid, name, stat, period, line, odds, start, desc, game) in snap['pp_map3_lines']:
        if odds != 'standard':
            pp_counts['not_standard'] += 1
            continue
        opp = norm((desc or '').rsplit(' MAP', 1)[0])
        st = ts(start)
        cands = []
        for s in series.values():
            if not s['started_at'] or not (-900 <= (st - ts(s['started_at'])).total_seconds() <= 8 * 3600):
                continue
            in1, in2 = opp in s['aliases'][1], opp in s['aliases'][2]
            if in1 == in2:
                continue
            tid = s['team2_id'] if in1 else s['team1_id']          # the player's side is the one the description does not name
            ps = {p['player_id'] for g in by_series.get(s['series_id'], []) for p in g['players']
                  if p.get('team_id') == tid and norm(p.get('nickname')) == norm(name)}
            if len(ps) == 1:
                cands.append((s['series_id'], next(iter(ps))))
        if len(set(cands)) != 1:
            pp_counts['identity_' + ('none' if not cands else 'ambiguous')] += 1
            continue
        pp[cands[0]].append((ts(obs), float(line), proj))
    out['pp_map3_identity'] = {'snapshot_rows': len(snap['pp_map3_lines']), 'matched_rows': sum(map(len, pp.values())),
                               'matched_props': len(pp), **pp_counts}

    # ---------------------------------------------------------------- real Underdog fantasy lines -> (series, player)
    ud, ud_counts = {}, Counter()
    for path in boards:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
        for r in doc.get('records') or []:
            if r['offer'].get('platform') != 'underdog' or 'fantasy' not in str(r['market'].get('stat')).casefold():
                continue
            if r['market'].get('line_type', 'standard') != 'standard':
                continue
            key = (r['event']['id'], r['player']['id'])
            seen = r['offer'].get('seen_at') or r['event']['start_utc']
            if key not in ud or ts(seen) >= ts(ud[key]['seen']):
                ud[key] = {'seen': seen, 'line': float(r['offer']['line']), 'start': r['event']['start_utc'],
                           'name': r['player']['name'], 'team': r['player']['team'], 'opp': r['player']['opponent'],
                           'sides': [s for s in ('over', 'under') if (r['offer'].get(s) or {}).get('offered')]}
    ud_by_unit = {}
    for key, o in ud.items():
        st = ts(o['start'])
        t, op = norm(o['team']), norm(o['opp'])
        cands = []
        for s in series.values():
            if not s['started_at'] or not (-900 <= (ts(s['started_at']) - st).total_seconds() <= 6 * 3600):
                continue
            side = 1 if t in s['aliases'][1] and op in s['aliases'][2] else 2 if t in s['aliases'][2] and op in s['aliases'][1] else None
            if side is None:
                continue
            tid = s['team1_id'] if side == 1 else s['team2_id']
            ps = {p['player_id'] for g in by_series.get(s['series_id'], []) for p in g['players']
                  if p.get('team_id') == tid and norm(p.get('nickname')) == norm(o['name'])}
            if len(ps) == 1:
                cands.append((s['series_id'], next(iter(ps))))
        if len(set(cands)) != 1:
            ud_counts['identity_' + ('none' if not cands else 'ambiguous')] += 1
            continue
        ud_by_unit[cands[0]] = o
    out['ud_fantasy_identity'] = {'lines': len(ud), 'matched': len(ud_by_unit), **ud_counts}

    m3_real, m3_syn, fan_real, fan_syn = [], [], [], []
    logscore, bias, played_b = [], defaultdict(list), []
    counts = Counter()
    snap_at = ts(snap['read_at'])
    for c in CUTOFFS:
        C = ts(c + 'T00:00:00+00:00')
        end = min(C + timedelta(days=FOLD_DAYS), snap_at)
        tf = time.time()
        train = [g for g in snap['maps'] if ts(g['ended_at']) < C]
        bundle = dota_cohort2.fit_bundle(train, version='wf-1211')
        fit_s = time.time() - tf
        hist_c = History([fallback_timing(g) for g in train])
        fb = F.fit(hist_c, [fallback_timing(g) for g in train], lh_index, bundle)
        del hist_c
        fold = {'cutoff': C.isoformat(), 'end': end.isoformat(), 'fit_s': round(fit_s, 1), 'examples': bundle['examples'],
                'trained_through': bundle['artifact']['trained_through'], 'residual_rows': len(bundle['residuals']),
                'artifact_id': bundle['artifact']['id'], 'fantasy_artifact_id': fb['id']}
        test = [s for sid, s in series.items() if s['status'] == 'finished' and s['started_at']
                and C <= ts(s['started_at']) < end and sid in by_series]
        fold['test_series'] = len(test)
        nm3 = nfan = 0
        for s in test:
            sid = s['series_id']
            gs = {g['number']: g for g in by_series[sid]}
            as_of = (ts(s['started_at']) - timedelta(seconds=1)).isoformat()
            g1 = gs.get(1)
            if g1 is None or len(g1['players']) != 10 or len({p['player_id'] for p in g1['players']}) != 10:
                counts['series_no_full_map1'] += 1
                continue
            if s['best_of'] == 3:
                pp3 = history.map_played_probability({p['team_id'] for p in g1['players']}, 3, [3], as_of, sid)
                if pp3['p_played'] is not None:
                    played_b.append((pp3['p_played'], pp3['format_rate'], int(3 in gs), sid))
            pre = lambda q: {k: v for k, v in q.items() if k not in ('hero_id', 'hero', 'lane', 'lane_confirmed')}
            for p in g1['players']:
                if p.get('role') not in ROLE_NAMES or not p.get('player_id'):
                    continue
                own = [q for q in g1['players'] if q['team_id'] == p['team_id']]
                opp = [q for q in g1['players'] if q['team_id'] != p['team_id']]
                if len(own) != 5 or len(opp) != 5:
                    continue
                try:
                    facts = history.features(pre(p), list(map(pre, own)), list(map(pre, opp)), as_of, sid)
                except (ValueError, KeyError):
                    counts['features_error'] += 1
                    continue
                if facts['sample_maps'] < 5:
                    counts['insufficient_history'] += 1
                    continue
                rows = history.before(history.players[p['player_id']], as_of, exclude_series=sid)
                # ---- map 3
                if 3 in gs:
                    me = [q for q in gs[3]['players'] if q['player_id'] == p['player_id']]
                    if len(me) == 1 and isinstance(me[0].get('kills'), (int, float)):
                        try:
                            pmf, rate, sn, pool = M.pmf_for(bundle, facts)
                        except ValueError as e:
                            counts['m3_model:' + str(e)[:40]] += 1
                            pmf = None
                        if pmf is not None:
                            k = int(me[0]['kills'])
                            nm3 += 1
                            mu = M.c1(rows, 0.5)['mean']
                            pc1 = math.exp(k * math.log(mu) - mu - math.lgamma(k + 1)) if mu else None
                            logscore.append((math.log(max(pmf.get(k, 0.0), 1e-12)) - math.log(max(pc1, 1e-12)), sid))
                            for n in (1, 2, 3):
                                q = [x for x in gs.get(n, {'players': []})['players'] if x['player_id'] == p['player_id']]
                                if len(q) == 1 and isinstance(q[0].get('kills'), (int, float)):
                                    bias[n].append((q[0]['kills'] - rate, sid))
                            syn = math.floor(mu) + 0.5 if mu else None
                            for line, sink, sides in ((syn, m3_syn, ['over', 'under']),):
                                if line is None:
                                    continue
                                sm = pmf_summary(pmf, line)
                                c1s = M.c1(rows, line)
                                if k != line:
                                    sink.append({'p': decided_p(sm), 'y': int(k > line), 'series': sid, 'sides': sides,
                                                 'c1': decided_p(c1s) if c1s['p_over'] is not None else None})
                            real = pp.get((sid, p['player_id']))
                            if real:
                                s3 = ts(game_start.get(gs[3]['map_id']) or s['started_at'])
                                before = [x for x in real if x[0] < s3]
                                if not before:
                                    counts['m3_real_line_after_map3_start'] += 1
                                else:
                                    line = sorted(before)[-1][1]
                                    if k == line:
                                        counts['m3_real_tie_void'] += 1
                                    else:
                                        sm = pmf_summary(pmf, line)
                                        c1s = M.c1(rows, line)
                                        m3_real.append({'p': decided_p(sm), 'y': int(k > line), 'series': sid,
                                                        'sides': ['over', 'under'], 'line': line, 'actual': k,
                                                        'c1': decided_p(c1s), 'cutoff': c})
                elif (sid, p['player_id']) in pp:
                    counts['m3_real_unknown_rule_map3_not_played' if (s['score1'] or 0) + (s['score2'] or 0) <= 2
                           else 'm3_real_unknown_no_scoreboard'] += 1
                # ---- fantasy
                if 1 in gs and 2 in gs:
                    tot = 0
                    for n in (1, 2):
                        q = [x for x in gs[n]['players'] if x['player_id'] == p['player_id']]
                        cc = F.map_cents(q[0].get('kills'), q[0].get('assists'), q[0].get('deaths'),
                                         lh_index.get((gs[n]['map_id'], p['player_id']))) if len(q) == 1 else None
                        if cc is None:
                            tot = None
                            break
                        tot += cc
                    if tot is None:
                        counts['fan_missing_stat'] += 1
                        continue
                    lines = []
                    fp = [F.map_cents(r.get('kills'), r.get('assists'), r.get('deaths'), lh_index.get((r['map_id'], r['player_id'])))
                          for r in rows]
                    fp = [x / 100 for x in fp if x is not None][:10]
                    if fp:
                        lines.append(('syn', math.floor(2 * sum(fp) / len(fp)) + 0.5, ['over', 'under']))
                    real = ud_by_unit.get((sid, p['player_id']))
                    if real:
                        lines.append(('real', real['line'], real['sides']))
                    for kind, line, sides in lines:
                        fixture = {'series_id': sid, 'started_at': s['started_at'], 'observed_at': as_of, 'best_of': s['best_of'],
                                   'players': [{k2: q[k2] for k2 in ('player_id', 'team_id', 'role')} for q in g1['players']]}
                        record = {'event': {'start_utc': s['started_at']}, 'player': {'source_id': p['player_id']},
                                  'market': {'period': 'Maps 1-2'},
                                  'offer': {'line': line, 'over': {'offered': 'over' in sides}, 'under': {'offered': 'under' in sides}}}
                        try:
                            fc = F.project(record, fixture, history, bundle, fb, as_of, lh_index)
                        except ValueError as e:
                            counts['fan_model:' + str(e)[:40]] += 1
                            break
                        lc = F.line_cents(line)
                        if tot == lc:
                            counts['fan_tie_void_' + kind] += 1
                            continue
                        hb = fc['history_baseline']
                        leg = {'p': decided_p(fc), 'y': int(tot > lc), 'series': sid, 'sides': sides,
                               'c1': None if hb['p_over'] is None else hb['p_over'], 'line': line, 'actual': tot / 100,
                               'ind': decided_p(fc['independence_baseline']), 'cutoff': c}
                        (fan_real if kind == 'real' else fan_syn).append(leg)
                        if kind == 'syn':
                            nfan += 1
        fold.update(map3_units=nm3, fantasy_units=nfan)
        out['folds'].append(fold)
        print(json.dumps(fold), flush=True)
    out['counts'] = dict(counts)
    out['map3'] = {'real_lines': line_metrics(m3_real), 'synthetic_lines_NOT_REAL': line_metrics(m3_syn),
                   'logscore_model_minus_c1': ci([x[0] for x in logscore], [x[1] for x in logscore]),
                   'bias_actual_minus_rate': {f'map{n}': ci([x[0] for x in v], [x[1] for x in v]) for n, v in sorted(bias.items())},
                   'p_played_brier': None if not played_b else {
                       'n': len(played_b), 'model': sum((p - y) ** 2 for p, _, y, _ in played_b) / len(played_b),
                       'format_rate': sum((f - y) ** 2 for _, f, y, _ in played_b) / len(played_b),
                       'played_share': sum(y for *_, y, _ in played_b) / len(played_b)},
                   'real_legs': m3_real}
    out['fantasy'] = {'real_lines': line_metrics(fan_real), 'synthetic_lines_NOT_REAL': line_metrics(fan_syn),
                      'real_legs': fan_real}
    out['wall_s'] = round(time.time() - t0, 1)
    Path(out_path).write_text(json.dumps(out, indent=1, default=str), encoding='utf-8')
    print(json.dumps({k: out[k] for k in ('counts', 'pp_map3_identity', 'ud_fantasy_identity', 'wall_s')}, default=str))


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
