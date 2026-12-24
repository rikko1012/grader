"""Behavioral defense against automated / AI-powered cyber attacks (2026-12-22).

Aligned with Cloudflare's "Defending against AI-powered cyber attacks" (2026-12-22):
- Short-circuits high-confidence automated reconnaissance / scanner probes (/.env, /.git,
  /wp-login.php, /phpmyadmin, traversal) without touching disk, DB, or upstream APIs.
- Tracks aggregate per-IP behavior over a multi-minute sliding window (5 min) instead of
  judging single requests in isolation:
    * Auth / admin brute-force bursts (401 / 403)
    * Multi-path endpoint enumeration sweeps (404 across many distinct paths)
    * Repeated recon-signature strikes
- Automatically places abusive IPs into a temporary 429 cooldown with Retry-After while
  leaving normal member traffic (200/304) and /health untouched.

Controlled by SCOUT_AI_SHIELD=1 (in server.DEFAULT_ON; set SCOUT_AI_SHIELD=0 to disable).
"""
import os
import sys
import threading
import time
from collections import deque

FLAG = "SCOUT_AI_SHIELD"
WINDOW_S = 300.0            # 5-minute behavioral observation window
COOLDOWN_S = 300.0          # 5-minute automatic cooldown on threshold breach
MAX_TRACKED_IPS = 20000     # bounded memory ceiling

RECON_STRIKE_LIMIT = 5      # 5 recon probes in 5 min -> cooldown
AUTH_FAIL_LIMIT = 12        # 12 x 401/403 in 5 min -> cooldown
ENUM_404_LIMIT = 30         # 30 x 404s across >= 10 distinct paths in 5 min -> cooldown
ENUM_DISTINCT_PATHS = 10

_RECON_EXACT = frozenset({
    "/.env", "/.env.local", "/.env.production", "/.env.backup",
    "/.git", "/.git/config", "/.git/head", "/.gitignore",
    "/.aws/credentials", "/.ssh/id_rsa", "/.htpasswd", "/.htaccess",
    "/wp-login.php", "/xmlrpc.php", "/phpinfo.php", "/config.php",
    "/etc/passwd", "/hnap1", "/hnap1/",
})
_RECON_PREFIXES = (
    "/.env.", "/.git/", "/.aws/", "/.ssh/", "/.svn/", "/.hg/",
    "/wp-admin", "/wp-content/", "/wp-includes/",
    "/phpmyadmin", "/pma/", "/cgi-bin/", "/actuator",
    "/vendor/phpunit", "/boaform/",
)
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})

_LOCK = threading.Lock()
_STATE = {}                 # ip -> {"blocked_until": float, "recon": deque, "auth": deque, "nf": deque[(t, path)]}
_COUNTERS = {"blocks": 0, "recon_drops": 0}


def enabled():
    return os.environ.get(FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def reset():
    with _LOCK:
        _STATE.clear()
        _COUNTERS["blocks"] = 0
        _COUNTERS["recon_drops"] = 0


def is_recon_path(path):
    """True for high-confidence automated scanner / exploit-probe paths."""
    raw = str(path or "")
    low = raw.lower()
    if ".." in low or "%2e%2e" in low or "\x00" in low or "%00" in low:
        return True
    if low in _RECON_EXACT:
        return True
    return any(low.startswith(p) for p in _RECON_PREFIXES)


def _note():
    """One log line per block, without the address (server logs hold no visitor addresses)."""
    sys.stderr.write(f"  ai_shield: an address was put in cooldown (total {_COUNTERS['blocks']})\n")


def _prune(dq, cutoff):
    while dq and dq[0] < cutoff:
        dq.popleft()


def _prune_pairs(dq, cutoff):
    while dq and dq[0][0] < cutoff:
        dq.popleft()


def _bucket(ip, now):
    if len(_STATE) >= MAX_TRACKED_IPS and ip not in _STATE:
        # Evict expired entries first; if still full, clear oldest half
        expired = [k for k, v in _STATE.items()
                   if v["blocked_until"] <= now and not v["recon"] and not v["auth"] and not v["nf"]]
        for k in expired:
            _STATE.pop(k, None)
        if len(_STATE) >= MAX_TRACKED_IPS:
            _STATE.clear()
    st = _STATE.get(ip)
    if st is None:
        st = {"blocked_until": 0.0, "recon": deque(), "auth": deque(), "nf": deque()}
        _STATE[ip] = st
    return st


# Always answered, never counted: Render's health check, and the look from GitHub (scripts/site_watch_outside.py). GitHub's machines share
# their addresses with everybody who runs a scanner there, and a look that is refused would be told as "the watch does not answer".
OPEN = ("/health", "/health/watch")


def check(ip, path, now=None, *, allow_loopback=False):
    """Pre-dispatch behavioral check.

    Returns (allowed: bool, retry_after_s: int, reason: str).
    - (True, 0, "") -> allow request
    - (False, retry_after, "cooldown") -> return 429 Too Many Requests + Retry-After
    - (False, 0, "recon") -> short-circuit with 404 (avoid disk/DB/upstream work)
    """
    if not ip or path in OPEN or (not allow_loopback and ip in _LOOPBACK):
        return True, 0, ""
    now = time.time() if now is None else float(now)
    cutoff = now - WINDOW_S
    with _LOCK:
        st = _STATE.get(ip)
        if st is not None and st["blocked_until"] > now:
            return False, max(1, int(st["blocked_until"] - now) + 1), "cooldown"
        if is_recon_path(path):
            st = _bucket(ip, now)
            _prune(st["recon"], cutoff)
            st["recon"].append(now)
            _COUNTERS["recon_drops"] += 1
            if len(st["recon"]) >= RECON_STRIKE_LIMIT:
                st["blocked_until"] = now + COOLDOWN_S
                _COUNTERS["blocks"] += 1
                _note()
                return False, int(COOLDOWN_S), "cooldown"
            return False, 0, "recon"
    return True, 0, ""


def record_status(ip, path, status, now=None, *, allow_loopback=False):
    """Post-response behavioral accounting for 401/403/404 bursts over the 5-min window."""
    if status not in (401, 403, 404) or not ip or path in OPEN or (not allow_loopback and ip in _LOOPBACK):
        return
    now = time.time() if now is None else float(now)
    cutoff = now - WINDOW_S
    with _LOCK:
        st = _bucket(ip, now)
        if st["blocked_until"] > now:
            return
        if status in (401, 403):
            _prune(st["auth"], cutoff)
            st["auth"].append(now)
            if len(st["auth"]) >= AUTH_FAIL_LIMIT:
                st["blocked_until"] = now + COOLDOWN_S
                _COUNTERS["blocks"] += 1
                _note()
        elif status == 404:
            _prune_pairs(st["nf"], cutoff)
            st["nf"].append((now, str(path or "")[:120]))
            if len(st["nf"]) >= ENUM_404_LIMIT:
                distinct = len({p for _, p in st["nf"]})
                if distinct >= ENUM_DISTINCT_PATHS:
                    st["blocked_until"] = now + COOLDOWN_S
                    _COUNTERS["blocks"] += 1
                    _note()


def stats(now=None):
    now = time.time() if now is None else float(now)
    with _LOCK:
        active = sum(1 for v in _STATE.values() if v["blocked_until"] > now)
        return {
            "enabled": enabled(),
            "tracked_ips": len(_STATE),
            "active_blocks": active,
            "total_blocks": _COUNTERS["blocks"],
            "total_recon_drops": _COUNTERS["recon_drops"],
        }
