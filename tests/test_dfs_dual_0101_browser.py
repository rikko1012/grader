"""Untouched operator slates choose a usable site. The member's choice wins."""

import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import time
from zoneinfo import ZoneInfo

import pytest

import workspace_desk_slates as slates
from tests.test_desk_hub_1231_browser import sample
from tests.test_dfs_auto_0101_browser import check_size, local
from tests.test_upgrade_browser import env  # noqa: F401


SITE = "[data-desk=site][data-key={}]"
REFRESH = ".pgd-header [data-desk=refresh]:enabled"
SLOTS = "[data-desk=slot]"


def publish(tmp_path, monkeypatch, dk, fd="ok"):
    """Both files pass the real import contract. Only roster feasibility differs."""
    now = int(time.time()) // 60 * 60
    board, source = sample(now)
    start = datetime.fromtimestamp(now + 7200, timezone.utc)
    et = start.astimezone(ZoneInfo("America/New_York")).strftime("%m/%d/%Y %I:%M%p %Z")
    dk_file = tmp_path / "nba-draftkings.csv"
    with dk_file.open("w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Position", "Name + ID", "Name", "ID", "Roster Position", "Salary",
                    "Game Info", "TeamAbbrev", "AvgPointsPerGame"])
        for i, p in enumerate(csv.DictReader(io.StringIO(source.decode())), 1):
            role = p["Position"]
            name = p["Nickname"]
            # Keep real roles in the salary sheet. Players outside the board
            # are intentionally unmatched, never rescued via a CSV average.
            if (dk == "partial" and role == "C") or (dk == "seven" and i in {7, 9, 10}):
                name = f"Reserve {i}"
            flex = "/G" if role in {"PG", "SG"} else "" if role == "C" else "/F"
            salary = 7000 if dk == "cap" else 5600
            w.writerow([role, f"{name} ({900 + i})", name, str(900 + i),
                        role + flex + "/UTIL", salary, p["Game"] + " " + et, p["Team"], 30])
    if fd == "partial":
        source = b"\n".join(row for row in source.splitlines() if row.split(b",")[1] != b"SF")
    fd_file = tmp_path / "nba-fanduel.csv"
    fd_file.write_bytes(source)
    fd_file.with_suffix(".json").write_text(json.dumps({
        "start": start.isoformat(), "sha256": sha256(source).hexdigest(),
    }), encoding="utf8")
    monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path.resolve()))
    for site in ("draftkings", "fanduel"):
        assert slates.read("nba", site, time.time()).get("available"), site
    return board


def sites(requests):
    assert not any(method == "POST" and path.endswith("/desk") for method, path, *_ in requests)
    return [q["site"][0] for _, path, q, _ in requests
            if path.endswith("/desk") and q.get("desk_mode") == ["slate"]]


def settle(p):
    # Let queued UI work complete without waiting 45 seconds for the next poll.
    p.evaluate("() => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))")


def assert_lineup(p, site, n):
    rows = p.locator(SLOTS)
    rows.first.wait_for(state="attached")
    assert rows.count() == n
    assert len(set(rows.evaluate_all("els=>els.map(e=>e.dataset.key)"))) == n
    assert p.locator(SITE.format(site)).get_attribute("aria-pressed") == "true"
    assert p.locator("[data-desk=save-csv]").count() == 1
    assert p.locator(".pgq-total").count() == 1
    assert not p.locator(".pgq[data-gap]").count()
    assert not any("Reserve" in name for name in rows.all_text_contents())


@pytest.mark.parametrize("dk", ["partial", "seven", "cap", "ok"])
def test_member_first_screen_without_import_or_taps(tmp_path, env, monkeypatch, dk):
    board = publish(tmp_path, monkeypatch, dk)
    with local(env, monkeypatch, "chromium", 320 if dk == "partial" else 1340, board) as (p, requests):
        if dk == "ok":
            assert_lineup(p, "draftkings", 8)
        else:
            assert_lineup(p, "fanduel", 9)
        settle(p)
        assert sites(requests) == (["auto"] if dk == "ok" else ["auto", "fanduel"])
        check_size(p)


def test_both_incomplete_keep_draftkings_and_no_false_lineup(tmp_path, env, monkeypatch):
    board = publish(tmp_path, monkeypatch, "partial", "partial")
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        p.wait_for_function("""() => performance.getEntriesByType('resource').some(r =>
          new URL(r.name).searchParams.get('site')==='fanduel')""")
        settle(p)
        assert sites(requests) == ["auto", "fanduel"]
        assert p.locator(SITE.format("draftkings")).get_attribute("aria-pressed") == "true"
        assert "Needs a center" in p.locator(".pgq[data-gap]").inner_text()
        assert not p.locator(SLOTS + ",[data-desk=save-csv],[data-desk=copy],.pgq-total").count()


@pytest.mark.parametrize("action", ["choose-dk", "expired", "session-ended"])
def test_delayed_alternate_cannot_override_choice_lock_or_session(tmp_path, env, monkeypatch, action):
    board = publish(tmp_path, monkeypatch, "partial")
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR", raising=False)
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        p.locator(REFRESH).wait_for()
        assert not sites(requests)
        # Hold only the new file's response. The page receives a genuine
        # authenticated candidate, via the normal refresh path.
        p.evaluate("""()=>{
          const read = GraderBoard.deskGames;
          GraderBoard.deskGames = async path => {
            const doc = await read(path);
            if(new URL(path,location.href).searchParams.get('site')!=='fanduel')return doc;
            GraderBoard.deskGames = read;
            return new Promise(resolve => {
              window.releaseCandidate = expired => resolve(expired ? {...doc,until:doc.now} : doc);
            });
          };
        }""")
        monkeypatch.setenv("SCOUT_DFS_SLATE_DIR", str(tmp_path.resolve()))
        p.locator(REFRESH).click()
        p.wait_for_function("typeof window.releaseCandidate==='function'")
        if action == "choose-dk":
            p.locator(SITE.format("draftkings")).click()
        elif action == "session-ended":
            p.evaluate("document.dispatchEvent(new Event('scout:session-ended'))")
        p.evaluate("expired => window.releaseCandidate(expired)", action == "expired")
        settle(p)
        assert sites(requests) == ["auto", "fanduel"]
        if action == "session-ended":
            assert not p.locator(".pgd-dfs-head,.pgq").count()
            return
        assert p.locator(SITE.format("draftkings")).get_attribute("aria-pressed") == "true"
        assert not p.locator(SLOTS + ",[data-desk=save-csv],.pgq-total").count()
        if action == "choose-dk":
            # The next normal update also honors that explicit site choice.
            p.locator(REFRESH).click()
            p.locator(REFRESH).wait_for()
            p.wait_for_function("""() => performance.getEntriesByType('resource').some(r =>
                new URL(r.name).searchParams.get('site')==='draftkings')""")
            settle(p)
            assert sites(requests) == ["auto", "fanduel", "draftkings"]
            assert p.locator(SITE.format("draftkings")).get_attribute("aria-pressed") == "true"
            assert not p.locator(SLOTS).count()


def test_replacing_fanduel_rechecks_both_sites_without_a_tap(tmp_path, env, monkeypatch):
    """A valid salary catalog may lose a required position in the next generation."""
    board = publish(tmp_path, monkeypatch, "ok")
    dk_path = tmp_path / "nba-draftkings.csv"
    held = tmp_path / "next.csv"
    dk_path.replace(held)
    fd_path = tmp_path / "nba-fanduel.csv"
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        assert_lineup(p, "fanduel", 9)
        assert sites(requests) == ["auto"]
        held.replace(dk_path)
        raw = b"\n".join(row for row in fd_path.read_bytes().splitlines() if row.split(b",")[1] != b"SF")
        meta = json.loads(fd_path.with_suffix(".json").read_bytes())
        meta["sha256"] = sha256(raw).hexdigest()
        fd_path.write_bytes(raw)
        fd_path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf8")
        assert slates.read("nba", "fanduel", time.time()).get("available")
        p.wait_for_function("""() => document.querySelector('[data-desk=site][data-key=draftkings][aria-pressed=true]')
            && document.querySelectorAll('[data-desk=slot]').length===8""", timeout=57000)
        assert_lineup(p, "draftkings", 8)
        assert sites(requests) == ["auto", "fanduel", "draftkings"]
        check_size(p)

@pytest.mark.parametrize("drop", ["draftkings", "fanduel"])
def test_withdrawn_salary_reselects_on_same_renewal(tmp_path, env, monkeypatch, drop):
    board = publish(tmp_path, monkeypatch, "ok")
    dk = tmp_path / "nba-draftkings.csv"
    held = tmp_path / "staged.csv"
    if drop == "fanduel":
        dk.replace(held)
    target = "draftkings" if drop == "fanduel" else "fanduel"
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        assert_lineup(p, drop, 9 if drop == "fanduel" else 8)
        assert sites(requests) == ["auto"]
        if drop == "fanduel":
            held.replace(dk)
        (tmp_path / ("nba-" + drop + ".csv")).replace(tmp_path / "withdrawn.csv")
        # A normal board update triggers the same renewal. Do not wait for
        # a second poll, click another operator, or reuse any withdrawn IDs.
        p.locator(REFRESH).click()
        p.wait_for_function("""site => document.querySelector('[data-desk=site][data-key='+site+'][aria-pressed=true]')
            && document.querySelectorAll('[data-desk=slot]').length===(site==='draftkings'?8:9)""", arg=target, timeout=7000)
        assert_lineup(p, target, 8 if target == "draftkings" else 9)
        assert sites(requests) == ["auto", drop, target]
        check_size(p)


@pytest.mark.parametrize("interrupt", ["session", "choice"])
def test_withdrawal_never_keeps_exports_or_overwrites_a_new_decision(tmp_path, env, monkeypatch, interrupt):
    board = publish(tmp_path, monkeypatch, "ok")
    with local(env, monkeypatch, "webkit" if interrupt == "choice" else "chromium", 390, board) as (p, requests):
        assert_lineup(p, "draftkings", 8)
        (tmp_path / "nba-draftkings.csv").replace(tmp_path / "withdrawn.csv")
        p.evaluate("""()=>{
            const read = GraderBoard.deskGames;
            GraderBoard.deskGames = async path => {
                const doc = await read(path);
                if(new URL(path,location.href).searchParams.get('site')!=='fanduel')return doc;
                GraderBoard.deskGames = read;
                return new Promise(resolve => { window.releaseAlternate = () => resolve(doc); });
            };
        }""")
        p.locator(REFRESH).click()
        p.wait_for_function("typeof window.releaseAlternate==='function'")
        assert sites(requests) == ["auto", "draftkings", "fanduel"]
        controls = SLOTS + ",[data-desk=copy],[data-desk=save-csv]"
        assert not p.locator(controls).count()
        if interrupt == "session":
            p.evaluate("document.dispatchEvent(new Event('scout:session-ended'))")
        else:
            p.locator(SITE.format("draftkings")).click()
        p.evaluate("window.releaseAlternate()")
        settle(p)
        assert not p.locator(controls).count()
        if interrupt == "session":
            assert not p.locator(".pgd-dfs-head,.pgq").count()
        else:
            assert p.locator(SITE.format("draftkings")).get_attribute("aria-pressed") == "true"


def test_busy_operator_keeps_locked_projection_then_retries_on_its_own(tmp_path, env, monkeypatch):
    import threading
    board = publish(tmp_path, monkeypatch, "ok")
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        assert_lineup(p, "draftkings", 8)
        slot = p.locator(SLOTS).first.get_attribute("data-key")
        lock = p.locator(f'.pgd-pin-actions [data-desk=lock][data-key="{slot}"]')
        lock.click()
        assert lock.get_attribute("aria-pressed") == "true"
        # The lock is a deliberate edit, so apply it before testing renewal.
        p.locator("[data-desk=solve]:visible:enabled").first.click()
        p.locator("[data-desk=save-csv]").wait_for(state="attached")
        gate = threading.BoundedSemaphore(1)
        monkeypatch.setattr(slates, "_OPERATORS", gate)
        check = lambda r: "desk_mode=slate" in r.url
        with gate, p.expect_response(check) as response:
            p.locator(REFRESH).click()
        assert response.value.status == 202 and response.value.headers["retry-after"] == "3"
        settle(p)
        assert_lineup(p, "draftkings", 8)
        assert lock.get_attribute("aria-pressed") == "true"
        assert "contest changed" not in p.locator(".pgd").inner_text().lower()
        with p.expect_response(check, timeout=7500) as again:
            pass
        assert again.value.status == 200
        settle(p)
        assert lock.get_attribute("aria-pressed") == "true"
        assert sites(requests) == ["auto", "draftkings", "draftkings"]
        # A subsequent real withdrawal still removes the old export.
        (tmp_path / "nba-draftkings.csv").replace(tmp_path / "retired.csv")
        p.locator(REFRESH).click()
        p.locator("[data-desk=save-csv]").wait_for(state="detached")
        assert not p.locator(SLOTS).count()
        assert sites(requests)[-1] == "draftkings"


def test_defer_cannot_extend_a_published_deadline(tmp_path, env, monkeypatch):
    board = publish(tmp_path, monkeypatch, "ok")
    read = slates.read

    def early(sport, site, now, *, encoded=False):
        doc = read(sport, site, now)
        if not doc.get("available"):
            return doc
        doc["until"] = doc["now"] + 4300
        return json.dumps(doc).encode() if encoded else doc

    monkeypatch.setattr(slates, "read", early)
    with local(env, monkeypatch, "webkit", 390, board) as (p, requests):
        assert_lineup(p, "draftkings", 8)
        monkeypatch.setattr(slates, "read", lambda *a, **k: {"pending": True, "retryAfter": 4})
        with p.expect_response(lambda r: "desk_mode=slate" in r.url) as response:
            p.locator(REFRESH).click()
        assert response.value.status == 202
        settle(p)
        assert_lineup(p, "draftkings", 8)
        p.locator("[data-desk=save-csv]").wait_for(state="detached", timeout=7000)
        assert not p.locator(SLOTS).count()
