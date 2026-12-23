"""sw-1 (Dec 23 2026): the half of the watch that runs on GitHub (scripts/site_watch_outside.py) against a pretend GitHub and a pretend
web, on a clock moved by hand. No network. One issue per problem and one closing, "the watch itself is down", what cannot be read is
neither told nor over, the keeper is brought back, and at the end both real halves together for four days."""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

import site_watch as sw
from tests.test_site_watch_1223 import T0, D, H, M, breaker, facts

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("site_watch_outside", ROOT / "scripts" / "site_watch_outside.py")
out = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(out)
WORKFLOW = (ROOT / ".github/workflows/site-watch.yml").read_text(encoding="utf-8")


def iso(t):
    return sw._iso(int(t))


class Hub:
    """GitHub, as far as the script uses it, and the three addresses it looks at."""

    def __init__(self):
        self.now, self.issues, self.writes, self.asked = T0, [], [], []
        self.keeper = [self.run(1, status="in_progress")]
        self.hardrock = [self.run(k, conclusion="success") for k in range(12)]
        self.up = {"site": True, "domain": True, "sports": True}
        self.doc = self.inside()
        self.fail = {}                       # "GET /issues" -> the status it answers with

    def run(self, k, status="completed", conclusion=None, age=0):
        return {"id": k, "status": status, "conclusion": conclusion, "head_branch": "main", "created_at": iso(self.now - age), "updated_at": iso(self.now - age)}

    def inside(self, wrong=(), watching=(), age=60, up_s=5 * H, **k):
        return {"on": True, "repairs": True, "looked_at": iso(self.now - age), "look_age_s": age, "up_s": up_s, "state": "wrong" if wrong else "ok",
                "wrong": [{"id": i, "text": "text from outside", "for_s": s} for i, s in dict(wrong).items()], "watching": list(watching), **k}

    # ---- the web
    def get(self, url, timeout=0):
        self.asked.append(url)
        name = {out.SITE: "site", out.DOMAIN: "domain", out.SPORTS: "sports"}[re.match(r"https://[^/]+", url)[0]]
        up = self.up[name]
        up = up() if callable(up) else up
        if url.endswith("/health/watch?from=outside"):
            return self.doc if isinstance(self.doc, tuple) else (200, self.doc() if callable(self.doc) else self.doc)
        return (200, {"ok": True}) if up else (0, None)

    def sleep(self, s):
        self.now += s

    # ---- GitHub
    def req(self, method, path, body=None):
        code = self.fail.get(f"{method} {path.split('?')[0]}")
        if method != "GET":
            self.writes.append((method, path, body))
        if code is not None and not (code == 422 and "assignees" not in (body or {})):
            return code, {}
        if method == "GET":
            if path.startswith("/issues?"):
                assert f"labels={out.LABEL}" in path and "state=all" in path
                return 200, sorted(self.issues, key=lambda i: -i["number"])[:100]
            runs = self.keeper if out.KEEPER in path else self.hardrock
            return 200, {"workflow_runs": runs}
        if path == "/labels":
            return 201, {}
        if path == "/issues":
            self.issues.append({"number": len(self.issues) + 1, "state": "open", "title": body["title"], "body": body["body"], "labels": body["labels"],
                                "assignees": body.get("assignees", []), "user": {"login": out.BOT}, "created_at": iso(self.now), "closed_at": None})
            return 201, {}
        if path.startswith("/issues/"):
            i = self.issues[int(path.split("/")[2]) - 1]
            i.update(title=body["title"], state=body["state"], closed_at=iso(self.now))
            return 200, {}
        if path.endswith("/dispatches"):
            self.keeper = [self.run(len(self.keeper) + 50, status="queued"), *self.keeper]
            return 204, {}
        raise AssertionError((method, path))

    def look(self, *argv, wait=10 * M):
        """One run of the job, ten minutes after the one before."""
        t0 = self.now
        assert out.main(argv, get=self.get, sleep=self.sleep, clock=lambda: self.now) == 0
        self.now = max(self.now, t0 + wait)

    def titles(self, state="open"):
        return [i["title"] for i in self.issues if i["state"] == state]


@pytest.fixture
def hub(monkeypatch):
    for k in (sw.FLAG, sw.REPAIR_FLAG, "DRILL", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/grader")
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "someone")
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_SECRETVALUE")
    h = Hub()
    monkeypatch.setattr(out.gh, "_req", h.req)
    return h


SLIPS = "The ready-made slip list is old"


# ------------------------------------------------------------------------------------------------------------------ telling the owner

def test_all_well_writes_nothing(hub):
    for _ in range(5):
        hub.look()
    assert hub.writes == [] and len(hub.asked) == 5 * 4, "four small questions a run"


def test_one_issue_for_a_problem_and_one_closing(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    for _ in range(100):
        hub.look()
    assert hub.titles() == ["Wrong now: " + SLIPS] and len(hub.issues) == 1
    i = hub.issues[0]
    assert i["assignees"] == ["someone"] and i["labels"] == [out.LABEL], "assigned, so GitHub mails it"
    assert f"- {SLIPS} (for 61 min)" in i["body"] and "/admin/watch" in i["body"] and "text from outside" not in i["body"]
    hub.doc = hub.inside()
    for _ in range(5):
        hub.look()
    assert hub.titles("closed") == ["Over: " + SLIPS] and hub.titles() == []
    assert [m for m, _, _ in hub.writes] == ["POST", "POST", "PATCH"], "the label once, the issue, its closing"


def test_what_is_still_watched_old_or_not_readable_is_not_over(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    for doc in (hub.inside(watching=["slip_list"]), hub.inside(age=25 * M), (404, None), (429, None), (500, None), (0, None), (200, {"x": 1}), (200, None)):
        hub.doc = doc
        hub.look()
        assert "Wrong now: " + SLIPS in hub.titles(), doc
    hub.up["site"] = False
    hub.look()
    assert "Wrong now: " + SLIPS in hub.titles() and len([i for i in hub.issues if SLIPS in i["title"]]) == 1


def test_two_problems_are_two_issues_and_many_at_once_are_one(hub):
    hub.doc = hub.inside({"slip_list": 3700, "nba_board": 2800})
    hub.look()
    assert len(hub.issues) == 2
    hub.doc = hub.inside({"slip_list": 3700, "nba_board": 2800, "soccer_lines": 1, "tennis_lines": 1, "books_all": 1})
    hub.look()
    assert len(hub.issues) == 3 and hub.issues[2]["title"] == "Wrong now: 3 things on the site"
    assert all(t in hub.issues[2]["body"] for t in ("Soccer lines are old", "Tennis lines are old", "No sportsbook price is being read"))
    hub.doc = hub.inside({"tennis_lines": 1})
    hub.look()
    assert hub.titles() == ["Wrong now: 3 things on the site"], "open until all three are over"
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles() == [] and len(hub.issues) == 3


def test_no_more_than_eight_messages_a_day(hub):
    ids = [r.id for r in sw.RULES if r.wrong][:30]
    for k in ids:                            # a new problem at every look, all day
        hub.doc = hub.inside({k: 10})
        hub.look()
    assert len(hub.issues) == out.PER_DAY
    hub.now += D
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    assert len(hub.issues) == out.PER_DAY + 1


def test_an_issue_the_owner_closes_is_not_opened_again_that_day(hub):
    began = hub.now - H
    hub.doc = lambda: hub.inside({"slip_list": hub.now - began})
    hub.look()
    hub.issues[0].update(state="closed", closed_at=iso(hub.now))
    for _ in range(20):
        hub.look()
    assert len(hub.issues) == 1, "he knows"
    hub.doc = lambda: hub.inside({"slip_list": 600})       # it was over and is back: a new problem
    hub.look()
    assert len(hub.issues) == 2


def test_only_its_own_issues_count(hub):
    mark = "<!-- site-watch: slip_list -->"
    base = {"state": "open", "title": "x", "body": mark, "labels": [out.LABEL], "assignees": [], "created_at": iso(T0), "closed_at": None}
    hub.issues += [{**base, "number": 1, "user": {"login": "stranger"}}, {**base, "number": 2, "user": {"login": out.BOT}, "pull_request": {}},
                   {**base, "number": 3, "user": {"login": out.BOT}, "body": None}, {**base, "number": 4, "user": None}]
    hub.look()
    assert hub.writes == [], "nobody else's issue is closed"
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    assert len(hub.issues) == 5, "and nobody else's issue keeps a message back"


def test_no_list_of_issues_means_no_message(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    for code in (0, 403, 404, 410, 500, 502):
        hub.fail["GET /issues"] = code
        hub.look()
    assert hub.writes == [], "it would repeat itself every ten minutes"
    hub.fail.clear()
    hub.look()
    assert len(hub.issues) == 1


def test_a_refused_assignee_is_left_out_and_a_lost_answer_is_not_repeated(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    hub.fail["POST /issues"] = 422
    hub.look()
    assert len(hub.issues) == 1 and hub.issues[0]["assignees"] == []
    hub.doc = hub.inside({"slip_list": 3700, "nba_board": 1})
    hub.fail["POST /issues"], hub.writes = 0, []
    hub.look()
    assert len([w for w in hub.writes if w[1] == "/issues"]) == 1
    hub.fail.clear()
    hub.look()
    assert len(hub.issues) == 2, "the next run sees that it does not exist"


def test_words_come_from_our_own_table(hub):
    hub.doc = hub.inside({"nobody_knows_me": 5, "<b>x": 5, "a b": 5, "": 5})
    hub.look()
    assert hub.titles() == ["Wrong now: Something else members see is wrong"]
    assert "<b>" not in hub.issues[0]["body"] and "text from outside" not in json.dumps(hub.issues)
    assert all(re.fullmatch(r"[a-z0-9_]{2,40}", r.id) for r in sw.RULES), "every id fits the marker"
    for rid in out.TEXT:
        assert rid not in sw.BY_ID


# --------------------------------------------------------------------------------------------------------- the watch or the site is down

def test_the_watch_itself_is_down(hub):
    """Its thread died: the site answers, the last look gets older."""
    looked = hub.now
    hub.doc = lambda: hub.inside(age=hub.now - looked)
    for _ in range(3):
        hub.look()
    assert hub.issues == [], "20 minutes are allowed"
    for _ in range(20):
        hub.look()
    assert hub.titles() == ["Wrong now: The watch inside the site has stopped looking"] and len(hub.issues) == 1
    hub.doc = lambda: hub.inside(age=60)
    hub.look()
    assert hub.titles("closed") == ["Over: The watch inside the site has stopped looking"]


def test_a_site_that_has_just_started_is_given_time(hub):
    for age, up in ((None, 60), (3 * H, 20 * M), (None, 34 * M)):
        hub.doc = {**hub.inside(up_s=up), "look_age_s": age}
        hub.look()
    assert hub.issues == []
    hub.doc = {**hub.inside(up_s=40 * M), "look_age_s": None}
    hub.look()
    assert hub.titles() == ["Wrong now: The watch inside the site has stopped looking"]


def test_a_release_is_never_an_outage_and_a_real_one_is_told_once(hub):
    back = hub.now + 4 * M
    hub.up["site"] = hub.up["domain"] = lambda: hub.now >= back
    hub.look()
    assert hub.issues == [], "four minutes away: a release"
    back = hub.now + 3 * H
    for _ in range(17):
        hub.look()
    assert hub.titles() == ["Wrong now: The site does not answer"] and len(hub.issues) == 1
    hub.now = back
    hub.look()
    assert hub.titles() == [] and hub.titles("closed") == ["Over: The site does not answer"]


def test_a_restart_is_told_before_the_new_process_has_looked(hub):
    for k in range(4):                                     # it restarts every ten minutes and never gets as far as a look
        hub.doc = {**hub.inside({"site_restarted": 60 + k * 600}, up_s=60), "look_age_s": (30 + 10 * k) * M}
        hub.look()
    assert hub.titles() == ["The site restarted without a release"] and len(hub.issues) == 1
    body = hub.issues[0]["body"]
    assert "- The site restarted without a release (60 s ago)" in body and "came back by itself" in body and "has not been repaired" not in body
    hub.doc = {**hub.inside({"slip_list": 9999}, up_s=60), "look_age_s": 40 * M}
    hub.look()
    assert len(hub.issues) == 1 and hub.titles(), "an old look still says nothing about boards, and nothing is over"
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles("closed") == ["Over: The site restarted without a release"]


def test_our_own_address_and_the_sports_service(hub):
    hub.up["domain"] = False
    hub.look()
    assert hub.titles() == ["Wrong now: propsgrader.com does not open, although the server behind it answers"]
    hub.up.update(domain=True, sports=False)
    hub.doc = hub.inside({"sports_down": 900})             # seen from both sides
    hub.look()
    hub.look()
    assert hub.titles() == ["Wrong now: The sports service does not answer"] and len(hub.issues) == 2
    hub.up["sports"] = True
    hub.doc = hub.inside(watching=["sports_down"])
    hub.look()
    assert len(hub.titles()) == 1, "both sides have to see it back"
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles() == []


def test_any_answer_of_our_own_address_counts_but_not_a_gateway_error():
    good = out.ASK["domain"][1]
    assert good(200, None) and good(301, None) and good(403, None) and good(429, None)
    assert not good(0, None) and not good(502, None) and not good(521, None)
    site = out.ASK["site"][1]
    assert site(200, {"ok": True}) and not site(200, None) and not site(200, {"ok": False}) and not site(503, {"ok": True})


def test_switched_off_on_the_site_is_silent_everywhere(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    hub.keeper, hub.writes = [], []
    hub.doc = {"on": False}
    hub.up["sports"] = False
    hub.look()
    assert hub.writes == [] and len(hub.titles()) == 1, "nothing told, nothing repaired, nothing closed"


# ------------------------------------------------------------------------------------------------------------- the keeper and Hard Rock

def dispatches(hub):
    return [p for m, p, _ in hub.writes if p.endswith("/dispatches")]


def test_a_dead_keeper_is_started_again(hub):
    hub.keeper = [hub.run(1, conclusion="failure", age=3 * H)]
    hub.look()
    assert dispatches(hub) == [f"/actions/workflows/{out.KEEPER}/dispatches"] and hub.issues == [], "repaired: nobody is told"
    hub.look()
    assert len(dispatches(hub)) == 1


def test_a_keeper_that_keeps_dying_is_started_once_an_hour_and_told(hub):
    hub.keeper = [hub.run(1, conclusion="failure", age=3 * H)]
    for _ in range(12):
        hub.look()
        hub.keeper[0].update(status="completed", conclusion="failure")          # dead again at once
    assert len(dispatches(hub)) == 2 and len(hub.issues) == 1 and "job runner on GitHub has stopped" in hub.issues[0]["title"]
    hub.keeper = [hub.run(99, status="in_progress")]
    hub.look()
    assert hub.titles() == []


def test_the_keeper_is_left_alone_when_it_runs_hands_over_or_cannot_be_read(hub, monkeypatch):
    for status in out.gh.IN_FLIGHT:
        hub.keeper = [hub.run(2, status=status), hub.run(1, conclusion="success", age=6 * H)]
        hub.look()
    hub.keeper = [hub.run(1, conclusion="success", age=2 * M)]                   # the next one has not registered yet
    hub.look()
    hub.fail[f"GET /actions/workflows/{out.KEEPER}/runs"] = 500
    hub.look()
    assert hub.writes == []
    hub.fail.clear()
    hub.keeper = [hub.run(1, conclusion="failure", age=3 * H)]
    monkeypatch.setenv(sw.REPAIR_FLAG, "0")
    hub.look()
    assert dispatches(hub) == [] and len(hub.issues) == 1, "repairs off: told, not started"
    monkeypatch.delenv(sw.REPAIR_FLAG)
    hub.doc = hub.inside(repairs=False)                    # switched off on the site only
    hub.look()
    assert dispatches(hub) == []


def test_hard_rock_failing_for_an_hour_is_one_message_with_the_inner_one(hub):
    hub.hardrock = [hub.run(k, conclusion="failure") for k in range(11)] + [hub.run(11, conclusion="success")]
    hub.look()
    hub.hardrock = [hub.run(k, conclusion="failure") for k in range(5)]          # too few runs to say
    hub.look()
    assert hub.issues == []
    hub.hardrock = [hub.run(k, conclusion="failure") for k in range(12)]
    hub.look()
    hub.doc = hub.inside({"book_hardrockbet": 11000})
    hub.look()
    assert hub.titles() == ["Wrong now: Hard Rock prices are old"] and len(hub.issues) == 1
    hub.hardrock[0]["conclusion"] = "success"
    hub.look()
    assert len(hub.titles()) == 1, "read again, but the prices on the board are still old"
    for doc in (hub.inside(watching=["book_hardrockbet"]), (429, None)):
        hub.doc = doc
        hub.look()
        assert len(hub.titles()) == 1, "both sides have to see it back"
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles() == []


# ------------------------------------------------------------------------------------------------------------------- the job around it

def test_the_drill_sends_one_test_message_that_closes_by_itself(hub, monkeypatch):
    monkeypatch.setenv("DRILL", "true")
    hub.look()
    assert hub.titles() == ["Wrong now: This is a test message from the site watch"] and "messages from the site watch work" in hub.issues[0]["body"]
    monkeypatch.setenv("DRILL", "false")
    hub.look()
    assert hub.titles() == [] and len(hub.issues) == 1
    for _ in range(out.PER_DAY + 2):
        hub.look("--drill")
        hub.look()
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    assert hub.titles() == ["Wrong now: " + SLIPS], "test messages never use up the day's real ones"


def test_the_log_names_what_it_did_and_never_the_token(hub, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "s.md"))
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    said, saved = capsys.readouterr().out, (tmp_path / "s.md").read_text(encoding="utf-8")
    assert "Told: Wrong now: " + SLIPS in said and "- Answers: site yes, domain yes, sports yes" in saved and "SECRETVALUE" not in said + saved
    assert "The watch inside: last look 60 s ago, 1 wrong, 0 being watched" in said
    hub.doc = {**hub.inside(up_s=60), "look_age_s": None}
    hub.look()
    assert "The watch inside: no look yet, 0 wrong" in capsys.readouterr().out


def test_fetch_never_raises(monkeypatch):
    import http.client
    import io
    import urllib.error

    class R(io.BytesIO):
        status = 200

    def answers(x):
        def go(req, timeout):
            assert "Authorization" not in req.headers and timeout == out.ASK_S
            if isinstance(x, Exception):
                raise x
            return R(x)
        monkeypatch.setattr(out.urllib.request, "urlopen", go)
        return out.fetch("https://example.test/")
    assert answers(b'{"a": 1}') == (200, {"a": 1})
    assert answers(b"<html>") == (200, None) and answers(b"[1]") == (200, None)
    assert answers(urllib.error.HTTPError("u", 503, "x", {}, None)) == (503, None)
    for e in (urllib.error.URLError("x"), TimeoutError(), ConnectionResetError(), http.client.IncompleteRead(b""), ValueError("bad"), OSError()):
        assert answers(e) == (0, None)


def test_the_workflow_file():
    assert re.search(r"^  workflow_dispatch:\n    inputs:\n      drill:", WORKFLOW, re.M) and re.search(r"^  push:\n    branches: \[main\]", WORKFLOW, re.M)
    assert re.search(r"^permissions:\n  contents: read\n  issues: write\n  actions: write\n[a-z]", WORKFLOW, re.M), "and not one permission more"
    assert "cancel-in-progress: false" in WORKFLOW and "if: vars.SCOUT_SITE_WATCH != '0'" in WORKFLOW
    assert "run: python scripts/site_watch_outside.py" in WORKFLOW and "pip install" not in WORKFLOW
    assert set(re.findall(r"secrets\.([A-Z_]+)", WORKFLOW)) == {"GITHUB_TOKEN"}, "no key of ours is needed"
    limit = int(re.search(r"timeout-minutes: (\d+)", WORKFLOW)[1]) * 60
    worst = out.TRIES * len(out.ASK) * out.ASK_S + (out.TRIES - 1) * out.GAP_S + out.ASK_S + 30 * 6
    assert worst < limit, "the slowest look, everything timing out, still ends by itself"
    assert out.TRIES * out.GAP_S >= 5 * M


def test_the_keeper_starts_it_every_ten_minutes():
    assert out.gh.TARGETS["site-watch.yml"] == 10 * M and list(out.gh.TARGETS)[0] == out.HARDROCK
    assert (ROOT / ".github/workflows" / out.KEEPER).exists() and (ROOT / ".github/workflows" / out.HARDROCK).exists()


def test_it_needs_nothing_but_the_standard_library():
    import subprocess
    code = ("import sys; sys.path[:] = [p for p in sys.path if 'site-packages' not in p]; sys.argv = ['x']; sys.path.insert(0, 'scripts'); "
            "import site_watch_outside; print(sorted(m for m in ('server', 'requests', 'workspace_api', 'psycopg2') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-S", "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "[]", r.stderr[-400:]


# ----------------------------------------------------------------------------------------------------------------- both halves together

def test_both_halves_for_four_days(hub, monkeypatch, tmp_path):
    """The real watch on the site and the real job on GitHub: releases every 40 minutes, two real problems, one hiccup, one outage."""
    from types import SimpleNamespace
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(sw.REPAIR_FLAG, "0")
    sw.reset()
    box = {"started": T0 - 5 * H}
    stops = {"nba_board": (T0 + 6 * H, T0 + 11 * H), "lol_prizepicks": (T0 + 30 * H, T0 + 33 * H), "slip_list": (T0 + 50 * H, T0 + 50 * H + 40 * M)}
    outage = (T0 + 70 * H, T0 + 72 * H)

    def gather(srv, now):
        f = facts(now, now - box["started"])
        for rid, (a, b) in stops.items():
            if a <= now < b:
                breaker(rid)(f, now, a)
        return f
    monkeypatch.setattr(sw, "gather", gather)
    down = lambda: outage[0] <= hub.now < outage[1]      # noqa: E731
    hub.up["site"] = hub.up["domain"] = lambda: not down()
    hub.doc = lambda: sw.public(hub.now - box["started"], hub.now)
    next_look, next_job, next_release = T0, T0 + M, T0 + 40 * M
    while hub.now < T0 + 4 * D:
        t = min(next_look, next_job, next_release)
        hub.now = max(hub.now, t)
        if t == next_release:                              # memory gone, first look five minutes after the start
            sw.reset()
            box["started"], next_look, next_release = hub.now, hub.now + sw.FIRST_S, hub.now + 40 * M
        elif t == next_look:
            if not down():
                sw.look(SimpleNamespace(), hub.now)
            next_look = hub.now + sw.LOOK_S
        else:
            at = hub.now
            hub.look(wait=0)
            next_job = max(at + 10 * M, hub.now)
    told = [(i["title"].removeprefix("Over: "), i["state"], out.gh._ts(i["created_at"]) - T0, out.gh._ts(i["closed_at"]) - T0) for i in hub.issues]
    assert [t for t, _, _, _ in told] == ["The NBA board is old", "LoL lines from PrizePicks are old", "The site does not answer"]
    for (_, state, opened, closed), (a, b), limit in zip(told, (stops["nba_board"], stops["lol_prizepicks"], outage), (45 * M, 30 * M, 5 * M)):
        assert state == "closed" and a - T0 + limit < opened < a - T0 + limit + 30 * M and b - T0 < closed < b - T0 + 35 * M
    sw.reset()
