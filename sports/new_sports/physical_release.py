"""Read per-cohort NS-REL-3 approvals for the five team sports. Summaries never authorise grades."""
import json
import os
import time
from pathlib import Path

from gradecore import new_sports_policy as policy
from gradecore import new_sports_protocol as protocol

from . import settle
from .valcod_release import STALE_S, STREAK_GAP_S, STREAK_K, STREAK_NEW, cohort_name

TAG = "physical-release-1221-v1"
SPORTS = ("cbb", "cfb", "nhl", "wnba", "mlb")
SWITCH = {s: "SCOUT_" + s.upper() + "_GRADES" for s in SPORTS}
RELEASE_SWITCH = "SCOUT_PHYSICAL_RELEASE"
ROOT_ENV = "_SCOUT_PHYSICAL_ROOT"
FOLDER = "physical-release-v1"
LOOKS = FOLDER + "-looks"
SUMMARY_MAX = 128 * 1024
_wall = time.time


def grades_on(sport, env=None):
    env = os.environ if env is None else env
    return sport in SPORTS and all(str(env.get(k, "1")).strip() == "1" for k in (RELEASE_SWITCH, SWITCH[sport]))


def _platform_on(platform, env=None):
    env = os.environ if env is None else env
    if platform not in settle.PLATFORMS:
        return False
    source = env.get("SCOUT_NEW_SPORTS_" + platform.upper(), env.get("SCOUT_NEW_SPORTS_HISTORY", "1"))
    return str(source).strip() == "1" and str(env.get("SCOUT_NEW_SPORTS_SHADOW", "1")).strip() == "1"


def artifact_path(root, sport, platform, variant, stat, scope):
    return Path(root) / FOLDER / (cohort_name(sport, platform, variant, stat, scope) + ".json")


def summary_path(root, sport):
    return Path(root) / f"{FOLDER}-{sport}-summary.json"


def read(root):
    """Bounded ops overview. Omit details, raw receipts, and oversized or unreadable summaries."""
    out = {}
    for sport in SPORTS:
        try:
            with summary_path(root, sport).open("rb") as f:
                raw = f.read(SUMMARY_MAX + 1)
            doc = json.loads(raw) if len(raw) <= SUMMARY_MAX else None
            if not isinstance(doc, dict) or doc.get("producer") != TAG or doc.get("sport", sport) != sport:
                continue
            cohorts, letters = doc.get("cohorts"), doc.get("letters_authorised")
            out[sport] = {k: doc[k] for k in ("state", "complete", "as_of", "evaluated_at", "cohorts_as_of")
                          if k in doc and isinstance(doc[k], (int, str, bool)) and len(str(doc[k])) <= 80}
            out[sport].update(cohort_count=len(cohorts) if isinstance(cohorts, dict) else 0,
                              letters_authorised=len(letters) if isinstance(letters, list) else 0)
            idx = doc.get("index")
            if isinstance(idx, dict):
                # Per-league receipts and shared archive segments are distinct. Never expose IDs or payloads.
                counters = {k: idx[k] for k in ("read", "live_remaining", "segments_read", "segments_remaining")
                            if type(idx.get(k)) is int and 0 <= idx[k] <= 2**63 - 1}
                if counters:
                    out[sport]["index"] = counters
        except (OSError, ValueError, RecursionError):
            continue
    return out


def _authority(path, st, now):
    """Require three independently spaced passing looks and both clocks to be fresh.
    Policy.grade / status separately validates the digest, exact model, cohort, sample and every threshold.
    """
    if not 0 <= now - st.st_mtime < STALE_S:
        return False
    try:
        doc = policy.load(path)
        if not doc or doc.get("producer") != TAG or doc.get("settle_rules") != settle.VERSION:
            return False
        at = protocol._t(doc["evaluated_at"]).timestamp()
        checks = doc["passing_looks"]
        settled = doc["counts"]["settled_offers"]
        return (0 <= now - at < STALE_S and isinstance(checks, list) and len(checks) == STREAK_K
                and type(settled) is int
                and all(type(t) is int and type(n) is int and 0 < t <= at and protocol.MIN_SETTLED <= n <= settled
                        for t, n in checks)
                and all(t1 - t0 >= STREAK_GAP_S and n1 - n0 >= STREAK_NEW
                        for (t0, n0), (t1, n1) in zip(checks, checks[1:])))
    except (KeyError, ValueError, TypeError, OSError, OverflowError, RecursionError):
        return False


def _root(root, env):
    if root is not None:
        return Path(root)
    if env.get(ROOT_ENV):
        return Path(env[ROOT_ENV])
    from .member import _default_root
    return _default_root()


def env_for(root, sport, offer, env=None):
    env = os.environ if env is None else env
    if sport not in SPORTS:
        return env
    art = (env.get(policy.ARTIFACT_ENV) or "").strip()
    if not grades_on(sport, env):
        off = {**env, policy.ARTIFACT_ENV: ""}
        if sport == "nhl":
            off["SPORTS_NHL_GRADES"] = "0"
        return off
    off = {**env, policy.ARTIFACT_ENV: ""} if art else env
    if not isinstance(offer, dict) or not _platform_on(offer.get("platform"), env):
        return off
    try:
        path = artifact_path(_root(root, env), sport, offer.get("platform"), offer.get("variant"),
                             offer.get("stat"), offer.get("scope"))
        try:
            st = path.stat()
        except FileNotFoundError:
            # A copied automatic approval cannot masquerade as an owner-named evaluation after withdrawal.
            if art and str((policy.load(art) or {}).get("producer", "")).startswith(("physical-release-", "valcod-release-")):
                return off
            return env
        if _authority(path, st, _wall()):
            return {**env, policy.ARTIFACT_ENV: str(path)}
    except (OSError, TypeError, ValueError, RecursionError):
        pass
    return off


def board_env(root, sport, env):
    return {**env, ROOT_ENV: str(root)} if sport in SPORTS else env


def board_key(root, sport, env):
    """Track even invalid files, since their presence suppresses owner fallback. A changed or expired file re-gates."""
    if sport not in SPORTS:
        return ()
    if not grades_on(sport, env):
        return (False,)
    inputs = tuple(_platform_on(p, env) for p in settle.PLATFORMS)
    files = []
    try:
        with os.scandir(_root(root, env) / FOLDER) as entries:
            for entry in entries:
                if entry.name.startswith(sport + ".") and entry.name.endswith(".json"):
                    st = entry.stat()
                    files.append((entry.name, st.st_mtime_ns, st.st_size, _authority(entry.path, st, _wall())))
    except FileNotFoundError:
        pass
    except OSError:
        return (True, inputs, "unavailable")
    return (True, inputs, tuple(sorted(files)))
