"""audit-1215 cluster "ci".

#29: after cache eviction the backfill must recover the NEWEST preserved copy, including a continuation's
history-delivery-<sport> artifact (it carries the newer handoff cursor), each name tied to the workflow that writes it.
The real github-script step runs in node against a stub GitHub API.

#30: the existing-history sender retries a transient HTTP error inside its time budget and resends a packet the
server dropped (confirmed 'not_received'), with bounded resends; a 4xx still stops the run at once.
"""
import io
import json
import shutil
import subprocess
import urllib.error
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FLOW = ROOT / ".github" / "workflows" / "sport-history-backfill.yml"
NODE = shutil.which("node")

BACKFILL = ".github/workflows/sport-history-backfill.yml"
CONTINUATION = ".github/workflows/history-delivery-continuation.yml"
REPO_ID = 777
CURRENT_RUN = 9000

HARNESS = r"""
const scenario = JSON.parse(process.argv[2]);
const script = require('fs').readFileSync(process.argv[3], 'utf8');
const outputs = {};
const github = {rest: {actions: {
  listArtifactsForRepo: async ({name}) => ({data: {artifacts: scenario.artifacts.filter(a => a.name === name)}}),
  getWorkflowRun: async ({run_id}) => ({data: scenario.runs[String(run_id)]}),
}}};
const context = {repo: {owner: 'o', repo: 'r'}, runId: scenario.runId, payload: {repository: {id: scenario.repoId}}};
const core = {setOutput: (k, v) => { outputs[k] = v; }};
process.env.SPORT = scenario.sport;
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
new AsyncFunction('github', 'context', 'core', 'process', script)(github, context, core, process)
  .then(() => console.log(JSON.stringify(outputs)));
"""


def _locate_script(text):
    steps = yaml.safe_load(text)["jobs"]["backfill"]["steps"]
    (step,) = [s for s in steps if s.get("id") == "previous"]
    return step["with"]["script"]


def _artifact(aid, name, run_id, branch="main", repo=REPO_ID, expired=False):
    return {"id": aid, "name": name, "expired": expired,
            "workflow_run": {"id": run_id, "head_repository_id": repo, "head_branch": branch}}


def _locate(tmp_path, artifacts, runs, text=None):
    script = tmp_path / "locate.js"
    script.write_text(_locate_script(text if text is not None else FLOW.read_text(encoding="utf8")), encoding="utf8")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf8")
    scenario = {"sport": "cbb", "runId": CURRENT_RUN, "repoId": REPO_ID, "artifacts": artifacts,
                "runs": {str(k): {"id": k, "path": v} for k, v in runs.items()}}
    out = subprocess.run([NODE, str(harness), json.dumps(scenario), str(script)], capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


@needs_node
def test_newer_delivery_copy_is_recovered_with_its_own_name(tmp_path):
    got = _locate(tmp_path, [_artifact(10, "history-cbb", 100), _artifact(20, "history-delivery-cbb", 200)],
                  {100: BACKFILL, 200: CONTINUATION})
    assert got == {"run_id": "200", "name": "history-delivery-cbb"}


@needs_node
def test_newer_backfill_copy_still_wins_over_an_older_delivery(tmp_path):
    got = _locate(tmp_path, [_artifact(30, "history-cbb", 300), _artifact(20, "history-delivery-cbb", 200)],
                  {300: BACKFILL, 200: CONTINUATION})
    assert got == {"run_id": "300", "name": "history-cbb"}


@needs_node
def test_each_name_is_tied_to_the_workflow_that_writes_it(tmp_path):
    # a delivery-named artifact from the backfill path, and a history-named one from the continuation path, are refused
    got = _locate(tmp_path, [_artifact(50, "history-delivery-cbb", 500), _artifact(40, "history-cbb", 400),
                             _artifact(10, "history-cbb", 100)],
                  {500: BACKFILL, 400: CONTINUATION, 100: BACKFILL})
    assert got == {"run_id": "100", "name": "history-cbb"}


@needs_node
def test_current_run_expired_foreign_and_unknown_branch_copies_are_skipped(tmp_path):
    got = _locate(tmp_path, [_artifact(90, "history-delivery-cbb", CURRENT_RUN),
                             _artifact(80, "history-delivery-cbb", 800, expired=True),
                             _artifact(70, "history-delivery-cbb", 700, repo=1),
                             _artifact(60, "history-delivery-cbb", 600, branch="feature/x"),
                             _artifact(10, "history-cbb", 100)],
                  {CURRENT_RUN: CONTINUATION, 800: CONTINUATION, 700: CONTINUATION, 600: CONTINUATION,
                   100: BACKFILL})
    assert got == {"run_id": "100", "name": "history-cbb"}


@needs_node
def test_nothing_preserved_sets_no_output(tmp_path):
    assert _locate(tmp_path, [], {}) == {}


def test_download_uses_the_located_artifact_name_and_the_workflow_still_parses():
    steps = yaml.safe_load(FLOW.read_text(encoding="utf8"))["jobs"]["backfill"]["steps"]
    (recover,) = [s for s in steps if s.get("name") == "Recover preserved history"]
    assert recover["with"]["name"] == "${{ steps.previous.outputs.name }}"
    assert recover["with"]["run-id"] == "${{ steps.previous.outputs.run_id }}"
    assert recover["if"] == "steps.previous.outputs.run_id != ''"


# ------------------------------------------------------------------------------------------------- #30 sender
from scripts import upload_existing_history as sender  # noqa: E402


def _http(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return urllib.error.HTTPError("https://example.invalid", code, "x", headers, io.BytesIO(b""))


def _games_root(tmp_path, monkeypatch, n=1):
    """A store with n completed games; the bundle/digest helpers are stubbed so only transport is exercised."""
    monkeypatch.setattr(sender, "_game_units", lambda root, sport, state: (
        (f"ev{i}", f"d{i}", {"ev": i}) for i in range(n) if state["games"].get(f"ev{i}") != f"d{i}"))
    monkeypatch.setattr(sender.hh, "pack", lambda family, sport, comp, games: {
        "id": "p" + "-".join(str(g["ev"]) for g in games), "packet": games})
    root = tmp_path / "gh"
    root.mkdir()
    return root


class Clock:
    def __init__(self, monkeypatch):
        self.t = 1000.0
        monkeypatch.setattr(sender.time, "monotonic", lambda: self.t)
        self.pauses = []

    def pause(self, s):
        self.pauses.append(s)
        self.t += s


def test_transient_503_with_retry_after_is_retried_inside_the_budget(tmp_path, monkeypatch):
    root, clock = _games_root(tmp_path, monkeypatch), Clock(monkeypatch)
    calls = []

    def send(body=None, packet_id=None, family=None):
        calls.append("post" if body is not None else "get")
        if len(calls) == 1:
            raise _http(503, "7")
        if body is not None:
            return {"id": body["id"], "state": "accepted_not_committed"}
        return {"id": packet_id, "state": "applied", "rows": 1}

    out = sender.upload(root, "nba", seconds=240, send=send, pause=clock.pause)
    assert out["state"] == "caught_up" and out["packets"] == 1
    assert calls[:2] == ["post", "post"] and 7 in clock.pauses


def test_transient_error_on_a_receipt_poll_is_retried(tmp_path, monkeypatch):
    root, clock = _games_root(tmp_path, monkeypatch), Clock(monkeypatch)
    polls = []

    def send(body=None, packet_id=None, family=None):
        if body is not None:
            return {"id": body["id"], "state": "accepted_not_committed"}
        polls.append(packet_id)
        if len(polls) == 1:
            raise urllib.error.URLError("reset")
        return {"id": packet_id, "state": "applied", "rows": 1}

    assert sender.upload(root, "nba", seconds=240, send=send, pause=clock.pause)["state"] == "caught_up"


def test_a_dropped_packet_is_resent_after_three_confirmed_absences(tmp_path, monkeypatch):
    root, clock = _games_root(tmp_path, monkeypatch), Clock(monkeypatch)
    posts, kept = [], set()

    def send(body=None, packet_id=None, family=None):
        if body is not None:
            posts.append(body["id"])
            if len(posts) > 1:                       # the first copy was dropped by the server's writer
                kept.add(body["id"])
            return {"id": body["id"], "state": "accepted_not_committed"}
        if packet_id in kept:
            return {"id": packet_id, "state": "applied", "rows": 1}
        return {"id": packet_id, "state": "not_received"}

    out = sender.upload(root, "nba", seconds=240, send=send, pause=clock.pause)
    assert out["state"] == "caught_up" and out["packets"] == 1 and len(posts) == 2


def test_a_packet_that_never_arrives_ends_awaiting_commit_with_bounded_resends(tmp_path, monkeypatch):
    root, clock = _games_root(tmp_path, monkeypatch), Clock(monkeypatch)
    posts = []

    def send(body=None, packet_id=None, family=None):
        if body is not None:
            posts.append(body["id"])
            return {"id": body["id"], "state": "accepted_not_committed"}
        return {"id": packet_id, "state": "not_received"}

    out = sender.upload(root, "nba", seconds=240, send=send, pause=clock.pause)
    assert out["state"] == "awaiting_commit" and out["packets"] == 0
    assert len(posts) == 1 + sender.RESENDS
    assert not (root / "existing-handoff" / "nba.json").exists()       # nothing committed without a receipt


def test_retry_after_beyond_the_budget_stops_without_sending_early(tmp_path, monkeypatch):
    root, clock = _games_root(tmp_path, monkeypatch), Clock(monkeypatch)
    posts = []

    def send(body=None, packet_id=None, family=None):
        posts.append(body is not None)
        raise _http(429, "600")

    out = sender.upload(root, "nba", seconds=240, send=send, pause=clock.pause)
    assert out["state"] == "awaiting_commit" and posts == [True]


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_a_client_error_still_stops_the_run_at_once(tmp_path, monkeypatch, code):
    root, clock = _games_root(tmp_path, monkeypatch), Clock(monkeypatch)
    calls = []

    def send(body=None, packet_id=None, family=None):
        calls.append(1)
        raise _http(code)

    with pytest.raises(urllib.error.HTTPError):
        sender.upload(root, "nba", seconds=240, send=send, pause=clock.pause)
    assert len(calls) == 1
