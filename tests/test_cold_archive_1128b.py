"""storage-1128b: zero-loss trim of role_snapshots.jsonl (cold_archive.py).

The archive bytes come from the existing E1/E2 routes (whitelisted name) and must equal the server digest. The trim:
- is a dry run by default and refuses on any hash, line, inode or boundary mismatch;
- keeps the last lines byte-identical, so roles._last_snapshot() is unchanged;
- runs only while the unlocked roles writer is quiet (today's line written, not recent, not near UTC midnight);
- checks free disk for the tail copy;
- is idempotent;
- is crash-safe at every step (a void entry when the swap never happened);
- never loses a line appended during the cut (refused before the swap, or moved by the backstop after it).
Archive + live always rebuild the original bytes. The admin route lists archived days. 700 HTTP calls at once never 5xx."""
import hashlib
import http.client
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import pytest

import cold_archive as ca
import roles
import storage_ops as so

ADMIN = "R" * 40
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def day_line(d, at=None, pad=3000):
    at = at or (datetime.fromisoformat(d) + timedelta(hours=0, minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rec = {"day": d, "at": at, "players": {f"p{d}": [{"awp_share": 0.3, "pad": "x" * pad}]}, "weapon_kills": None}
    return (json.dumps(rec, default=str) + "\n").encode()


def history(last=NOW.date(), days=40, last_at=None):
    out = b""
    for i in range(days, 0, -1):
        out += day_line((last - timedelta(days=i)).isoformat())
    return out + day_line(last.isoformat(), at=last_at)


@pytest.fixture
def data(monkeypatch, tmp_path):
    live = tmp_path / "role_snapshots.jsonl"
    monkeypatch.setattr(roles, "SNAP", live)
    monkeypatch.setattr(ca, "TRIM_FREE_MARGIN", 0)
    monkeypatch.setattr(ca, "STATS", {k: 0 for k in ca.STATS})
    monkeypatch.setattr(ca, "_step", lambda name: None)
    monkeypatch.setattr(ca.time, "sleep", lambda s: None)
    return tmp_path


def write(data, blob):
    p = data / "role_snapshots.jsonl"
    p.write_bytes(blob)
    return p


def body_for(p, keep_lines=3, **kw):
    blob = p.read_bytes()
    starts = [0] + [i + 1 for i, c in enumerate(blob) if c == 10][:-1]
    n = starts[-keep_lines]
    return dict({"archived_bytes": n, "sha256": hashlib.sha256(blob[:n]).hexdigest(), "lines": blob[:n].count(b"\n"),
                 "inode": os.stat(p).st_ino}, **kw)


def via_e1_e2(p, keep_tail):
    """Download the way download_verify.py does: E1 digest for a kept tail, E2 ranges re-hashed."""
    st, dg = so.file_digest({"name": ca.NAME, "keep_tail": str(keep_tail)})
    assert st == 200, dg
    got, off = b"", 0
    while off < dg["end"]:
        st, b, hdr = so.file_range({"name": ca.NAME, "offset": str(off), "length": str(min(so.RANGE_MAX, dg["end"] - off)),
                                    "inode": str(dg["inode"])})
        assert st == 200 and hdr["X-Sha256"] == hashlib.sha256(b).hexdigest()
        got += b
        off += len(b)
    assert hashlib.sha256(got).hexdigest() == dg["sha256"] and got.count(b"\n") == dg["lines"]
    return got, dg


def test_download_trim_restore_round_trip_and_roles_reads_unchanged(data):
    blob = history()
    p = write(data, blob)
    last0 = roles._last_snapshot()
    archive, dg = via_e1_e2(p, keep_tail=len(day_line(NOW.date().isoformat())) * 3)
    body = {"archived_bytes": dg["end"], "sha256": dg["sha256"], "lines": dg["lines"], "inode": dg["inode"]}
    st, dry = ca.trim(dict(body), now=NOW)                               # no dry_run key: a dry run
    assert st == 200 and dry["dry_run"] is True and p.read_bytes() == blob and not ca.manifest_path().exists()
    assert dry["first_day"] == (NOW.date() - timedelta(days=40)).isoformat() and dry["would_free_bytes"] == dg["end"]
    st, res = ca.trim(dict(body, dry_run=False), now=NOW)
    assert st == 200 and res["dry_run"] is False and res["late_bytes"] == 0, res
    assert archive + p.read_bytes() == blob                              # zero loss: archive + live = original, exactly
    assert roles._last_snapshot() == last0                               # the only live reader sees the same last line
    assert p.read_bytes().endswith(blob[-len(day_line(NOW.date().isoformat())):])
    e = ca.applied_entries()[0]
    assert (e["sha256"], e["archived_bytes"], e["lines"], e["history_offset"]) == (dg["sha256"], dg["end"], dg["lines"], 0)
    assert e["tail_sha256"] == hashlib.sha256(p.read_bytes()).hexdigest() and e["old_inode"] == dg["inode"]
    assert ca.status()["archived"][0]["last_day"] == e["last_day"]
    # idempotent: the same body again changes nothing
    st, again = ca.trim(dict(body, dry_run=False), now=NOW)
    assert st == 200 and again["already_applied"] is True and archive + p.read_bytes() == blob
    assert len(ca.read_manifest()[0]) == 1
    # the writer still appends the next day normally after the cut
    with open(p, "ab") as f:
        f.write(day_line((NOW.date() + timedelta(days=1)).isoformat()))
    assert roles._last_snapshot() != last0


@pytest.mark.parametrize("change", ["sha", "lines", "inode", "boundary", "keeps_too_little"])
def test_any_mismatch_is_refused_and_nothing_changes(data, change):
    blob = history()
    p = write(data, blob)
    b = body_for(p, dry_run=False)
    if change == "sha":
        b["sha256"] = "0" * 64
    elif change == "lines":
        b["lines"] += 1
    elif change == "inode":
        b["inode"] += 1
    elif change == "boundary":
        b["archived_bytes"] -= 1
        b["sha256"] = hashlib.sha256(blob[:b["archived_bytes"]]).hexdigest()
        b["lines"] = blob[:b["archived_bytes"]].count(b"\n")
    else:
        b = body_for(p, keep_lines=1, dry_run=False)                     # would leave only the last line
    st, res = ca.trim(b, now=NOW)
    assert st == 409, res
    assert p.read_bytes() == blob and not ca.manifest_path().exists() and not ca._tmp().exists()


@pytest.mark.parametrize("case", ["not_today", "too_recent", "near_midnight"])
def test_the_cut_waits_for_a_quiet_writer(data, case):
    now = NOW
    if case == "not_today":
        blob = history(last=NOW.date() - timedelta(days=1))              # today's line not written: the writer may append
    elif case == "too_recent":
        blob = history(last_at=(NOW - timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ"))
    else:
        blob = history()
        now = NOW.replace(hour=23, minute=50)
    p = write(data, blob)
    st, res = ca.trim(body_for(p, dry_run=False), now=now)
    assert st == 409 and "writer not quiet" in res["error"], res
    assert p.read_bytes() == blob and not ca.manifest_path().exists()


def test_not_enough_free_disk_for_the_tail_copy(data, monkeypatch):
    blob = history()
    p = write(data, blob)
    monkeypatch.setattr(ca.shutil, "disk_usage", lambda path: type("U", (), {"free": 10})())
    st, res = ca.trim(body_for(p, dry_run=False), now=NOW)
    assert st == 409 and "free disk" in res["error"] and p.read_bytes() == blob


@pytest.mark.parametrize("crash_at", ["before_manifest", "before_replace"])
def test_a_crash_at_each_step_keeps_every_byte_and_the_next_call_finishes(data, monkeypatch, crash_at):
    blob = history()
    p = write(data, blob)
    b = body_for(p, dry_run=False)

    def boom(name):
        if name == crash_at:
            raise RuntimeError("crash at " + name)
    monkeypatch.setattr(ca, "_step", boom)
    with pytest.raises(RuntimeError):
        ca.trim(b, now=NOW)
    assert p.read_bytes() == blob and not ca._tmp().exists()            # the temp copy is removed, the file untouched
    monkeypatch.setattr(ca, "_step", lambda name: None)
    if crash_at == "before_replace":                                     # manifest line written, swap not done
        assert [e["kind"] for e in ca.read_manifest()[0]] == ["manual_trim"]
        assert ca.reconcile() == [] and [e["kind"] for e in ca.read_manifest()[0]] == ["manual_trim", "void"]
    st, res = ca.trim(b, now=NOW)
    assert st == 200 and res["dry_run"] is False
    assert blob[:b["archived_bytes"]] + p.read_bytes() == blob
    assert len(ca.applied_entries()) == 1


def test_a_stale_temp_file_from_a_crash_is_removed(data):
    blob = history()
    p = write(data, blob)
    ca._tmp().write_bytes(blob[-100:])
    st, res = ca.trim(body_for(p), now=NOW)
    assert st == 200 and not ca._tmp().exists() and p.read_bytes() == blob


def test_a_line_appended_before_the_swap_is_refused_and_kept(data, monkeypatch):
    blob = history()
    p = write(data, blob)
    extra = day_line("2026-11-29", at="2026-11-29T11:59:00Z")

    def append(name):
        if name == "before_replace":
            with open(p, "ab") as f:
                f.write(extra)
    monkeypatch.setattr(ca, "_step", append)
    st, res = ca.trim(body_for(p, dry_run=False), now=NOW)
    assert st == 409 and "changed during the cut" in res["error"]
    assert p.read_bytes() == blob + extra and not ca._tmp().exists()
    monkeypatch.setattr(ca, "_step", lambda name: None)
    assert ca.reconcile() == []                                          # the entry is voided: bytes are all live


@pytest.mark.skipif(os.name != "posix", reason="Windows cannot replace an open file; production (Render) is Linux")
def test_a_line_appended_to_the_old_file_after_the_swap_is_moved_to_the_new_one(data, monkeypatch):
    blob = history()
    p = write(data, blob)
    extra = day_line("2026-11-29", at="2026-11-29T11:59:30Z")
    held = {}

    def hook(name):
        if name == "before_replace":
            held["f"] = open(p, "ab")                                   # a writer that opened the OLD path before the swap
        if name == "after_replace":
            held["f"].write(extra)
            held["f"].flush()
            held["f"].close()
    monkeypatch.setattr(ca, "_step", hook)
    b = body_for(p, dry_run=False)
    st, res = ca.trim(b, now=NOW)
    assert st == 200 and res["late_bytes"] == len(extra), res
    assert blob[:b["archived_bytes"]] + p.read_bytes() == blob + extra   # nothing lost; the late line is at the end
    late = [e for e in ca.read_manifest()[0] if e["kind"] == "late"]
    assert late and late[0]["sha256"] == hashlib.sha256(extra).hexdigest()


def test_a_live_file_matching_neither_is_refused(data):
    blob = history()
    p = write(data, blob)
    ca.trim(body_for(p, dry_run=False), now=NOW)
    p.write_bytes(b'{"day": "x"}\n')                                     # someone replaced the file by hand
    st, res = ca.trim({"archived_bytes": 1, "sha256": "0" * 64, "lines": 1, "inode": 1, "dry_run": False}, now=NOW)
    assert st == 409 and "manual check" in res["error"] and p.read_bytes() == b'{"day": "x"}\n'


# ---------------------------------------------------------------- HTTP: admin only, archived days listed, 700 at once

@pytest.fixture
def http_srv(data, monkeypatch):
    import server
    monkeypatch.setattr(server, "ADMIN_TOKEN", ADMIN)
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    monkeypatch.setattr(ca, "_clock", lambda: NOW)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, token=True):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    h = {"X-Admin-Token": ADMIN} if token else {}
    if body is not None:
        body = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    out = (r.status, r.read())
    c.close()
    return out


def test_http_routes_admin_only_and_archived_days_listed(http_srv, data):
    blob = history()
    p = write(data, blob)
    b = body_for(p, dry_run=False)
    assert call(http_srv, "POST", "/admin/storage/role_trim", b, token=False)[0] == 403
    assert call(http_srv, "GET", "/admin/storage/role_status", token=False)[0] == 403
    assert call(http_srv, "GET", "/admin/role_snapshots", token=False)[0] in (403, 404)   # not served without the token (existing)
    assert p.read_bytes() == blob
    st, out = call(http_srv, "POST", "/admin/storage/role_trim", dict(b, dry_run=None))
    assert st == 200 and json.loads(out)["dry_run"] is True and p.read_bytes() == blob
    st, out = call(http_srv, "POST", "/admin/storage/role_trim", b)
    assert st == 200 and blob[:b["archived_bytes"]] + p.read_bytes() == blob
    st, out = call(http_srv, "GET", "/admin/role_snapshots")
    d = json.loads(out)
    first = (NOW.date() - timedelta(days=40)).isoformat()
    assert st == 200 and d["archived"][0]["first_day"] == first and d["days"][-1] == NOW.date().isoformat()
    st, out = call(http_srv, "GET", "/admin/role_snapshots?day=" + first)
    assert st == 200 and json.loads(out)["archived"]["seq"] == 1
    st, out = call(http_srv, "GET", "/admin/role_snapshots?day=" + NOW.date().isoformat())
    assert json.loads(out)["day"] == NOW.date().isoformat()
    st, out = call(http_srv, "GET", "/admin/storage/role_status")
    assert st == 200 and json.loads(out)["manifest"]["applied"] == 1
    st, out = call(http_srv, "GET", "/admin/storage/file_digest?name=role_archive/manifest.jsonl")
    assert st == 200 and json.loads(out)["lines"] == 1


def test_700_at_once_with_a_trim_in_the_middle_no_5xx_no_loss(http_srv, data):
    blob = history(days=60)
    p = write(data, blob)
    b = body_for(p, dry_run=False)
    paths = ["/admin/storage/role_status", "/admin/storage/file_digest?name=role_snapshots.jsonl",
             "/admin/storage/file_range?name=role_snapshots.jsonl&offset=0&length=65536", "/admin/role_snapshots", "/health"]

    def one(i):
        if i == 350:
            return call(http_srv, "POST", "/admin/storage/role_trim", b)[0]
        return call(http_srv, "GET", paths[i % len(paths)], token=(i % 10 != 9))[0]
    with ThreadPoolExecutor(max_workers=700) as ex:
        codes = list(ex.map(one, range(700)))
    assert not [c for c in codes if c >= 500], ({c: codes.count(c) for c in set(codes)},
                                                [(i, "POST trim" if i == 350 else paths[i % len(paths)]) for i, c in enumerate(codes) if c >= 500])
    if codes[350] != 200:            # 429 busy with a read / 409 swap failed (Windows: file open by a reader): retried
        assert codes[350] in (409, 429)
        assert call(http_srv, "POST", "/admin/storage/role_trim", b)[0] == 200
    assert blob[:b["archived_bytes"]] + p.read_bytes() == blob


def test_a_failed_swap_is_a_409_with_nothing_changed_and_a_retry_completes(data, monkeypatch):
    blob = history()
    p = write(data, blob)
    b = body_for(p, dry_run=False)
    real = ca.os.replace

    def deny(src, dst):
        raise PermissionError("file in use")
    monkeypatch.setattr(ca.os, "replace", deny)
    st, res = ca.trim(b, now=NOW)
    assert st == 409 and "nothing changed" in res["error"]
    assert p.read_bytes() == blob and not ca._tmp().exists()
    monkeypatch.setattr(ca.os, "replace", real)
    st, res = ca.trim(b, now=NOW)
    assert st == 200 and blob[:b["archived_bytes"]] + p.read_bytes() == blob
    assert [e["kind"] for e in ca.read_manifest()[0]] == ["manual_trim", "void", "manual_trim"]
    assert len(ca.applied_entries()) == 1


def test_reading_one_line_is_bounded_and_never_reads_the_whole_range(data, monkeypatch):
    blob = b"".join(day_line((NOW.date() - timedelta(days=i)).isoformat(), pad=600_000) for i in range(30, -1, -1))  # ~18 MB
    p = write(data, blob)
    reads = []
    real_open = open

    class Spy:
        def __init__(self, f):
            self.f = f

        def read(self, n=-1):
            reads.append(n)
            return self.f.read(n)

        def __getattr__(self, k):
            return getattr(self.f, k)
    with real_open(p, "rb") as f:
        ln, rec = ca._parse_line(Spy(f), 0, len(blob))
    assert rec["day"] == (NOW.date() - timedelta(days=30)).isoformat() and ln == blob[:blob.index(b"\n") + 1]
    assert max(reads) <= so.CHUNK and sum(reads) < len(blob)            # chunked, stops at the first newline
