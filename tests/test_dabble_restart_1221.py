"""Dabble recovery uses only the repo's saved public feed. No provider access."""
import gzip
import json
from types import SimpleNamespace

import pytest

import book_providers as bp
import dabble_resume as resume
import workspace_api as api
import workspace_books as wb
import workspace_market_edge as wme
from tests.test_pickem_readers import dabble_mode, CS2_ID, Fake, NOW
from tests.test_tp_props_1220 import _board_rec
from tests.test_workspace_api import call, env  # noqa: F401


@pytest.fixture(autouse=True)
def direct(monkeypatch):
    bp.reset()
    wb.reset()
    monkeypatch.setenv("SCOUT_BOOK_DABBLE", "1")
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", "1")
    monkeypatch.setattr(bp, "start", lambda *a: False)
    yield
    bp.reset()
    wb.reset()


def tick(directory, now, source):
    def scheduled(d):
        bp.poll_dabble(d, now=now, fetch=source, sleep=lambda s: None)
    bp.poll_one("dabble", scheduled, directory, now=now)
    return bp.state("dabble")


def test_restart_restores_only_published_prices_and_never_retries_a_refusal(tmp_path):
    src = Fake()
    good = tick(tmp_path, NOW, src)
    original = list(good["offers"])
    assert len(original) == 5
    saved = json.loads(gzip.decompress(resume.path(tmp_path).read_bytes()))
    assert saved["format"] == resume.FORMAT and len(saved["rows"]) == 5
    assert all(set(r) == set(resume.FIELDS) for r in saved["rows"])
    assert not any(k in saved for k in ("etag", "playerProps", "headers", "member", "token", "raw"))
    bp.reset()
    blocked = Fake()
    blocked.err = bp.FetchError("HTTP 403", 403)
    restored = tick(tmp_path, NOW + 15, blocked)
    assert not blocked.calls and restored["at"] == NOW and restored["offers"] == original
    t = NOW + bp.providers()["dabble"]["feed"]["poll_s"]
    failed = tick(tmp_path, t, blocked)
    assert len(blocked.calls) == 1 and failed["last_status"] == 403
    assert failed["backoff_until"] >= t + 21600
    bp.reset()
    again = tick(tmp_path, t + 1, blocked)
    assert len(blocked.calls) == 1 and again["backoff_until"] == failed["backoff_until"]
    assert next(h for h in bp.health(t + 1) if h["id"] == "dabble")["state"] == "refused"
    assert bp.offers("dabble", now=NOW + 899) == original
    assert bp.offers("dabble", now=NOW + 900) == []
    bp.reset()
    stale = tick(tmp_path, NOW + 901, blocked)
    assert not stale["offers"] and stale["last_status"] == 403 and len(blocked.calls) == 1


@pytest.mark.parametrize("prior_consent", [True, False])
def test_no_permission_restores_only_the_poll_hold(tmp_path, monkeypatch, prior_consent):
    src = Fake()
    if not prior_consent:
        monkeypatch.delenv("SCOUT_DABBLE_RESUME")
    assert len(tick(tmp_path, NOW, src)["offers"]) == 5
    assert resume.path(tmp_path).exists() is prior_consent
    t = NOW + bp.providers()["dabble"]["feed"]["poll_s"]
    blocked = Fake()
    blocked.err = bp.FetchError("HTTP 403", 403)
    tick(tmp_path, t, blocked)
    if not prior_consent:
        doc = json.loads(gzip.decompress(resume.path(tmp_path).read_bytes()))
        assert doc["at"] is None and doc["rows"] == [] and doc["last_status"] == 403
        assert not (set(doc) & set(resume.FIELDS))
    bp.reset()
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", "0")
    s = tick(tmp_path, t + 1, blocked)
    assert s["at"] is None and not s["offers"] and s["last_status"] == 403
    assert len(blocked.calls) == 1 and s["backoff_until"] == t + 21600


def test_no_good_read_cannot_become_a_green_empty_board(tmp_path):
    source = Fake()
    source.err = bp.FetchError("HTTP 429", 429, retry_after=3600)
    tick(tmp_path, NOW, source)
    bp.reset()
    s = tick(tmp_path, NOW + 20, source)
    assert s["at"] is None and s["failures"] == 1 and len(source.calls) == 1
    assert not bp.offers("dabble", now=NOW + 20)
    assert bp.freshness(s, bp.providers()["dabble"]["feed"], NOW + 20) == "failing"


@pytest.mark.parametrize("damage", ["truncated", "oversize", "format", "source", "future", "changed-stat"])
def test_untrusted_checkpoint_uses_the_regular_cold_path(tmp_path, damage, monkeypatch):
    tick(tmp_path, NOW, Fake())
    bp.reset()
    path = resume.path(tmp_path)
    d = json.loads(gzip.decompress(path.read_bytes()))
    if damage in ("source", "format"):
        d[damage] = "foreign"
    if damage == "future":
        d["attempt_at"] = NOW + 60
    if damage == "changed-stat":
        monkeypatch.setitem(bp.providers()["dabble"]["stats"]["cs2"], "game-1-kills", ["kills", "maps12"])
    path.write_bytes(gzip.compress(json.dumps(d).encode()))
    if damage == "truncated":
        path.write_bytes(path.read_bytes()[:24])
    if damage == "oversize":
        path.write_bytes(gzip.compress(b" " * (resume.MAX_BYTES + 1)))
    cold = Fake()
    cold.err = bp.FetchError("HTTP 403", 403)
    s = tick(tmp_path, NOW + 10, cold)
    assert len(cold.calls) == 1 and s["at"] is None and not s["offers"]


def test_switch_off_and_disk_failure_leave_the_normal_poller_intact(tmp_path, monkeypatch):
    src = Fake()
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", "0")
    assert len(tick(tmp_path, NOW, src)["offers"]) == 5
    assert not resume.path(tmp_path).exists()
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", "1")
    bp.reset()
    def fail(*args):
        raise OSError("disk unavailable")
    monkeypatch.setattr(resume, "save", fail)
    st = tick(tmp_path, NOW, src)
    assert st["resume_error"] == "OSError" and not st["failures"] and len(st["offers"]) == 5
    assert not resume.path(tmp_path).exists()


@pytest.mark.parametrize("polite", [False, True])
def test_new_empty_feed_supersedes_saved_prices(tmp_path, monkeypatch, polite):
    dabble_mode(monkeypatch, polite)    # feeds-noblock-1221: rollback path and polite mode (flat 180 s ladder)
    src = Fake()
    assert tick(tmp_path, NOW, src)["offers"]
    for doc in src.details.values():
        doc["data"]["status"] = "Suspended"
    t = NOW + bp.providers()["dabble"]["feed"]["poll_s"]
    s = tick(tmp_path, t, src)
    assert not s["offers"] and s["at"] == t
    bp.reset()
    old = Fake()
    s = tick(tmp_path, t + 10, old)
    assert not old.calls and not s["offers"] and s["at"] == t


@pytest.mark.parametrize("polite", [False, True])
def test_partial_refusal_never_resurrects_a_suspended_fixture(tmp_path, monkeypatch, polite):
    dabble_mode(monkeypatch, polite)    # feeds-noblock-1221: rollback path and polite mode (flat 180 s ladder)
    src = Fake()
    tick(tmp_path, NOW, src)
    first, second = [url.rsplit("/", 1)[-1] for url, _ in src.calls if "/details/" in url]
    src.details[first]["data"]["status"] = "Suspended"
    def refused(url, **kw):
        if url.endswith(second):
            raise bp.FetchError("HTTP 403", 403)
        return src(url, **kw)

    s = tick(tmp_path, NOW + 180, refused)
    assert s["last_status"] == 403 and s["read_phase"].startswith("fixture details ")
    assert {o["game_id"] for o in s["offers"]} == {second}
    bp.reset()
    s = tick(tmp_path, NOW + 300, src)
    assert {o["game_id"] for o in s["offers"]} == {second}
    assert all(o["observed_at"] == NOW for o in s["offers"])


class Sticky:
    """Keep even expired entries until the key changes, including stale-while-revalidate."""
    def __init__(self):
        self.cache = {}

    def shared(self, key, build, **kw):
        if key not in self.cache:
            self.cache[key] = build()
        return self.cache[key]


def test_one_skipped_fixture_expires_across_app_and_web_caches(tmp_path, monkeypatch):
    src = Fake()
    initial = tick(tmp_path, NOW, src)
    row = next(o for o in initial["offers"] if o["player"] == "w0nderful")
    src.fail_details.add(CS2_ID)   # LoL succeeds at the next poll, CS2 does not
    t = NOW + 180
    bp.reset()  # no ETags or fixture addresses are trusted to disk
    assert tick(tmp_path, t, src)["at"] == t
    bp.reset()
    tick(tmp_path, t + 1, src)
    current = [NOW + 899]
    clock = SimpleNamespace(time=lambda: current[0])
    for module in (bp, wb, wme):
        monkeypatch.setattr(module, "time", clock)
    record = _board_rec("hltv:1", row["player"], line=row["line"])
    record["player"]["team"] = row["team"]
    record["event"].update(teams=row["event_teams"], start_utc=wb._iso(row["event_start"]))
    monkeypatch.setattr(wb, "records", lambda *a: ([record], {}))
    monkeypatch.setattr(wb, "reader", lambda *a: None)
    monkeypatch.setattr(wb, "series_of", lambda *a: (None, None))
    monkeypatch.setattr(wme, "edges", lambda srv, sport, recs, now, *, snapshot=None: {})
    monkeypatch.setattr(bp, "enabled_ids", lambda: ["dabble"])
    line = api._line_for
    monkeypatch.setattr(api, "_line_for", lambda *a: (200, b'{"books":[]}'))
    srv = Sticky()
    def board():
        return json.loads(wb.board(srv, "cs2", "dabble")[1])
    def comparisons():
        return json.loads(wme.shared(srv, "cs2")[1])["props"]
    doc = board()
    assert len(doc["records"]) == 1
    offer = doc["records"][0]["offer"]
    until = wb._iso(NOW + 900)
    assert offer["seen_at"] == wb._iso(NOW) and offer["expires_at"] == until
    assert offer["over"]["price"] == row["over"]["price"] and not offer["slip"]
    card = json.loads(line(srv, "cs2", "dabble", offer["offer_id"])[1])
    assert card["record"]["offer"]["expires_at"] == card["books"][-1]["expires_at"] == until
    comp = comparisons()[wme.prop_key(record)]
    assert comp["expires_at"] == until and next(r for r in comp["bk"] if r[2] == "dabble")[5]["expires_at"] == until
    assert wb.open_lines(srv, "cs2", "dabble", current[0]) == 1
    assert wb.prop_lines(srv, "cs2", record)
    current[0] += 1
    assert not board()["records"] and wb.open_lines(srv, "cs2", "dabble", current[0]) == 0
    assert not wb.prop_lines(srv, "cs2", record)
    assert line(srv, "cs2", "dabble", offer["offer_id"])[0] == 404
    assert not any(r[2] == "dabble" for v in comparisons().values() for r in v["bk"])
    assert bp.offers("dabble", "lol") and not bp.offers("dabble", "cs2")


def test_no_public_checkpoint_or_prices_without_membership(env, tmp_path):
    tick(tmp_path, NOW, Fake())
    for route in ("book-board?sport=cs2&book=dabble", "book-lines", "market-edge?sport=cs2"):
        assert call(env, "GET", "/api/upgrade/" + route, user=None)[0] in (401, 403, 404)
    for user in (None, "u1"):
        assert call(env, "GET", "/.cache/" + resume.path(tmp_path).name, user=user)[0] in (401, 403, 404)


@pytest.mark.parametrize("resume_prices", ["0", "1"])
def test_boot_after_refusal_expired_still_requires_one_discovery_read(tmp_path, monkeypatch, resume_prices):
    monkeypatch.setenv("SCOUT_DABBLE_RESUME", resume_prices)
    monkeypatch.setenv("SCOUT_DABBLE_POLITE", "1")
    src = Fake()
    src.err = bp.FetchError("HTTP 403", 403)
    refused = tick(tmp_path, NOW, src)
    assert refused["next_at"] >= NOW + 21600
    bp.reset()
    # A restart after the full hold expired must not silently reset the ramp.
    recovered = Fake()
    now = refused["next_at"] + 1
    st = tick(tmp_path, now, recovered)
    assert len(recovered.calls) == 1 and recovered.calls[0][0].endswith("/competitions/active/")
    assert st["ramp_step"] == 0 and st["probe_ok_at"] == now
    assert not bp.offers("dabble", now=now)
    tick(tmp_path, st["next_at"], recovered)
    assert 1 < len(recovered.calls) <= 4


def test_prices_and_coverage_expire_at_provider_start(tmp_path):
    st = tick(tmp_path, NOW, Fake())
    assert len(st["offers"]) == 5
    for o in st["offers"]:
        if o["sport"] == "cs2":
            o["event_start"] = NOW + 30
    assert len(bp.offers("dabble", now=NOW + 29)) == 5
    assert not bp.offers("dabble", "cs2", now=NOW + 30)
    assert len(bp.offers("dabble", now=NOW + 30)) == 2
    health = next(r for r in bp.health(NOW + 30) if r["id"] == "dabble")
    assert health["offers"] == 2 and health["by_sport"]["cs2"] == 0


def test_the_start_up_file_mover_cannot_take_the_hold_away(tmp_path, monkeypatch):
    """2026-12-23: kvstore.migrate() runs at every web start before the poller. It moved the saved hold into its database and
    deleted the file, so each release sent Dabble one more request inside its 6-hour hold."""
    import cs2_scout
    import kvstore
    blocked = Fake()
    blocked.err = bp.FetchError("HTTP 403", 403)
    held = tick(tmp_path, NOW, blocked)["backoff_until"]
    assert len(blocked.calls) == 1 and resume.path(tmp_path).is_file()
    cache = tmp_path / ".cache"
    monkeypatch.setattr(kvstore, "DB_PATH", cache / "cache.db")
    monkeypatch.setattr(kvstore, "LEGACY", {"bo3": cache / "bo3", "games": cache / "bo3" / "games", "misc": cache})
    monkeypatch.setattr(kvstore, "_local", __import__("threading").local())
    monkeypatch.setattr(cs2_scout, "CACHE_DIR", cache)
    kvstore.migrate()
    cs2_scout.prune_misc(keep_days=0)
    kvstore._con().close()
    assert resume.path(tmp_path).is_file()
    bp.reset()
    again = tick(tmp_path, NOW + 60, blocked)
    assert len(blocked.calls) == 1 and again["backoff_until"] == held and again["last_status"] == 403


def test_a_refusal_keeps_what_the_server_said_without_an_address(monkeypatch):
    import io
    import urllib.error
    from email.message import Message
    head = Message()
    head["Server"], head["cf-mitigated"], head["CF-Ray"], head["Content-Type"] = "cloudflare", "challenge", "8f0-ORD", "text/html"
    page = b"<html><head><title>Attention  Required!</title><style>x{}</style></head><body><h1>Sorry, you have been blocked</h1>" \
           b"<p>Your IP: 203.0.113.77 and 2001:db8:0:1::5</p><script>var a='203.0.113.77'</script></body></html>"

    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "no", head, io.BytesIO(page))
    with pytest.raises(bp.FetchError) as got:
        bp.http_get("https://example.test/x", opener=opener)
    note = got.value.note
    assert note["status"] == 403 and note["server"] == "cloudflare" and note["mitigated"] == "challenge"
    assert note["title"] == "Attention Required!" and note["text"].startswith("Sorry, you have been blocked")
    assert "203.0.113" not in json.dumps(note) and "2001:db8" not in json.dumps(note)
    st = bp.state("dabble")
    bp.on_failure(st, bp.providers()["dabble"]["feed"], NOW, got.value)
    row = next(h for h in bp.health(NOW + 1) if h["id"] == "dabble")
    assert row["state"] == "refused" and row["refusal"]["title"] == "Attention Required!"
