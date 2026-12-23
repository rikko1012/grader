"""One-process memory of perf.hs_pmf answers (2026-12-22), kept OUTSIDE perf.py.

perf.py is hashed into the CS2 model tag (picklog._model_version): editing it, even for speed alone, moves the tag and splits the live
record. This module changes no hashed file. install() replaces the module attribute perf.hs_pmf with a wrapper that calls the original
function once per exact set of arguments and hands every caller its own copy, so perf.hs_probs, the grader, the pick log, the simulator
and the cards (all call perf.hs_pmf through the module) get the same numbers bit for bit. Rollback: SCOUT_HS_CACHE=0 at start."""
import functools
import os

MAXSIZE = 2048


def enabled(env=None):
    return ((os.environ if env is None else env).get("SCOUT_HS_CACHE") or "1").strip().lower() not in ("0", "false", "off", "no")


def install(perf=None):
    """Wrap perf.hs_pmf once. -> True while the cache is in place."""
    if perf is None:
        import perf
    if hasattr(perf.hs_pmf, "hs_cache"):
        return True
    if not enabled():
        return False
    original, default_kappa = perf.hs_pmf, perf.HS_KAPPA

    @functools.lru_cache(maxsize=MAXSIZE, typed=True)           # typed: 30 and 30.0 are never the same entry
    def items(lam_kills, scope, hs_per_kill, kappa, c):
        return tuple(original(lam_kills, scope, hs_per_kill, kappa, c).items())

    @functools.wraps(original)
    def hs_pmf(lam_kills, scope, hs_per_kill, kappa=default_kappa, c=None):
        try:
            got = items(lam_kills, scope, hs_per_kill, kappa, c)
        except TypeError:                                       # an argument that cannot be a key: the original answers (or raises)
            return original(lam_kills, scope, hs_per_kill, kappa, c)
        return dict(got)
    hs_pmf.hs_cache, hs_pmf.original = items, original
    perf.hs_pmf = hs_pmf
    return True
