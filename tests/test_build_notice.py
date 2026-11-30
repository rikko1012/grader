"""New-version notice for open tabs (owner point 6, 2026-11-30): the server side. Every response carries the running build as
X-Scout-Build (headers only: shared bodies, ETags and 304s unchanged) and each member page carries the same id in its head with
web/scout-build.js inline, made once per page object. No commit set = no header and the page bytes exactly as before."""
import http.client
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer

import pytest

import server
import ui_v3

BUILD = "abc123def456"


@pytest.fixture
def srv(monkeypatch):
    for k in ("REQUIRE_WHOP", "RENDER", "RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "SCOUT_UPGRADE"):
        monkeypatch.delenv(k, raising=False)
    for name, val in (("_RESULTS", {}), ("_INFLIGHT", {}), ("_ENC_LOCKS", {}), ("_RES_BYTES", [0, 0.0]), ("_BUILD_MEMO", {})):
        monkeypatch.setattr(server, name, val)
    monkeypatch.setattr(server.whop_auth, "enabled", lambda: False)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def get(path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=20)
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, body
    yield get
    httpd.shutdown()
    httpd.server_close()


def test_no_commit_means_no_header_and_untouched_pages(srv, monkeypatch):
    monkeypatch.setattr(server, "BUILD_ID", "")
    raw = server.web_file("lol.html")
    assert server.build_stamp(raw) is raw
    assert server.page() is server._PAGE["data"]
    st, h, body = srv("/scout-ui.css")
    assert st == 200 and "x-scout-build" not in h
    st, h, body = srv("/", {"Accept": "text/html"})
    assert st == 200 and "x-scout-build" not in h and b"scout-build" not in body


def test_header_on_json_and_on_304_without_changing_the_etag(srv, monkeypatch):
    monkeypatch.setattr(server, "BUILD_ID", "")
    _, h0, b0 = srv("/scout-ui.css")
    monkeypatch.setattr(server, "BUILD_ID", BUILD)
    st, h, body = srv("/auth/me")                                       # a member JSON answer
    assert st == 200 and h["content-type"].startswith("application/json") and h["x-scout-build"] == BUILD
    st, h1, b1 = srv("/scout-ui.css")                                   # a shared body: same bytes, same ETag as with no build
    assert st == 200 and h1["x-scout-build"] == BUILD and h1["etag"] == h0["etag"] and b1 == b0
    st, h2, b2 = srv("/scout-ui.css", {"If-None-Match": h1["etag"]})
    assert st == 304 and b2 == b"" and h2["x-scout-build"] == BUILD and h2["etag"] == h1["etag"]
    st, h3, b3 = srv("/scout-ui.css", {"Accept-Encoding": "gzip"})       # the once-made gzip copy still travels
    assert st == 200 and h3.get("content-encoding") == "gzip" and h3["x-scout-build"] == BUILD
    st, h4, _ = srv("/no-such-thing")                                   # errors carry it too (nothing to compare on the page side)
    assert st == 404 and h4["x-scout-build"] == BUILD


def test_page_carries_the_build_once_per_page_object(srv, monkeypatch):
    monkeypatch.setattr(server, "BUILD_ID", BUILD)
    st, h, body = srv("/", {"Accept": "text/html"})
    assert st == 200 and h["x-scout-build"] == BUILD
    meta = f'<meta name="scout-build" content="{BUILD}">'.encode()
    assert body.count(meta) == 1 and body.count(b"window.scoutBuild") >= 1
    assert body.index(meta) < body.index(b"</head>")
    st, h2, body2 = srv("/", {"Accept": "text/html"})
    assert body2 == body and h2["etag"] == h["etag"]
    st, h3, _ = srv("/", {"Accept": "text/html", "If-None-Match": h["etag"]})
    assert st == 304 and h3["x-scout-build"] == BUILD
    # one bytes object per (page, build, script version): the upgrade / v3 memos and send_shared's ETag + gzip stay keyed on it
    raw = server.web_file("lol.html")
    a, b = server.build_stamp(raw), server.build_stamp(raw)
    assert a is b and a.count(meta) == 1
    assert server.page() is server.page()
    up = server.upgrade_page(a, "lol")
    assert up is server.upgrade_page(server.build_stamp(raw), "lol") and up.count(meta) == 1
    v3 = ui_v3.page(up, "lol")
    assert v3 is ui_v3.page(server.upgrade_page(server.build_stamp(raw), "lol"), "lol") and v3.count(meta) == 1


def test_the_build_sits_in_the_head_outside_the_lazy_classic_template(monkeypatch):
    monkeypatch.setattr(server, "BUILD_ID", BUILD)
    monkeypatch.setattr(server, "_BUILD_MEMO", {})
    monkeypatch.delenv("SCOUT_CLASSIC_LAZY", raising=False)
    out = server.upgrade_page(server.page(), "cs2")
    t = out.find(b'<template id="scout-classic">')
    assert t > 0 and 0 < out.find(b'<meta name="scout-build"') < out.find(b"</head>") < t
    assert out.count(b"window.scoutBuild = {") == 1


def test_a_new_build_is_a_new_page_body(monkeypatch):
    monkeypatch.setattr(server, "_BUILD_MEMO", {})
    raw = server.web_file("lol.html")
    monkeypatch.setattr(server, "BUILD_ID", "aaa111")
    a = server.build_stamp(raw)
    monkeypatch.setattr(server, "BUILD_ID", "bbb222")
    b = server.build_stamp(raw)
    assert a is not b and b'content="bbb222"' in b and b'content="aaa111"' not in b


def test_script_never_reloads_or_polls_by_itself():
    js = (server.WEB / "scout-build.js").read_text(encoding="utf-8")
    assert "</script" not in js                                         # it goes inline
    assert js.count("location.reload()") == 1 and "function refresh()" in js       # only the Refresh button reloads
    assert "setInterval" not in js and "confirm(" not in js and ".focus(" not in js
    assert "The Grader was updated. Refresh to get the latest version." in js
    for word in ("stake", "units", "+EV", "Bovada", "record"):
        assert word not in js.split("/* ---- the notice */")[1].split("function bars")[0], word


def test_rollback_switch_blanks_the_build():
    """SCOUT_BUILD_NOTICE=0 (review 2026-11-30): no header, no stamped page, no notice - without a revert."""
    commit = {"RENDER_GIT_COMMIT": "0123456789abcdef0123"}
    assert server.read_build_id(commit) == "0123456789ab"
    assert server.read_build_id({}) == ""
    for off in ("0", "off", "false", " 0 "):
        assert server.read_build_id({**commit, "SCOUT_BUILD_NOTICE": off}) == "", off
    assert server.read_build_id({**commit, "SCOUT_BUILD_NOTICE": "1"}) == "0123456789ab"


def test_switch_off_serves_pages_byte_for_byte(srv, monkeypatch):
    monkeypatch.setattr(server, "BUILD_ID", server.read_build_id({"RENDER_GIT_COMMIT": "abc123", "SCOUT_BUILD_NOTICE": "0"}))
    st, h, body = srv("/", {"Accept": "text/html"})
    assert st == 200 and "x-scout-build" not in h and b"scout-build" not in body
    st, h, _ = srv("/auth/me")
    assert st == 200 and "x-scout-build" not in h


def test_page_tests_ignore_a_host_commit(tmp_path):
    """A test run in a shell where Render set RENDER_GIT_COMMIT keeps the byte-for-byte page tests green (tests/conftest.py
    no_host_build): the stamp is for deployed pages, not for the test fixtures."""
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "RENDER_GIT_COMMIT": "0123456789abcdef0123"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp", str(tmp_path / "inner"),
                        "tests/test_upgrade_gate.py::test_flag_off_pages_are_the_files_byte_for_byte",
                        "tests/test_ui_v3_gate.py::test_flag_off_pages_are_unchanged_for_members_forged_cookies_and_signed_out"],
                       cwd=root, env=env, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    assert "2 passed" in r.stdout


def test_lazy_module_failures_reach_the_notice():
    """import() failures fire no 'error' event: both lazy loads tell the notice script from their catch (review 2026-11-30)."""
    up = (server.WEB / "upgrade.js").read_text(encoding="utf-8")
    hub = (server.WEB / "upgrade-hub.js").read_text(encoding="utf-8")
    i = up.index('await import("/upgrade/hub.js")')
    assert "window.scoutBuild?.assetFailed?.()" in up[i:i + 1200]
    j = hub.index("import('/upgrade/ev.js')")
    assert "window.scoutBuild?.assetFailed?.()" in hub[j:j + 1500]
