"""delivery-auto-1211: the keeper starts history delivery after a failed backfill.

GitHub never fires workflow_run for runs started by GITHUB_TOKEN (the keeper's
backfills), so the continuation never started on its own. These tests pin the
keeper-side recovery: one continuation per failed run (durable run-name marker),
only behind sports, never no_history, bounded per hour, idle reconcile reads only.
"""
import importlib.util
import json
import pathlib
import re
from datetime import datetime, timezone

import pytest
import yaml

_root = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("schedule_keeper_dr", _root / "scripts" / "schedule_keeper.py")
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)

T0 = sk._ts("2026-12-11T18:00:00Z")
quiet = lambda *_: None
WF = _root / ".github" / "workflows"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_SECRETVALUE")


def iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(rid, created, updated=None, status="completed", conclusion="failure", title="t", branch="main"):
    return {"id": rid, "created_at": iso(created), "updated_at": iso(updated or created), "status": status,
            "conclusion": conclusion, "display_title": title, "head_branch": branch}


def bjob(sport, handoff="success", no_history=None):
    steps = [{"name": "Continue this sport's history", "conclusion": "failure"}]
    if handoff is not None:
        steps.append({"name": sk.HANDOFF_STEP, "conclusion": handoff})
        steps.append({"name": sk.NO_HISTORY_STEP, "conclusion": no_history or "skipped"})
    return {"name": f"Backfill {sport}", "steps": steps}


def cjob(sport, deliver="success", no_history=None):
    return {"name": f"Finish delivery {sport}", "steps": [
        {"name": sk.DELIVER_STEP, "conclusion": deliver},
        {"name": sk.NO_HISTORY_STEP, "conclusion": no_history or "skipped"}]}


class GitHub:
    """In-memory Actions API: dispatches become visible continuation runs."""

    def __init__(self, backfills=(), conts=(), jobs=None, post_code=204, visible=True):
        self.backfills, self.conts, self.jobs = list(backfills), list(conts), dict(jobs or {})
        self.post_code, self.visible, self.posts, self.gets, self.now = post_code, visible, [], [], T0
        self.next_id = 9000

    def __call__(self, method, path, body=None):
        if method == "POST":
            assert path == f"/actions/workflows/{sk.CONTINUATION}/dispatches"
            self.posts.append(body)
            if self.visible:
                self.next_id += 1
                self.conts.insert(0, run(self.next_id, self.now, status="queued", conclusion=None,
                                         title=f"Finish delivery {body['inputs']['source']}"))
            return self.post_code, {}
        self.gets.append(path)
        assert "branch=main" in path or "/jobs" in path
        if f"/{sk.BACKFILL}/runs" in path:
            return 200, {"workflow_runs": self.backfills}
        if f"/{sk.CONTINUATION}/runs" in path:
            return 200, {"workflow_runs": self.conts}
        m = re.match(r"/actions/runs/(\d+)/jobs", path)
        if m:
            return 200, {"jobs": self.jobs.get(int(m.group(1)), [])}
        raise AssertionError(path)


def failed_hour(rid=100, at=T0 - 600, jobs=None):
    """A failed backfill that finished 10 minutes ago: mlb/cfb behind, cod caught up."""
    return GitHub(backfills=[run(rid, at - 2700, at)],
                  jobs={rid: jobs or [bjob("mlb", "failure"), bjob("cfb", "failure"), bjob("cod", "success"),
                                      bjob("nba", None)]})


# --- automatic start ---------------------------------------------------------

def test_failed_backfill_starts_one_continuation_for_behind_sports_only(monkeypatch):
    gh = failed_hour()
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "dispatched"
    assert gh.posts == [{"ref": "main", "inputs": {"sports": json.dumps(["cfb", "mlb"]), "source": "backfill-100"}}]


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out"])
def test_every_failed_conclusion_counts(monkeypatch, conclusion):
    gh = failed_hour()
    gh.backfills[0]["conclusion"] = conclusion
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "dispatched"


def test_successful_newest_backfill_supersedes_older_failure(monkeypatch):
    gh = failed_hour(rid=100, at=T0 - 4000)
    gh.backfills.insert(0, run(101, T0 - 2000, T0 - 300, conclusion="success"))
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "idle" and gh.posts == []


def test_running_backfill_or_continuation_blocks_dispatch(monkeypatch):
    gh = failed_hour()
    gh.backfills.insert(0, run(101, T0 - 60, status="in_progress", conclusion=None))
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "backfill_running"
    gh = failed_hour()
    gh.conts = [run(50, T0 - 4000, status="in_progress", conclusion=None, title="Finish delivery manual")]
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "continuation_running"
    assert gh.posts == []


def test_not_dispatched_before_jobs_settle_or_when_too_old(monkeypatch):
    gh = failed_hour(at=T0 - 10)
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "settling"
    gh = failed_hour(at=T0 - sk.RECOVER_MAX_AGE_S - 1)
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "too_old"
    assert gh.posts == []


# --- dedupe ------------------------------------------------------------------

def test_at_most_one_dispatch_per_failed_run_across_ticks_and_keepers(monkeypatch):
    gh = failed_hour()
    monkeypatch.setattr(sk, "_req", gh)
    rec = sk.Recovery()
    assert rec.recover(T0, log=quiet) == "dispatched"
    gh.conts[0].update(status="completed", conclusion="success", updated_at=iso(T0 + 300))
    for k in range(1, 30):                                   # the same keeper keeps ticking
        rec.recover(T0 + k * sk.RECOVER_EVERY_S, log=quiet)
    for k in range(3):                                       # successor keepers: empty memory, durable marker
        assert sk.Recovery().recover(T0 + 4000 + k, log=quiet) in ("already_started", "too_old")
    assert len(gh.posts) == 1


def test_unconfirmed_dispatch_waits_then_bounded_retry(monkeypatch):
    gh = failed_hour()
    gh.post_code, gh.visible = 0, False                      # transport error, run never appeared
    monkeypatch.setattr(sk, "_req", gh)
    rec = sk.Recovery()
    assert rec.recover(T0, log=quiet) == "dispatch_unconfirmed_0"
    assert rec.recover(T0 + 60, log=quiet) == "awaiting_confirmation"
    assert rec.recover(T0 + sk.CONFIRM_S + 1, log=quiet) == "dispatch_unconfirmed_0"
    for k in range(2, 20):
        rec.recover(T0 + k * (sk.CONFIRM_S + 1), log=quiet)
    assert len(gh.posts) == sk.MAX_TRIES


def test_ambiguous_dispatch_that_did_create_a_run_is_not_repeated(monkeypatch):
    gh = failed_hour()
    gh.post_code = 0                                         # lost 204, run was created
    monkeypatch.setattr(sk, "_req", gh)
    rec = sk.Recovery()
    rec.recover(T0, log=quiet)
    gh.conts[0].update(status="completed", conclusion="success")
    assert rec.recover(T0 + sk.CONFIRM_S + 1, log=quiet) == "already_started"
    assert len(gh.posts) == 1


# --- storm bounds --------------------------------------------------------------

def test_no_history_sport_never_dispatched_even_failing_every_hour(monkeypatch):
    """Codex fc6f084e makes no_history fail the handoff; it must not storm."""
    gh = GitHub()
    monkeypatch.setattr(sk, "_req", gh)
    rec, logs = sk.Recovery(), []
    for h in range(48):
        done = T0 + h * 3600
        gh.backfills.insert(0, run(1000 + h, done - 2700, done))
        gh.jobs[1000 + h] = [bjob("cod", "failure", no_history="success"), bjob("mlb", "success")]
        for k in range(20):
            gh.now = done + 60 + k * sk.RECOVER_EVERY_S
            rec.step(gh.now, log=logs.append)
    assert gh.posts == []
    assert any("cod has no history store" in l for l in logs)


def test_hourly_failures_give_one_continuation_each_and_cap_holds(monkeypatch):
    gh = GitHub()
    monkeypatch.setattr(sk, "_req", gh)
    rec = sk.Recovery()
    for h in range(24):
        done = T0 + h * 3600
        for c in gh.conts:                                   # earlier continuations finish
            c.update(status="completed", conclusion="failure", updated_at=iso(done - 3000))
        gh.backfills.insert(0, run(2000 + h, done - 2700, done))
        gh.jobs[2000 + h] = [bjob("mlb", "failure")]
        for k in range(20):
            gh.now = done + 60 + k * sk.RECOVER_EVERY_S
            rec.step(gh.now, log=quiet)
    markers = [p["inputs"]["source"] for p in gh.posts]
    backfill_markers = [m for m in markers if m.startswith("backfill-")]
    assert len(backfill_markers) == len(set(backfill_markers)) == 24
    times = sorted(sk._ts(c["created_at"]) for c in gh.conts)
    assert all(sum(1 for t in times if s <= t < s + 3600) <= sk.MAX_DISPATCH_PER_HOUR for s in times)


def test_hourly_cap_counts_visible_runs(monkeypatch):
    gh = failed_hour()
    gh.conts = [run(60 + i, T0 - 600 - i, conclusion="success", title="Finish delivery manual") for i in range(2)]
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "capped" and gh.posts == []


def test_empty_sports_list_is_never_dispatched(monkeypatch):
    gh = failed_hour(jobs=[bjob("cod", "success"), bjob("nhl", None)])
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "nothing_to_deliver" and gh.posts == []


# --- reconcile -------------------------------------------------------------------

def caught_up_board():
    gh = GitHub(backfills=[run(300, T0 - 5000, T0 - 2000, conclusion="failure")],
                jobs={300: [bjob(s, "success") for s in sk.RELAY_SPORTS] + [bjob("nba", None)]})
    return gh


def test_idle_reconcile_only_reads_a_few_endpoints(monkeypatch):
    gh = caught_up_board()
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().reconcile(T0, log=quiet) == "all_caught_up"
    assert gh.posts == [] and len(gh.gets) <= 3


def test_reconcile_uses_newest_attempt_per_sport(monkeypatch):
    gh = caught_up_board()
    gh.conts = [run(301, T0 - 1500, T0 - 900, conclusion="failure", title="Finish delivery backfill-300")]
    gh.jobs[301] = [cjob("mlb", "failure"), cjob("wnba", "success")]
    monkeypatch.setattr(sk, "_req", gh)
    out = sk.Recovery().reconcile(T0, log=quiet)
    assert out == "dispatched"
    assert gh.posts[0]["inputs"]["sports"] == json.dumps(["mlb"])
    assert gh.posts[0]["inputs"]["source"].startswith("reconcile-")


def test_reconcile_catches_partial_delivery_on_successful_backfill(monkeypatch):
    gh = GitHub(backfills=[run(400, T0 - 5000, T0 - 2000, conclusion="success")],
                jobs={400: [bjob("valorant", "failure")] + [bjob(s, "success") for s in sk.RELAY_SPORTS[:-2]]})
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().recover(T0, log=quiet) == "idle"            # success: not a recovery case
    assert sk.Recovery().reconcile(T0, log=quiet) == "dispatched"
    assert gh.posts[0]["inputs"]["sports"] == json.dumps(["valorant"])


def test_reconcile_waits_while_busy_and_retries_soon(monkeypatch):
    gh = caught_up_board()
    gh.backfills[0]["conclusion"] = "success"                # partial on a green run: reconcile's case
    gh.jobs[300][0] = bjob("mlb", "failure")
    gh.backfills.insert(0, run(301, T0 - 60, status="in_progress", conclusion=None))
    monkeypatch.setattr(sk, "_req", gh)
    rec = sk.Recovery()
    assert rec.step(T0, log=quiet)["reconcile"] == "busy"
    gh.backfills.pop(0)
    assert rec.step(T0 + sk.RECOVER_EVERY_S, log=quiet)["reconcile"] == "dispatched"
    out = rec.step(T0 + 2 * sk.RECOVER_EVERY_S, log=quiet)
    assert "reconcile" not in out                            # next one only after RECONCILE_EVERY_S


def test_recover_and_reconcile_in_one_step_dispatch_once_before_run_is_listed(monkeypatch):
    gh = failed_hour()
    gh.visible = False                                       # 204, but GitHub lists the run only later
    monkeypatch.setattr(sk, "_req", gh)
    rec = sk.Recovery()
    out = rec.step(T0, log=quiet)                            # fresh keeper: both due in the same step
    assert out == {"recover": "dispatched", "reconcile": "busy"}
    for k in range(1, 4):                                    # still not listed: no second dispatch
        rec.step(T0 + k * 60, log=quiet)
    assert len(gh.posts) == 1


def test_reconcile_skips_no_history(monkeypatch):
    gh = caught_up_board()
    gh.jobs[300][0] = bjob("mlb", "failure", no_history="success")
    monkeypatch.setattr(sk, "_req", gh)
    assert sk.Recovery().reconcile(T0, log=quiet) == "all_caught_up" and gh.posts == []


def test_step_never_raises_and_scheduler_survives(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("api exploded")
    monkeypatch.setattr(sk, "_req", boom)
    out = sk.Recovery().step(T0, log=quiet)
    assert out == {"recover": "error", "reconcile": "error"}


def test_unreadable_api_never_dispatches(monkeypatch):
    posts = []
    monkeypatch.setattr(sk, "_req", lambda m, p, b=None: (posts.append(m), (503, {}))[1])
    rec = sk.Recovery()
    assert rec.step(T0, log=quiet) == {"recover": "read_failed", "reconcile": "read_failed"}
    assert "POST" not in posts


def test_delivery_state_reads_step_conclusions():
    assert sk.delivery_state(bjob("mlb", "success")) == "caught_up"
    assert sk.delivery_state(bjob("mlb", "failure")) == "behind"
    assert sk.delivery_state(bjob("mlb", "cancelled")) == "behind"
    assert sk.delivery_state(bjob("mlb", "failure", no_history="success")) == "no_history"
    assert sk.delivery_state(bjob("mlb", "skipped")) is None
    assert sk.delivery_state(bjob("mlb", None)) is None
    assert sk.delivery_state(cjob("mlb", "failure")) == "behind"
    assert sk.job_sport({"name": "Backfill nba"}) is None


def test_token_never_logged(monkeypatch, capsys):
    gh = failed_hour()
    monkeypatch.setattr(sk, "_req", gh)
    sk.Recovery().step(T0)
    assert "SECRETVALUE" not in capsys.readouterr().out


# --- workflow contracts ------------------------------------------------------------

def _wf(name):
    text = (WF / name).read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def _step_names(doc, job):
    return [s.get("name") for s in doc["jobs"][job]["steps"]]


def test_continuation_has_no_event_trigger_and_carries_marker():
    text, doc = _wf(sk.CONTINUATION)
    on = doc.get("on", doc.get(True))
    assert set(on) == {"workflow_dispatch"}                  # no workflow_run: no recursion, one starter
    assert "inputs.source" in doc["run-name"]
    job = doc["jobs"]["deliver"]
    assert job["strategy"]["matrix"]["sport"] == "${{ fromJSON(inputs.sports) }}"
    assert job["concurrency"] == {"group": "history-backfill-${{ matrix.sport }}", "cancel-in-progress": False}
    assert sk.DELIVER_STEP in _step_names(doc, "deliver") and sk.NO_HISTORY_STEP in _step_names(doc, "deliver")
    assert json.loads(on["workflow_dispatch"]["inputs"]["sports"]["default"]) == list(sk.RELAY_SPORTS)


def test_continuation_test_mode_is_refused_on_main_and_persists_nothing():
    text, doc = _wf(sk.CONTINUATION)
    steps = doc["jobs"]["deliver"]["steps"]
    guard = steps[0]["run"]
    assert "skip_cache" in steps[0]["env"]["SKIP_CACHE"] and "refs/heads/main" in guard
    saves = [s for s in steps if str(s.get("uses", "")).startswith(("actions/cache/save", "actions/upload-artifact"))]
    assert saves and all("!inputs.skip_cache" in s["if"] for s in saves)
    restore = [s for s in steps if str(s.get("uses", "")).startswith("actions/cache/restore")][0]
    assert "skip_cache" in restore["if"]
    assert "No preserved history" in text and "test -n" not in text   # clear fail-closed message


def test_backfill_handoff_step_names_match_keeper():
    text, doc = _wf(sk.BACKFILL)
    names = _step_names(doc, "backfill")
    assert sk.HANDOFF_STEP in names and sk.NO_HISTORY_STEP in names
    assert names.index(sk.NO_HISTORY_STEP) == names.index(sk.HANDOFF_STEP) + 1
    assert doc["jobs"]["backfill"]["concurrency"]["cancel-in-progress"] is False


def test_both_workflows_pin_the_same_sender_with_the_strict_exit():
    pins = set()
    for name in (sk.BACKFILL, sk.CONTINUATION):
        _, doc = _wf(name)
        job = next(iter(doc["jobs"].values()))
        pins |= {s["with"]["ref"] for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout")}
    assert len(pins) == 1
    pin = pins.pop()
    assert re.fullmatch(r"[0-9a-f]{40}", pin) and not pin.startswith("2c91f192")   # old sender let partial pass


def test_keeper_may_dispatch_the_continuation():
    text = (WF / "schedule-keeper.yml").read_text(encoding="utf-8")
    assert "actions: write" in text
