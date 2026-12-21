"""grades-nhl-1220: NHL letters only for markets that passed the walk-forward test nhl-g-1220 at real offered lines.

The pass table is gradecore/nhl_grades_1220.json, written by scripts/nhl_grades_wf_1220.py (4th argument) from passing_L of
the committed evidence gradecore/reports/nhl_grades_wf_1220.json; gradecore/tests/test_nhl_grades_1220.py checks the two agree.
A market enters passing_L only when it passes the frozen protocol gradecore/nhl_grades_protocol_1220.md AND the admission
guards of gradecore/nhl_grades_protocol_1220_addendum.md (Over/Under balance, stated chance within 5 points of the won rate,
every pre-start revision also clears 54.2%). A cohort is authorised only when it matches a passing entry EXACTLY: platform,
stat, full-game scope, standard variant, and the model version AND model artifact sha256 the table was scored with. Anything
else falls through to the unchanged NS-REL-3 path in new_sports_policy (fail closed). The entry's min_chance (the tested
band) is the lowest chance that may carry a letter; below it the row reads Lean, 0U.

Switch: SPORTS_NHL_GRADES, ON by default; 0 / false / no / off turns the whole gate off (NHL back to the NS-REL-3 path only).
Result on 2026-12-20: zero markets passed (44 games), so the table is empty and no NHL row gets a letter from this gate today.
Nothing here imports sports code. The table is parsed once per process and re-read only when the file changes: one stat()
per call (as the NS-REL-3 artifact check).
"""
import json
import os
from pathlib import Path

FLAG = "SPORTS_NHL_GRADES"
POLICY = "nhl-g-1220"
TABLE = Path(__file__).with_name("nhl_grades_1220.json")
SCHEMA = "nhl-grades-pass-1"
_cache = {"key": None, "doc": None}


def enabled(env=None):
    env = os.environ if env is None else env
    return str(env.get(FLAG, "1")).strip().lower() not in ("0", "false", "no", "off")


def _version(p):
    """One identity for the parsed pass table and the encoded NHL board.

    A replacement may preserve both byte length and modification time.
    A missing file must not reuse the last successful read's key.
    """
    try:
        st = p.stat()
    except OSError:
        return None
    return str(p), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size


def board_key(env=None):
    return (True, _version(TABLE)) if enabled(env) else (False, None)


def table(path=None):
    """The pass table, or None when missing / unreadable / not this schema."""
    p = Path(path) if path else TABLE
    key = _version(p)
    if key is None or key[-1] > 1024 * 1024:
        return None
    hit = _cache.copy()
    if key == hit["key"]:
        return hit["doc"]
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return None
    except ValueError:
        doc = None
    if key != _version(p):
        return None  # rotated during the read
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        doc = None
    _cache.update(key=key, doc=doc)
    return doc


def entry(model_version, *, platform=None, variant=None, stat=None, scope=None, model_artifact_sha256=None, env=None, path=None):
    """The passing entry for this exact NHL cohort, or None. Never raises."""
    try:
        if not enabled(env):
            return None
        doc = table(path)
        if not doc or doc.get("model_version") != model_version or doc.get("model_artifact_sha256") != model_artifact_sha256 \
                or scope != doc.get("scope") or variant != doc.get("variant"):
            return None
        for e in doc.get("passing") or ():
            if isinstance(e, dict) and e.get("platform") == platform and e.get("stat") == stat:
                mc = e.get("min_chance")
                if isinstance(mc, (int, float)) and not isinstance(mc, bool) and 0.5 <= mc < 1:
                    return {"platform": platform, "stat": stat, "min_chance": float(mc)}
        return None
    except Exception:                                   # noqa: BLE001 - malformed input fails closed
        return None


def status(model_version, env=None, **cohort_kw):
    """new_sports_policy.status for NHL: letters for a passing cohort, else None (caller falls through)."""
    e = entry(model_version, env=env, **cohort_kw)
    if e is None:
        return None
    return {"policy": POLICY, "letters": True, "reasons": [], "min_chance": e["min_chance"]}
