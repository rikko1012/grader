"""Behavioral AI-attack shield & response-header hardening tests (2026-12-22)."""
import pytest

import ai_shield
import server
from tests.test_audit13_site import get, site  # noqa: F401


@pytest.fixture(autouse=True)
def _clean_shield():
    ai_shield.reset()
    yield
    ai_shield.reset()


def test_recon_probes_short_circuit_and_trigger_cooldown():
    ip = "203.0.113.10"
    t = 1000.0
    probes = ["/.env", "/.git/config", "/wp-login.php", "/phpmyadmin/index.php"]
    for i, p in enumerate(probes):
        ok, retry, reason = ai_shield.check(ip, p, now=t + i)
        assert not ok and reason == "recon" and retry == 0

    # 5th recon probe triggers 5-minute cooldown
    ok, retry, reason = ai_shield.check(ip, "/api/../../etc/passwd", now=t + 10)
    assert not ok and reason == "cooldown" and retry == int(ai_shield.COOLDOWN_S)

    # Subsequent legitimate request from the same abusive IP stays blocked until cooldown expires
    ok, retry, reason = ai_shield.check(ip, "/sports", now=t + 20)
    assert not ok and reason == "cooldown" and retry > 0

    # /health is never blocked
    ok, retry, reason = ai_shield.check(ip, "/health", now=t + 20)
    assert ok and reason == ""

    # After cooldown expires, traffic is allowed again
    ok, retry, reason = ai_shield.check(ip, "/sports", now=t + 10 + ai_shield.COOLDOWN_S + 1)
    assert ok and reason == ""


def test_auth_bruteforce_burst_triggers_cooldown():
    ip = "203.0.113.20"
    t = 2000.0
    for i in range(ai_shield.AUTH_FAIL_LIMIT - 1):
        ai_shield.record_status(ip, "/api/admin/audit", 401, now=t + i)
    ok, _, _ = ai_shield.check(ip, "/api/admin/audit", now=t + 20)
    assert ok

    # Crossing AUTH_FAIL_LIMIT enters cooldown
    ai_shield.record_status(ip, "/api/admin/audit", 403, now=t + 21)
    ok, retry, reason = ai_shield.check(ip, "/api/admin/audit", now=t + 22)
    assert not ok and reason == "cooldown" and retry > 0


def test_404_sweep_requires_distinct_paths_to_block():
    t = 3000.0
    # Repeated 404 on a single path does NOT trigger enumeration block
    ip_single = "203.0.113.30"
    for i in range(ai_shield.ENUM_404_LIMIT + 5):
        ai_shield.record_status(ip_single, "/api/missing-one", 404, now=t + i)
    ok, _, _ = ai_shield.check(ip_single, "/sports", now=t + 50)
    assert ok

    # Sweeping across >= 10 distinct missing paths DOES trigger cooldown
    ip_sweep = "203.0.113.31"
    for i in range(ai_shield.ENUM_404_LIMIT):
        ai_shield.record_status(ip_sweep, f"/api/probe-{i % 15}", 404, now=t + i)
    ok, retry, reason = ai_shield.check(ip_sweep, "/sports", now=t + 50)
    assert not ok and reason == "cooldown" and retry > 0


def test_server_hides_version_banner_and_sets_permissions_policy(site):
    h = get("/health")
    hdrs = dict(h.sent)
    assert h.code == 200
    assert h.version_string() == "PropGrader"
    assert hdrs.get("Permissions-Policy") == "geolocation=(), microphone=(), camera=(), payment=()"
    assert "SCOUT_AI_SHIELD" in server.DEFAULT_ON
    assert "SCOUT_HSTS" in server.DEFAULT_ON


def test_cooldown_never_stops_a_member_or_the_sign_in_pages(site, monkeypatch, capsys):
    """An address can be a phone network, a campus or a proxy: one stranger's failures must not lock out the members behind it."""
    import whop_auth
    monkeypatch.setenv("SCOUT_AI_SHIELD", "1")
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": "user_9", "name": "", "ok": True} if v == "good" else None)
    ip = "203.0.113.40"
    for _ in range(ai_shield.AUTH_FAIL_LIMIT):
        ai_shield.record_status(ip, "/admin/x", 401)
    err = capsys.readouterr().err
    assert err.count("put in cooldown") == 1 and ip not in err            # one line per block, never the address
    fwd = {"X-Forwarded-For": ip}
    good = dict(fwd, Cookie=f"{whop_auth.COOKIE}=good")
    assert get("/no-such-page", headers=fwd).code == 429                  # a stranger behind it waits
    assert get("/no-such-page", headers=dict(fwd, Cookie=f"{whop_auth.COOKIE}=bad")).code == 429
    assert get("/no-such-page", headers=good).code != 429                 # a member never does
    assert get("/auth/me", headers=fwd).code != 429                       # nor does someone signing back in
    assert get("/.env", headers=good).code in (404, 429)                  # probe paths stay refused, member or not


def test_member_check_reads_this_requests_cookie(site, monkeypatch):
    """A reused proxy connection keeps the handler: the previous visitor's session must not exempt the next one."""
    import whop_auth
    from tests.test_audit13_site import H
    monkeypatch.setattr(whop_auth, "enabled", lambda: True)
    monkeypatch.setattr(whop_auth, "session", lambda v: {"user": "user_9"} if v == "good" else None)
    h = H("/sports", headers={})
    h._sess = {"user": "user_9"}
    assert h._shield_exempt("cooldown") is False
