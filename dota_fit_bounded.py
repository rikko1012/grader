"""Bounded, fit-local replay of the Dota engine. No changes to serving History."""
import inspect
import os

from dota_fit_reuse import share
from dota_projection import History as _History, ROLE_NAMES, STATS, _median, number, timestamp


def speed_history():
    if os.environ.get("SCOUT_DOTA_FIT_SPEED", "1") == "1":
        try:
            import dota_fit_speed
        except ImportError:
            pass
        else:
            if dota_fit_speed.matches():
                return dota_fit_speed.FitHistory
    return None


def History(maps):
    return (speed_history() or _History)(maps)


def matches(canonical):
    """Any change to the engine loop or unreadable source uses the engine directly."""
    try:
        local = inspect.getsource(bounded_examples)
        reference = inspect.getsource(canonical)
    except (OSError, TypeError, UnicodeError):
        return False
    local = local.replace("def bounded_examples(maps):", "def training_examples(maps):", 1)
    local = local.replace("for game in _ordered(maps, history, examples):",
                          "for game in sorted(maps, key=lambda g:timestamp(g['started_at'])):", 1)
    return local == reference


def _ordered(maps, history, examples):
    """Only one cutoff and excluded series need their pooled role and lane windows.

    History has already indexed all maps in their original input order. Preserve
    the stable training sort, even if simultaneous series are interleaved. A
    repeated cutoff after eviction recomputes from the same immutable rows.
    """
    previous = None
    for game in sorted(maps, key=lambda g:timestamp(g['started_at'])):
        scope = (timestamp(game['started_at']), game.get('series_id'))
        if scope != previous:
            history._memo.clear()
            previous = scope
        start = len(examples)
        yield game
        # Even a long fit holds repeated feature blocks only until the next
        # map. Targets, medians and all other per-player rows stay separate.
        share(examples, start=start)


# Keep the loop verbatim apart from its name and iterator. See matches().
def bounded_examples(maps):
    """Targets never enter features; the entire current series is excluded."""
    import dota_projection_team as team_layer
    history = History(maps)
    examples = []
    shared_keys = {}
    pre = lambda q: {k:v for k,v in q.items() if k not in ('hero_id','hero','lane','lane_confirmed')}
    for game in _ordered(maps, history, examples):
        if len(game['players'])!=10 or len({p.get('player_id') for p in game['players']})!=10:
            continue
        layers = {}
        for p in game['players']:
            if p.get('role') not in ROLE_NAMES or not p.get('player_id') or not all(number(p.get(s)) and p[s] >= 0 for s in STATS):
                continue
            own = [q for q in game['players'] if q['team_id'] == p['team_id']]
            opp = [q for q in game['players'] if q['team_id'] != p['team_id']]
            if len(own) != 5 or len(opp) != 5:
                continue
            # Historical match drafts are post-start observations, NOT pre-series inputs.
            facts = history.features(pre(p), list(map(pre,own)), list(map(pre,opp)), game['started_at'], game['series_id'])
            if facts['sample_maps'] < 5:
                continue
            # Dynamic feature names repeat across tens of thousands of rows.
            # Share their strings only for the lifetime of this training run.
            facts['values'] = {shared_keys.setdefault(k, k): v for k, v in facts['values'].items()}
            if p['team_id'] not in layers:
                try:
                    layers[p['team_id']] = team_layer.roster_layer(history, list(map(pre,own)), list(map(pre,opp)),
                                                                   game['started_at'], game['series_id'])
                except (ValueError, ZeroDivisionError, TypeError, KeyError):
                    layers[p['team_id']] = None
            tl = layers[p['team_id']]
            past = history.before(history.players[p['player_id']], game['started_at'], exclude_series=game['series_id'])
            examples.append({'series_id':game['series_id'], 'map_id':game['map_id'], 'number':game['number'],
                             'player_id':p['player_id'], 'nickname':p.get('nickname'), 'started_at':game['started_at'],
                             'available_at':max(timestamp(game['ended_at']),timestamp(game['observed_at'])).isoformat(),
                             'facts':facts, 'target':[p[s] for s in STATS],
                             'medians':[_median([r[s] for r in past]) for s in STATS],
                             'team_layer':None if tl is None else {'means':[tl['players'][p['player_id']]['means'][s] for s in STATS],
                                                                   'size':tl['size']}})
    return examples
