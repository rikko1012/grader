"""Keep the validation rows out of the Dota training matrix's peak.

The worker owns its freshly generated example list. Only dense runs take
this path. The public evaluator, versioned engine and live forecasts keep
their usual representations. No rows leave this process.
"""
import inspect
import json
import os
import zlib

from dota_projection_fit import STATS, fit, line_evaluation, np, predict_map, timestamp
from dota_fit_reuse import share


MIN_ROWS = 24000
CHUNK = 64


def enabled(count, reference):
    if count < MIN_ROWS or os.getenv("SCOUT_DOTA_FIT_HOLDOUT", "1") != "1":
        return False
    # As in dota_fit_bounded, a changed engine always takes precedence.
    try:
        code = inspect.getsource(evaluate_owned)
        expected = inspect.getsource(reference)
    except (OSError, TypeError, UnicodeError):
        return False
    code = code.replace("def evaluate_owned(", "def evaluate(", 1)
    code = code.replace("    test = _park(examples, test)\n", "", 1)
    code = code.replace("    train, test = _after_fit(train, test)\n", "", 1)
    return code == expected


def _park(examples, test):
    """Pack small batches of the held-out rows, releasing references as we go.

    The complete rows remain available for scoring, baseline, residuals and
    line evaluation. Verify the exact bytes (including negative zero and
    field order) before relinquishing ownership of each original block.
    """
    examples.clear()
    chunks = []
    for i in range(0, len(test), CHUNK):
        raw = _encode(test[i:i + CHUNK])
        block = zlib.compress(raw, 1)
        if _encode(json.loads(zlib.decompress(block))) != raw:
            raise ValueError("Dota holdout did not round-trip")
        chunks.append(block)
        test[i:i + CHUNK] = [None] * min(CHUNK, len(test) - i)
    return chunks


def _encode(rows):
    return json.dumps(rows, allow_nan=False, separators=(',', ':')).encode()


def _after_fit(train, chunks):
    # From here the reference only reads training series IDs for its count.
    # Free the training rows before expanding any validation rows.
    series = [{"series_id": key} for key in dict.fromkeys(e["series_id"] for e in train)]
    train.clear()
    test = []
    for i, chunk in enumerate(chunks):
        start = len(test)
        test.extend(json.loads(zlib.decompress(chunk)))
        chunks[i] = None
        # JSON round trips lose the original per-map object sharing.
        share(test, start=start)
    return series, test


# Same evaluator with two storage operations around fit(). See enabled().
def evaluate_owned(examples, prop_lines=None):
    """One chronological, series-grouped holdout; no tuning on it and no in-sample residual reuse.

    prop_lines: rows of dota.prop_line_snapshots when that table exists (None otherwise);
    then probabilities are scored at real PrizePicks lines, else at clearly labelled
    synthetic lines (player's own pre-forecast median)."""
    series={}
    for e in examples:
        series.setdefault(e['series_id'],timestamp(e['started_at']))
    ordered=sorted(series,key=series.get)
    if len(ordered)<20:
        raise ValueError('at least 20 eligible series required')
    boundary=series[ordered[int(len(ordered)*.7)]]
    train=[e for e in examples if series[e['series_id']]<boundary and timestamp(e['available_at'])<boundary]
    test=[e for e in examples if series[e['series_id']]>=boundary]
    test = _park(examples, test)
    artifact=fit(train)
    train, test = _after_fit(train, test)
    scored=[]
    for e in test:
        pred=predict_map(artifact,e['facts'])
        baseline=[e['facts']['values']['player_'+s] for s in STATS]
        scored.append({**e,'prediction':pred,'baseline':baseline,
                       'residual':[a-b for a,b in zip(e['target'],pred)]})
    metrics={}
    for i,stat in enumerate(STATS):
        metrics[stat]={'candidate_mae':float(np.mean([abs(e['target'][i]-e['prediction'][i]) for e in scored])),
                       'baseline_mae':float(np.mean([abs(e['target'][i]-e['baseline'][i]) for e in scored if e['baseline'][i] is not None])),
                       'bias':float(np.mean([e['prediction'][i]-e['target'][i] for e in scored]))}
        team=[e for e in scored if e.get('team_layer')]
        if team:
            metrics[stat]['team_layer_mae']=float(np.mean([abs(e['target'][i]-e['team_layer']['means'][i]) for e in team]))
            metrics[stat]['team_layer_bias']=float(np.mean([e['team_layer']['means'][i]-e['target'][i] for e in team]))
            # candidate_mae covers every scored row, team_layer_mae only rows with a team
            # layer: compare the two models only on the shared rows.
            cand=float(np.mean([abs(e['target'][i]-e['prediction'][i]) for e in team]))
            metrics[stat]['common']={'n':len(team),'candidate_mae':cand,'team_layer_mae':metrics[stat]['team_layer_mae'],
                                     'paired_mae_diff':cand-metrics[stat]['team_layer_mae']}
    return artifact,scored,{'train_series':len({e['series_id'] for e in train}),
                           'test_series':len({e['series_id'] for e in test}),'boundary':boundary.isoformat(),
                           'metrics':metrics,'line_evaluation':line_evaluation(artifact,scored,prop_lines),
                           'release_allowed':False,
                           'reason':'Development comparison only; prospective calibration required. Nothing is promoted.'}
