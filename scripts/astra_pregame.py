"""Replay one independently captured pregame comparison, with no network or writes.

Usage: python -m scripts.astra_pregame file.json (or "-" for stdin).
The JSON object contains "kind" and "context". See sports/model/ASTRA.md.
Only the process environment controls flags. A successful run means the supplied
evidence was usable, never that a projection improved or an entry is approved.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sports.model import correlation, edge_signals, universal_projector

MAX_INPUT = 1_048_576


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate key")
    return fields


def _finite(s):
    number = float(s)
    if not math.isfinite(number):
        raise ValueError("invalid number")
    return number


def run(request):
    edge_signals._fields(request, {"kind", "context"}, "invalid_request")
    ctx, kind = request["context"], request["kind"]
    if not isinstance(ctx, dict):
        raise ValueError("invalid_context")
    edge_signals._check_pregame(ctx)
    if kind == "slip":
        edge_signals._fields(ctx, {"legs", "observations", "as_of"}, "invalid_slip")
        result = correlation.correlated_slip_prob(**ctx)
    elif kind in ("projection", "edge"):
        target = ctx["target"]
        if kind == "projection" and "observations" not in ctx:
            raise ValueError("missing_player_history")
        fn = universal_projector.project_prop if kind == "projection" else edge_signals.evaluate_edge
        result = fn(target["sport"], target["stat"], target["line"], context=ctx)
    else:
        raise ValueError("unrecognized kind")
    if any(result.get(k) is not False for k in ("autobuild_eligible", "stake_allowed", "display_gradable")):
        raise ValueError("unexpected authority")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="One JSON receipt, or - for stdin")
    args = parser.parse_args(argv)
    try:
        if args.input == "-":
            data = sys.stdin.buffer.read(MAX_INPUT + 1)
        else:
            with Path(args.input).open("rb") as f:
                data = f.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            raise ValueError("size")
        request = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique,
                             parse_constant=_finite, parse_float=_finite)
        result = run(request)
        print(json.dumps(result, allow_nan=False, sort_keys=True))
        return 0 if result["available"] else 1
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, OSError, RecursionError):
        print('{"available":false,"reason":"invalid_or_unreadable_pregame_record"}')
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
