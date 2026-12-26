"""sw-1 (Dec 23 2026): the half of the watch that runs on GitHub (scripts/site_watch_outside.py) against a pretend GitHub and a pretend
web, on a clock moved by hand. No network. One issue per problem, what is urgent is never held back, small things over the day's limit
are collected in one list, a message GitHub refuses is never called told, "the watch itself is down", what cannot be read is neither
told nor over, the keeper is brought back, and at the end both real halves together: Dec 23's four restarts, and four days."""
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import site_watch as sw
from tests.test_site_watch_1223 import T0, D, H, M, breaker, facts, memory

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
        self.now, self.issues, self.writes, self.asked, self.mails, self.comments, self.said = T0, [], [], [], [], [], ""
        self.keeper = [self.run(1, status="in_progress")]
        self.hardrock = [self.run(k, conclusion="success") for k in range(12)]
        self.up = {"site": True, "domain": True, "sports": True}
        self.takes = {}                      # name -> seconds its answer takes; longer than the question waits = no answer
        self.merged = T0 - 30 * D            # when this job became part of main
        self.doc = self.inside()
        self.fail = {}                       # "GET /issues" -> the status it answers with

    def run(self, k, status="completed", conclusion=None, age=0):
        return {"id": k, "status": status, "conclusion": conclusion, "head_branch": "main", "created_at": iso(self.now - age), "updated_at": iso(self.now - age)}

    def inside(self, wrong=(), watching=(), age=60, **k):
        """What the watch inside says. wrong: {row id: seconds it has lasted, or (that, since it was last told, times today[, since it was
        last read as wrong, else at the last look])}"""
        items = [{"id": i, "text": "text from outside", "read_s": age, **dict(zip(("for_s", "last_s", "times", "read_s"), s if isinstance(s, tuple) else (s, s, 1)))}
                 for i, s in dict(wrong).items()]
        return {"on": True, "repairs": True, "looked_at": iso(self.now - age), "look_age_s": age, "starting": False, "state": "wrong" if wrong else "ok",
                "wrong": items, "watching": list(watching), "ended": {}, **k}

    # ---- the web
    def get(self, url, timeout=0):
        self.asked.append(url)
        name = {out.SITE: "site", out.DOMAIN: "domain", out.SPORTS: "sports"}[re.match(r"https://[^/]+", url)[0]]
        inner = url.endswith("/health/watch?from=outside")
        takes = self.takes.get("inner" if inner else name, 0)
        up = self.up[name]
        up = up() if callable(up) else up
        self.now += min(takes, timeout)
        if takes >= timeout and takes:
            return 0, None
        if inner:
            return self.doc if isinstance(self.doc, tuple) else (200, self.doc() if callable(self.doc) else self.doc)
        return (200, {"ok": True}) if up else (0, None)

    def sleep(self, s):
        self.now += s

    # ---- GitHub
    @staticmethod
    def response(issue):
        return {**issue, "assignees": [{"login": login} for login in issue.get("assignees") or []]}

    def req(self, method, path, body=None):
        code = self.fail.get(f"{method} {re.sub('[0-9]+', '#', path.split('?')[0])}")
        if method != "GET":
            self.writes.append((method, path, body))
        if code is not None and not (code == 422 and path == "/issues" and "assignees" not in (body or {})):
            return code, {}
        if method == "GET":
            if path.startswith("/issues?"):
                state = re.search(r"[?&]state=(open|closed)&", path)[1]
                assert f"labels={out.LABEL}&" in path and "sort=updated&direction=desc&per_page=100" in path
                return 200, sorted((self.response(i) for i in self.issues if i["state"] == state), key=lambda i: i.get("updated_at") or "", reverse=True)[:100]
            if "/comments?since=" in path:
                since = re.search(r"since=([^&]+)&per_page=100$", path)[1]
                return 200, [c for c in self.comments if c["issue"] == int(path.split("/")[2]) and c["created_at"] >= since]
            if path.endswith("/" + out.SELF):
                return 200, {"created_at": iso(self.merged)}
            runs = self.keeper if out.KEEPER in path else self.hardrock
            return 200, {"workflow_runs": runs}
        if path == "/labels":
            return 201, {}
        if path == "/issues":
            self.issues.append({"number": len(self.issues) + 1, "state": "open", "title": body["title"], "body": body["body"], "labels": body["labels"],
                                "assignees": body.get("assignees", []), "user": {"login": out.BOT}, "created_at": iso(self.now), "closed_at": None,
                                "updated_at": iso(self.now), "opened": body["body"]})
            self.mails.append((self.now, body["title"]))
            return 201, self.response(self.issues[-1])
        if path.startswith("/issues/"):
            i = self.issues[int(path.split("/")[2]) - 1]
            i["updated_at"] = iso(self.now)
            if path.endswith("/comments"):
                self.mails.append((self.now, body["body"]))
                self.comments.append({"issue": i["number"], "body": body["body"], "user": {"login": out.BOT}, "created_at": iso(self.now)})
                return 201, {}
            assert set(body) <= {"title", "body", "state", "state_reason"}
            if body.get("state", i["state"]) != i["state"]:
                i["closed_at"] = iso(self.now) if body["state"] == "closed" else None
                if body["state"] == "open":      # "Reopened #521." is a mail of its own
                    self.mails.append((self.now, "Reopened: " + i["title"]))
            i.update({k: v for k, v in body.items() if k != "state_reason"})
            return 200, {}
        if path.endswith("/dispatches"):
            self.keeper = [self.run(len(self.keeper) + 50, status="queued"), *self.keeper]
            return 204, {}
        raise AssertionError((method, path))

    def look(self, *argv, wait=10 * M, ends=0):
        """One run of the job, ten minutes after the one before. ends: 0 = green, 1 = red."""
        t0, lines = self.now, []
        keep, out.print = out.__dict__.get("print"), lambda line, **k: lines.append(line)
        try:
            code = out.main(argv, get=self.get, sleep=self.sleep, clock=lambda: self.now)
        finally:
            if keep is None:
                del out.print
            else:
                out.print = keep
        self.said = "\n".join(lines)
        assert code == ends, self.said
        self.now = max(self.now, t0 + wait)

    def titles(self, state="open"):
        return [i["title"] for i in self.issues if i["state"] == state]

    def close(self, n):
        """The owner closes issue n by hand."""
        self.issues[n - 1].update(state="closed", closed_at=iso(self.now), updated_at=iso(self.now))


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


SLIPS, SOCCER, TENNIS, NBA = ("The ready-made slip list is old", "Soccer lines are old", "Tennis lines are old", "The NBA board is old or empty")
SMALL = [r.id for r in sw.RULES if r.wrong and r.id not in sw.OUTSIDE and r.id not in ("sports_down", "book_hardrockbet")]


# ------------------------------------------------------------------------------------------------------------------ telling the owner

def test_all_well_writes_nothing(hub):
    for _ in range(5):
        hub.look()
    assert hub.writes == [] and len(hub.asked) == 5 * 4, "four small questions a run"


def test_one_issue_for_a_problem_and_one_closing(hub):
    hub.doc = lambda: hub.inside({"slip_list": hub.now - T0 + 3700})
    for _ in range(100):
        hub.look()
    assert hub.titles() == ["Wrong now: " + SLIPS] and len(hub.issues) == 1 and len(hub.mails) == 1
    i = hub.issues[0]
    assert i["assignees"] == ["someone"] and i["labels"] == [out.LABEL], "assigned, so GitHub mails it"
    assert f"- {SLIPS} (for 61 min, since " in i["body"] and "/admin/watch" in i["body"] and "text from outside" not in i["body"]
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


def test_two_small_problems_are_two_issues_and_many_at_once_are_one_list(hub):
    hub.doc = hub.inside({"slip_list": 3700, "nba_board": 2800})
    hub.look()
    assert hub.titles() == ["Wrong now: " + SLIPS, "Wrong now: " + NBA]
    hub.doc = hub.inside({"slip_list": 3700, "nba_board": 2800, "soccer_lines": 1, "tennis_lines": 1, "books_all": 1})
    hub.look()
    assert len(hub.issues) == 3 and hub.issues[2]["title"] == "Wrong now: 3 things on the site"
    assert all(f"- {t}" in hub.issues[2]["body"] for t in (SOCCER, TENNIS, "No sportsbook price is being read"))


def test_a_member_of_the_list_that_ends_leaves_it_and_one_that_comes_back_is_told_again(hub):
    """Dec 23's review: four things at once became one issue, and it stayed as it was while three of them ended and one came back worse."""
    hub.doc = hub.inside({"soccer_lines": 3000, "tennis_lines": 3000, "books_all": 3000, "nfl_board": 3000})
    hub.look()
    body = lambda: hub.issues[0]["body"]      # noqa: E731
    hub.doc = hub.inside({"tennis_lines": 3600})
    hub.look()
    assert hub.titles() == ["Wrong now: 1 thing on the site"] and SOCCER not in body() and TENNIS in body(), "the list is what is wrong now"
    assert len(hub.mails) == 1, "an entry that left is no mail"
    hub.look()
    before = len(hub.writes)
    hub.look()
    assert len(hub.writes) == before, "nothing changed, nothing is written"
    hub.now += H
    hub.doc = hub.inside({"tennis_lines": 9000, "soccer_lines": 300, "nba_board": 100, "slip_list": 1})
    hub.look()
    assert hub.titles() == ["Wrong now: 4 things on the site"] and SOCCER in body() and len(hub.mails) == 2
    assert hub.mails[1][1].startswith("Also wrong now:") and SOCCER in hub.mails[1][1] and TENNIS not in hub.mails[1][1], "only what is new"
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles() == [] and hub.titles("closed") == ["Over: 4 things on the site"] and len(hub.issues) == 1


def test_what_goes_on_is_always_told_and_what_is_urgent_never_waits(hub):
    """Dec 23's review: a day's eight messages were used up by a slow board, and the site going down was told 24 hours later."""
    for k in SMALL[:20]:                     # a new small problem at every look, each over again at the next one
        hub.doc = hub.inside({k: 300})
        hub.look()
    alone = [i for i in hub.issues if "things" not in i["title"] and "1 thing" not in i["title"]]
    assert len(alone) == out.PER_DAY and len(hub.issues) == out.PER_DAY + 1, "eight of their own, the rest in one list"
    told = lambda k: any(out.text(k) in t for t in [*(t for _, t in hub.mails), *(i["opened"] for i in hub.issues)])      # noqa: E731
    assert all(told(k) for k in SMALL[:out.PER_DAY + out.FREE]) and not told(SMALL[19]), "gone again before the list's next mail was due"
    hub.doc = hub.inside({SMALL[20]: 300, "nba_board": 60})
    for _ in range(7):
        hub.look()
    assert told(SMALL[20]), "the list may wait an hour with a mail, and what goes on is on it"
    down = hub.now
    hub.up["site"] = hub.up["domain"] = False
    hub.look()
    assert "Wrong now: The site does not answer" in hub.titles() and hub.mails[-1][0] - down <= out.TRIES * out.GAP_S, "on the first run that sees it"


@pytest.mark.parametrize("rid", ["site_down", "domain_down", "sports_down", "too_slow", "watch_stopped", "keeper_down", "site_attention", "storage_attention"])
def test_every_urgent_row_is_told_at_once_on_the_worst_day(hub, rid):
    """site_attention stands for restarts, memory, errors, a slow site and people turned away (site_watch.BEHIND)."""
    assert rid in out.URGENT
    hub.issues = [{"number": n + 1, "state": "closed", "title": "Over: x", "body": f"<!-- site-watch: {k} {T0 - 60 * n} -->", "labels": [out.LABEL], "assignees": [],
                   "user": {"login": out.BOT}, "created_at": iso(T0 - H), "closed_at": iso(T0 - 60), "updated_at": iso(T0 - 60)} for n, k in enumerate(SMALL[:30])]
    bad = {"site_down": lambda: hub.up.update(site=False), "domain_down": lambda: hub.up.update(domain=False), "sports_down": lambda: hub.up.update(sports=False),
           "too_slow": lambda: hub.takes.update(site=12), "watch_stopped": lambda: setattr(hub, "doc", hub.inside(age=H)),
           "keeper_down": lambda: (setattr(hub, "keeper", [hub.run(1, conclusion="failure", age=3 * H)]),
                                   hub.fail.update({f"POST /actions/workflows/{out.KEEPER}/dispatches": 500}))}
    bad.get(rid, lambda: setattr(hub, "doc", hub.inside({rid: 60, **{k: 60 for k in SMALL[30:36]}})))()
    hub.look()
    assert "Wrong now: " + out.text(rid) in hub.titles(), "in an issue of its own, whatever else goes on"


def test_the_same_problem_back_within_a_day_is_one_mail_with_its_number(hub):
    """Dec 25, #521: a comment 03:39:28 and "reopened" 03:39:29 were two mails about one thing."""
    for k in range(1, 4):
        hub.doc = hub.inside({"nba_board": (3000, 60, k)})
        hub.look()
        hub.doc = hub.inside()
        hub.look()
    assert hub.titles("closed") == ["Over: " + NBA] * 3 and [t for _, t in hub.mails] == ["Wrong now: " + NBA] * 3
    assert ["time in 24 hours" in i["opened"] for i in hub.issues] == [False, True, True] and "The 3rd time in 24 hours." in hub.issues[2]["opened"]
    hub.now += D + H
    hub.doc = hub.inside({"nba_board": 3000})
    hub.look()
    assert len(hub.issues) == 4 and "time in 24 hours" not in hub.issues[3]["body"], "a day later it is a new one"


def test_an_issue_that_has_been_open_for_weeks_is_not_opened_twice(hub):
    """GitHub gives a hundred at a time, the last changed first."""
    hub.doc = hub.inside({"sports_down": 300})
    hub.look()
    hub.issues += [{**hub.issues[0], "number": n + 2, "state": "closed", "title": "Over: x", "body": f"<!-- site-watch: tennis_lines {T0} -->",
                    "closed_at": iso(T0 + 20 * D), "updated_at": iso(T0 + 20 * D)} for n in range(120)]
    hub.now = T0 + 21 * D
    hub.doc = hub.inside({"sports_down": 21 * D + 300})
    hub.look()
    assert hub.titles() == ["Wrong now: The sports service does not answer"] and len(hub.mails) == 1
    hub.doc = hub.inside({"sports_down": (22 * D, 60, 1)})
    hub.look()
    assert len(hub.mails) == 2 and hub.mails[1][1].startswith("Again: The sports service does not answer (for 22 d, since ")


def test_an_issue_the_owner_closes_is_not_opened_again_that_day(hub):
    began = hub.now - H
    hub.doc = lambda: hub.inside({"slip_list": hub.now - began})
    hub.look()
    hub.close(1)
    for _ in range(20):
        hub.look()
    assert len(hub.mails) == 1 and hub.titles() == [], "he knows"
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles("closed") == ["Over: " + SLIPS], "seen to be over: from here on it is news again"
    hub.doc = lambda: hub.inside({"slip_list": 600})
    hub.look()
    assert hub.titles() == ["Wrong now: " + SLIPS] and len(hub.mails) == 2


def test_a_further_restart_is_told_although_the_owner_closed_the_issue(hub):
    began = hub.now - 60
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, hub.now - began, 1)})
    hub.look()
    hub.close(1)
    hub.look()
    assert len(hub.mails) == 1
    again = hub.now
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, hub.now - again, 2)})
    hub.look()
    assert hub.titles() == ["Wrong now: The site needs attention"] and len(hub.mails) == 2 and "The 2nd time in 24 hours." in hub.issues[1]["opened"]


def test_an_outage_the_owner_closed_is_told_when_the_next_one_comes(hub):
    hub.up["site"] = hub.up["domain"] = False
    hub.look()
    hub.close(1)
    hub.look()
    assert len(hub.mails) == 1
    hub.up["site"] = hub.up["domain"] = True
    hub.look()
    hub.up["site"] = hub.up["domain"] = False
    hub.look()
    assert len(hub.mails) == 2 and hub.titles() == ["Wrong now: The site does not answer"]


def test_only_its_own_issues_count(hub):
    mark = "<!-- site-watch: slip_list -->"
    base = {"state": "open", "title": "x", "body": mark, "labels": [out.LABEL], "assignees": [], "created_at": iso(T0), "closed_at": None, "updated_at": iso(T0)}
    hub.issues += [{**base, "number": 1, "user": {"login": "stranger"}}, {**base, "number": 2, "user": {"login": out.BOT}, "pull_request": {}},
                   {**base, "number": 3, "user": {"login": out.BOT}, "body": None}, {**base, "number": 4, "user": None},
                   {**base, "number": 5, "user": {"login": out.BOT}, "body": "<!-- site-watch: fine 5 -->"}]
    hub.look()
    assert hub.writes == [], "nobody else's issue is closed"
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    assert len(hub.issues) == 6, "and nobody else's issue keeps a message back"


def test_an_issue_of_another_kind_of_mark_is_still_understood(hub):
    """One without times in its mark, as the first version wrote them."""
    hub.issues.append({"number": 1, "state": "open", "title": "Wrong now: " + SLIPS, "body": "<!-- site-watch: slip_list -->", "labels": [out.LABEL], "assignees": [],
                       "user": {"login": out.BOT}, "created_at": iso(T0 - 600), "closed_at": None, "updated_at": iso(T0 - 600)})
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look(ends=1)
    assert len(hub.issues) == 1 and hub.mails == [] and "owner assignment" in hub.said
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles("closed") == ["Over: " + SLIPS]


# --------------------------------------------------------------------------------------------------------------- when GitHub says no

def test_a_message_github_does_not_take_is_never_called_told(hub):
    """Dec 23's review: a 403 was written down as "Told", the run ended green, and the page said "You were told"."""
    hub.doc = hub.inside({"slip_list": 3700})
    for code in (403, 410, 500, 0):
        hub.fail["POST /issues"] = code
        hub.look(ends=1)
        assert f"NOT told: Wrong now: {SLIPS} (GitHub answered HTTP {code})" in hub.said and "\nTold:" not in hub.said and hub.issues == []
    hub.fail.clear()
    hub.look()
    assert f"Told: Wrong now: {SLIPS} (HTTP 201)" in hub.said and hub.titles() == ["Wrong now: " + SLIPS], "the next run tries again"


def test_no_list_of_issues_means_no_message_and_a_red_run(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    for code in (0, 403, 404, 410, 500, 502):
        hub.fail["GET /issues"] = code
        hub.look(ends=1)
        assert "NOT told: slip_list" in hub.said
    assert hub.writes == [], "it would repeat itself every ten minutes"
    hub.fail.clear()
    hub.look()
    assert len(hub.issues) == 1


def test_a_list_that_does_not_load_once_is_asked_for_again(hub, monkeypatch):
    real, tries = hub.req, []

    def req(method, path, body=None):
        if method == "GET" and path.startswith("/issues?"):
            tries.append(1)
            if len(tries) < 3:
                return 502, {}
        return real(method, path, body)
    monkeypatch.setattr(out.gh, "_req", req)
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    assert len(hub.issues) == 1 and len(tries) == 4, "the third try reads both lists"


def test_a_refused_assignee_is_left_out_and_a_lost_answer_is_not_repeated(hub):
    hub.doc = hub.inside({"slip_list": 3700})
    hub.fail["POST /issues"] = 422
    hub.look(ends=1)
    assert len(hub.issues) == 1 and hub.issues[0]["assignees"] == []
    assert "owner assignment" in hub.said and "Told:" not in hub.said
    hub.issues[0]["assignees"] = ["someone"]
    hub.doc = hub.inside({"slip_list": 3700, "nba_board": 1})
    hub.fail["POST /issues"], hub.writes = 0, []
    hub.look(ends=1)
    assert len([w for w in hub.writes if w[1] == "/issues"]) == 1
    hub.fail.clear()
    hub.look()
    assert len(hub.issues) == 2, "the next run sees that it does not exist"


def test_a_comment_that_is_refused_becomes_a_new_issue(hub):
    """The owner locked or deleted the old one: the message still has to go out."""
    hub.doc = hub.inside({"site_attention": (60, 60, 1)})
    hub.look()
    hub.fail["POST /issues/#/comments"] = 403
    hub.doc = hub.inside({"site_attention": (700, 60, 2)})
    hub.look()
    assert len(hub.issues) == 2 and "The 2nd time in 24 hours." in hub.issues[1]["body"]
    hub.fail["POST /issues/#/comments"] = 502
    hub.doc = hub.inside({"site_attention": (1400, 30, 3)})
    hub.look(ends=1)
    assert "NOT told: Again, the 3rd time" in hub.said
    hub.fail.clear()
    hub.look()
    assert "Told: Again, the 3rd time in 24 hours: The site needs attention" in hub.said
    for _ in range(3):
        hub.doc = hub.inside({"site_attention": (hub.now, hub.now - hub.mails[-1][0] + 60, 3)})
        hub.look()
    assert len(hub.mails) == 3 and len(hub.issues) == 2, "the old issue, still open and locked, does not speak up as well"


def test_words_come_from_our_own_table(hub):
    hub.doc = hub.inside({"nobody_knows_me": 5, "<b>x": 5, "a b": 5, "": 5})
    hub.look()
    assert hub.titles() == ["Wrong now: Something else members see is wrong"]
    assert "<b>" not in hub.issues[0]["body"] and "text from outside" not in json.dumps(hub.issues)
    assert all(out.ID.fullmatch(k) for k in (*sw.BY_ID, *sw.NEUTRAL, *out.TEXT)), "every id fits the marker"
    assert not {"fine", "seen", out.SEVERAL} & {*sw.BY_ID, *sw.NEUTRAL, *out.TEXT}, "words of the marker itself"
    for rid in (*out.TEXT, *sw.NEUTRAL):
        assert rid not in sw.BY_ID
    assert out._marks("nba_board 17 18 seen 16 fine 19") == {"nba_board": [17, 18], "seen": [16], "fine": [19]}


def test_strangers_read_nothing_about_memory_restarts_errors_or_storage(hub):
    """The issues of this repository are public."""
    hub.doc = hub.inside({"site_attention": 60, "storage_attention": 60, "nba_board": 60})
    hub.look()
    assert "Wrong now: The site needs attention" in hub.titles() and "Wrong now: The storage needs attention" in hub.titles()
    said = json.dumps([(i["title"], i["body"]) for i in hub.issues]).lower()
    assert not re.search(r"memor|restart|error|disk|full", said) and "/admin/watch on the site" in said
    assert not {rid for rid in sw.OUTSIDE if sw.BY_ID[rid].wrong.lower() in said}
    assert sw.OUTSIDE and set(sw.NEUTRAL) <= out.URGENT and not set(sw.OUTSIDE) & set(SMALL)


def test_a_refusal_closes_the_issue_in_those_words(hub):
    hub.doc = hub.inside({"app_sleeper": 3 * H, "nba_underdog": 3 * H})
    hub.look()
    assert len(hub.titles()) == 2
    hub.doc = hub.inside(ended={"app_sleeper": "refused", "nba_underdog": "off", "slip_list": "<b>"})
    hub.look()
    assert sorted(hub.titles("closed")) == ["Closed: NBA lines from Underdog: nothing is listed any more, so it is not watched",
                                            "Closed: Sleeper refuses our reads, so its lines are not shown"]
    assert sw.refused_text("book_fanduel") == "FanDuel refuses our reads, so its prices are not shown"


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
    said = "The watch inside the site has stopped or does not answer"
    assert hub.titles() == ["Wrong now: " + said] and len(hub.mails) == 1
    hub.doc = lambda: hub.inside(age=60)
    hub.look()
    assert hub.titles("closed") == ["Over: " + said]


@pytest.mark.parametrize("answer", [(500, None), (429, None), (403, None), (200, None), (200, {"x": 1}), "slow"])
def test_a_watch_that_never_answers_while_the_site_does_is_told(hub, answer):
    """Dec 23's review: the site was up, /health/watch failed for days, and nobody was told that nobody was watching."""
    if answer == "slow":
        hub.takes["inner"] = 99
    else:
        hub.doc = answer
    hub.look()
    assert hub.titles() == ["Wrong now: The watch inside the site has stopped or does not answer"] and "could not be read (5 tries" in hub.said
    for _ in range(5):
        hub.look()
    assert len(hub.mails) == 1
    hub.takes, hub.doc = {}, hub.inside()
    hub.look()
    assert hub.titles() == []


def test_a_watch_that_answers_or_looks_again_during_the_run_is_fine(hub):
    for first in ({"x": 1}, hub.inside(age=3 * H)):        # the site was away for hours and is back: its watch looks within five minutes
        t0 = hub.now
        hub.doc = lambda: hub.inside() if hub.now > t0 + 200 else first
        hub.look()
        assert hub.issues == [] and hub.now >= t0 + 3 * out.GAP_S


def test_a_site_that_came_back_during_the_run_is_given_time(hub):
    """A release: three tries without an answer, then the site is there and its watch is not ready yet."""
    back = hub.now + 3 * out.GAP_S - 1
    hub.up["site"] = hub.up["domain"] = lambda: hub.now >= back
    hub.doc = (503, None)
    hub.look()
    assert hub.issues == [] and "could not be read (2 tries, the last answer HTTP 503)" in hub.said


def test_a_site_that_does_not_know_the_watch_yet_is_a_release_on_its_way(hub):
    """The first run after the merge comes minutes before the site has the new release, and the old one may refuse an address that asks
    for a page it does not know."""
    hub.merged = hub.now - 5 * M
    for answer in ((404, None), (429, None), (404, None)):
        hub.doc = answer
        hub.look()
    assert hub.issues == [] and "is on its way" in hub.said
    hub.now += 4 * H
    hub.look()
    assert hub.titles() == ["Wrong now: The watch inside the site has stopped or does not answer"], "hours later it is no release any more"
    hub.issues, hub.mails = [], []
    hub.fail["GET /actions/workflows/" + out.SELF] = 500
    hub.look()
    assert hub.issues == [], "how old this job is cannot be read: nothing is said on a guess"


def test_a_site_that_has_just_started_is_given_time(hub):
    for age in (None, 3 * H):
        hub.doc = hub.inside(starting=True, look_age_s=age)
        hub.look()
    assert hub.issues == []
    hub.doc = hub.inside(starting=False, look_age_s=None)
    hub.look()
    assert hub.titles() == ["Wrong now: The watch inside the site has stopped or does not answer"]


def test_a_release_is_never_an_outage_and_a_real_one_is_told_once(hub):
    back = hub.now + 4 * M
    hub.up["site"] = hub.up["domain"] = lambda: hub.now >= back
    hub.look()
    assert hub.issues == [], "four minutes away: a release"
    back = hub.now + 3 * H
    for _ in range(17):
        hub.look()
    assert hub.titles() == ["Wrong now: The site does not answer"] and len(hub.mails) == 1
    hub.now = back
    hub.look()
    assert hub.titles() == [] and hub.titles("closed") == ["Over: The site does not answer"]


def test_too_slow_is_told_apart_from_gone(hub):
    """Dec 23 2026, 18:16 to 18:23 UTC: every page hung for most of a minute, and to the watch the site was simply up."""
    hub.takes["site"] = 12
    hub.look()
    assert hub.titles() == ["Wrong now: The site answers too slowly"] and "site yes (12.0 s)" in hub.said
    hub.takes["site"] = 50
    hub.look()
    assert hub.titles() == ["Wrong now: The site answers too slowly", "Wrong now: The site does not answer"], "nothing within half a minute, five times"
    hub.takes["site"] = 1
    hub.look()
    assert hub.titles() == []
    t0 = hub.now
    hub.get, real = (lambda url, timeout=0: (hub.takes.update(site=12 if hub.now < t0 + 100 else .2), real(url, timeout))[1]), hub.get
    hub.look()
    assert hub.titles() == [], "slow for two tries: a release or a hiccup"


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


def test_one_outage_seen_first_from_here_and_later_from_inside_is_one_message(hub):
    hub.up["sports"] = False
    began = hub.now
    hub.look()
    hub.doc = lambda: hub.inside({"sports_down": (hub.now - began, 30, 1)})
    hub.look()
    assert len(hub.mails) == 1, "the site tells it later than this job saw it: the same outage"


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


# ----------------------------------------------------------------------------------------------------------- restarts and what flaps

def test_every_further_restart_is_told_and_a_crash_loop_does_not_flood(hub):
    """A site that restarts every ten minutes and never gets as far as a look: four mails at once, then one an hour with the number."""
    began = hub.now - 60
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, (hub.now - began) % 600, 1 + (hub.now - began) // 600)}, starting=True, look_age_s=None)
    for _ in range(30):
        hub.look()
    assert len(hub.issues) == 1 and hub.titles() == ["Wrong now: The site needs attention"]
    assert [t.split(":")[0] for _, t in hub.mails[:4]] == ["Wrong now", *(f"Again, the {n} time in 24 hours" for n in ("2nd", "3rd", "4th"))]
    gaps = [b - a for (a, _), (b, _) in zip(hub.mails[3:], hub.mails[4:])]
    assert 3 <= len(gaps) <= 5 and all(H <= g < H + 11 * M for g in gaps) and "Again, the 10th time" in hub.mails[4][1]
    hub.doc = hub.inside()
    hub.look()
    assert hub.titles() == ["Wrong now: The site needs attention"], "after four mails in a day it has to stay fine for an hour before it is closed"
    mails = len(hub.mails)
    for _ in range(7):
        hub.look()
    assert hub.titles("closed") == ["Over: The site needs attention"] and len(hub.mails) == mails


def test_a_second_start_of_the_same_sentence_is_told_while_the_first_is_open(hub):
    began = hub.now - H
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, hub.now - began, 1)})
    for _ in range(6):
        hub.look()
    assert len(hub.mails) == 1, "one alarm that goes on"
    again = hub.now
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, hub.now - again, 2)})
    for _ in range(6):
        hub.look()
    assert len(hub.mails) == 2 and hub.mails[1][1].startswith("Again, the 2nd time in 24 hours: The site needs attention (for 2 h, since ")


@pytest.mark.parametrize("rows", [["site_attention"], ["slip_list", "soccer_lines", "tennis_lines"]])
def test_a_mail_that_went_out_is_not_sent_again_when_github_loses_the_rest(hub, rows):
    """The comment is taken and the new text of the issue is not: the next run finds the comment."""
    began = hub.now - 60
    hub.doc = lambda: hub.inside({r: (hub.now - began, hub.now - began, 1) for r in rows})
    hub.look()
    again = hub.now
    new = {"site_attention": (0, 2)} if len(rows) == 1 else {"potd": (0, 1), "lol_grades": (0, 1), "dota_grades": (0, 1)}
    hub.doc = lambda: hub.inside({**{r: (hub.now - began, hub.now - began, 1) for r in rows}, **{r: (hub.now - again, hub.now - again, n) for r, (_, n) in new.items()}})
    hub.fail["PATCH /issues/#"] = 502
    hub.look(ends=1)
    assert len(hub.mails) == 2
    hub.look(ends=1)
    hub.fail.clear()
    hub.look()
    hub.look()
    assert len(hub.mails) == 2 and len(hub.issues) == 1
    third = hub.now
    hub.doc = lambda: hub.inside({**{r: (hub.now - began, hub.now - began, 1) for r in rows}, "site_attention": (hub.now - third, hub.now - third, 3)})
    hub.look()
    assert len(hub.mails) == 3, "what is new is told"


def test_a_record_read_back_from_before_its_end_is_not_told_again(hub):
    """The site is killed between saying "over" and saving it: the next process finds the alarm open, with the time of the first mail."""
    began = hub.now - 60
    wrong = lambda: hub.inside({"site_attention": (hub.now - began, hub.now - began, 1, hub.now - began)})      # noqa: E731
    hub.doc = wrong
    hub.look()
    hub.doc = hub.inside()
    hub.look()
    hub.doc = wrong
    hub.look()
    assert len(hub.mails) == 1 and "Not told again: site_attention" in hub.said
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, 30, 2)})
    hub.look()
    assert len(hub.mails) == 2


def test_an_old_record_whose_problem_is_really_there_is_told(hub):
    """The checker's case: told, over, and wrong again with the old told-time, because the site started from a record of before its end."""
    began = hub.now - 60
    hub.doc = lambda: hub.inside({"nba_board": (hub.now - began, hub.now - began, 1)})
    hub.look()
    hub.doc = hub.inside()
    hub.look()
    hub.doc = lambda: hub.inside({"nba_board": (hub.now - began, hub.now - began, 1)})
    for _ in range(120):
        hub.look()
    assert len(hub.mails) == 2 and hub.titles() == ["Wrong now: " + NBA], "one mail about it, and its issue stays open"
    assert "The 2nd time in 24 hours." in hub.issues[1]["opened"] and "since" not in hub.issues[1]["opened"], "when it came back is not known"


@pytest.mark.parametrize("known, mails", [(None, 1), ("no word", 2)])
def test_when_it_was_last_read_as_wrong_is_not_known(hub, known, mails):
    """None: a restart, or a record that did not keep it. No word at all: a site of an older release, where telling is the safe side."""
    began = hub.now - 60

    def wrong():
        doc = hub.inside({"site_attention": (hub.now - began, hub.now - began, 1, None)})
        if known:
            del doc["wrong"][0]["read_s"]
        return doc
    hub.doc = wrong
    hub.look()
    hub.doc = hub.inside()
    hub.look()
    hub.doc = wrong
    hub.look()
    hub.look()
    assert len(hub.mails) == mails


def test_ages_count_from_the_moment_the_answer_was_read(hub):
    """A run that goes on asking a dead sports service writes five minutes after it has read the watch: that makes nothing newer."""
    began = hub.now - H
    hub.doc = lambda: hub.inside({"site_attention": (hub.now - began, hub.now - began, 1)})
    hub.look()
    hub.up["sports"] = False
    for _ in range(3):
        hub.look()
    assert len([1 for _, t in hub.mails if "needs attention" in t]) == 1
    assert f"since {iso(began)[11:16]} UTC" in hub.issues[0]["body"]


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
    assert hub.titles() == ["Wrong now: Hard Rock prices are old"] and len(hub.issues) == 1 and len(hub.mails) == 1
    hub.hardrock[0]["conclusion"] = "success"
    hub.look()
    assert len(hub.titles()) == 1, "read again, but the prices on the board are still old"
    hub.doc = hub.inside(watching=["book_hardrockbet"])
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
    assert len(hub.issues) == out.PER_DAY + 3, "each test is an issue of its own, so it always comes as a new message"
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    assert hub.titles() == ["Wrong now: " + SLIPS], "test messages never use up the day's real ones"


def test_the_log_names_what_it_did_and_never_the_token(hub, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "s.md"))
    hub.doc = hub.inside({"slip_list": 3700})
    hub.look()
    saved = (tmp_path / "s.md").read_text(encoding="utf-8")
    assert "Told: Wrong now: " + SLIPS in hub.said and "SECRETVALUE" not in hub.said + saved
    assert "- Answers: site yes (0.0 s), domain yes (0.0 s), sports yes (0.0 s)" in saved
    assert "The watch inside: last look 60 s ago, 1 wrong, 0 being watched" in hub.said
    hub.doc = hub.inside(look_age_s=None, starting=True)
    hub.look()
    assert "The watch inside: no look yet, 0 wrong" in hub.said


def test_fetch_never_raises(monkeypatch):
    import http.client
    import io
    import urllib.error

    class R(io.BytesIO):
        status = 200

    def answers(x):
        def go(req, timeout):
            assert "Authorization" not in req.headers and timeout == 7
            if isinstance(x, Exception):
                raise x
            return R(x)
        monkeypatch.setattr(out.urllib.request, "urlopen", go)
        return out.fetch("https://example.test/", 7)
    assert answers(b'{"a": 1}') == (200, {"a": 1})
    assert answers(b"<html>") == (200, None) and answers(b"[1]") == (200, None)
    assert answers(urllib.error.HTTPError("u", 503, "x", {}, None)) == (503, None)
    for e in (urllib.error.URLError("x"), TimeoutError(), ConnectionResetError(), http.client.IncompleteRead(b""), ValueError("bad"), OSError()):
        assert answers(e) == (0, None)


def test_the_workflow_file():
    assert re.search(r"^  workflow_dispatch:\n    inputs:\n      drill:", WORKFLOW, re.M) and re.search(r"^  push:\n    branches: \[main\]", WORKFLOW, re.M)
    assert re.search(r"^permissions:\n  contents: read\n  issues: write\n  actions: write\n[a-z]", WORKFLOW, re.M), "and not one permission more"
    assert "cancel-in-progress: false" in WORKFLOW and "if: vars.SCOUT_SITE_WATCH == '1'" in WORKFLOW     # off until the owner allows public issues
    assert "run: python scripts/site_watch_outside.py" in WORKFLOW and "pip install" not in WORKFLOW and "ref:" not in WORKFLOW, "always the code of main"
    assert set(re.findall(r"secrets\.([A-Z_]+)", WORKFLOW)) == {"GITHUB_TOKEN"}, "no key of ours is needed"
    limit = int(re.search(r"timeout-minutes: (\d+)", WORKFLOW)[1]) * 60
    one = sum(wait for _, _, wait, _ in out.ASK.values()) + out.ASK_S      # everything timing out in one try
    worst = (out.TRIES - 1) * max(out.GAP_S, one) + one + 20 + 30 * 10
    assert worst < limit, "the slowest look, everything timing out, still ends by itself"
    assert out.TRIES * out.GAP_S >= 5 * M and out.SITE_ASK_S > out.SLOW_S * 3


def test_the_second_way_in_when_the_keeper_is_dead():
    """The end of another job starts a look as well. A name that is not a job of this repository would start nothing, without a word."""
    named = re.search(r"^  workflow_run:\n    workflows: \[(.+)\]\n    types: \[completed\]", WORKFLOW, re.M)
    names = re.findall(r'"([^"]+)"', named[1])
    here = {re.search(r"^name: *(.+?)\s*$", p.read_text(encoding="utf-8"), re.M)[1] for p in (ROOT / ".github/workflows").glob("*.yml")}
    assert len(names) >= 3 and set(names) <= here - {"Site watch"}, "and never itself"


def test_the_keeper_starts_it_every_ten_minutes():
    assert out.gh.TARGETS["site-watch.yml"] == 10 * M and list(out.gh.TARGETS)[0] == out.HARDROCK
    assert (ROOT / ".github/workflows" / out.KEEPER).exists() and (ROOT / ".github/workflows" / out.HARDROCK).exists() and out.SELF == "site-watch.yml"


def test_a_red_run_does_not_stop_the_keeper_from_starting_the_next_one():
    """A run ends red when GitHub did not take a message: the next one has to come all the same."""
    red = lambda age: [{"id": 1, "status": "completed", "conclusion": "failure", "created_at": iso(T0 - age), "updated_at": iso(T0 - age + 60), "head_branch": "main"}]      # noqa: E731
    assert out.gh.due(out.gh.last_start(red(11 * M)), 10 * M, T0) and not out.gh.due(out.gh.last_start(red(5 * M)), 10 * M, T0)


def test_it_needs_nothing_but_the_standard_library():
    import subprocess
    code = ("import sys; sys.path[:] = [p for p in sys.path if 'site-packages' not in p]; sys.argv = ['x']; sys.path.insert(0, 'scripts'); "
            "import site_watch_outside; print(sorted(m for m in ('server', 'requests', 'workspace_api', 'psycopg2') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-S", "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "[]", r.stderr[-400:]


# ----------------------------------------------------------------------------------------------------------------- both halves together

class Both:
    """The real watch on the site and the real job on GitHub on one clock. life: what the site does at which second."""

    def __init__(self, hub, monkeypatch, tmp_path):
        monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
        monkeypatch.setenv(sw.REPAIR_FLAG, "0")
        monkeypatch.setenv("RENDER_GIT_COMMIT", "aaa")
        sw.reset()
        self.hub, self.started, self.change, self.mp = hub, T0 - 5 * H, lambda f, now: None, monkeypatch
        self.down = lambda now: False
        monkeypatch.setattr(sw, "gather", lambda srv, now: self.facts(now))
        hub.up["site"] = hub.up["domain"] = lambda: not self.down(hub.now)
        hub.doc = lambda: sw.public(hub.now - self.started, hub.now)
        sw.boot(SimpleNamespace(STATS={"since": self.started}), T0)

    def facts(self, now):
        f = facts(now, now - self.started)
        self.change(f, now)
        return f

    def start(self, commit=None):
        """The process ends and a new one starts: memory gone, disk kept. commit "orderly": the same release, asked to stop."""
        import orderly_stop
        self.mp.setitem(orderly_stop._ME, "before", {"ids": [orderly_stop.ID], "doubt": ""} if commit == "orderly" else None)
        if commit and commit != "orderly":
            self.mp.setenv("RENDER_GIT_COMMIT", commit)
        sw.reset()
        self.started = self.hub.now
        sw.boot(SimpleNamespace(STATS={"since": self.started}), self.started + 1)

    def run(self, until, starts=()):
        """starts: [(time, commit or None)]"""
        hub, todo = self.hub, sorted(starts)
        next_look, next_job = hub.now, hub.now + M
        while hub.now < until:
            t = min(next_look, next_job, *(x[0] for x in todo[:1]))
            hub.now = max(hub.now, t)
            if todo and t == todo[0][0]:
                self.start(todo.pop(0)[1])
                next_look = hub.now + sw.FIRST_S
            elif t == next_look:
                if not self.down(hub.now):
                    sw.look(SimpleNamespace(), hub.now)
                next_look = hub.now + sw.LOOK_S
            else:
                at = hub.now
                hub.look(wait=0)
                next_job = max(at + 10 * M, hub.now)


@pytest.fixture
def both(hub, monkeypatch, tmp_path):
    yield Both(hub, monkeypatch, tmp_path)
    sw.reset()


def test_the_four_restarts_of_december_23_are_four_messages(both, hub):
    """14:15, 15:23, 16:44 and 17:30 UTC with one release in between that changes nothing: before, one message, closed an hour after the last."""
    restarts = [H, H + 68 * M, H + 149 * M, H + 195 * M]
    both.run(T0 + 12 * H, [(T0 + s, None) for s in restarts])
    assert set(hub.titles("closed")) == {"Over: The site needs attention"} and hub.titles() == [] and len(hub.mails) == 4
    said = " ".join([i["opened"] for i in hub.issues] + [x for _, x in hub.mails])
    assert all(f"the {n} time in 24 hours" in said.replace("The ", "the ") for n in ("2nd", "3rd", "4th"))
    for (t, _), s in zip(hub.mails, restarts):
        assert 0 <= t - T0 - s <= 11 * M, "within ten minutes of each"


@pytest.mark.parametrize("commit", ["orderly", None])
def test_the_night_of_december_25(both, hub, commit):
    """Memory wrong for a while, fine again, and then the owner saves a setting (or the site is killed) before that alarm is over."""
    high = T0 + 36 * M
    both.change = lambda f, now: high <= now < high + 10 * M and f.update(memory=memory(now, *[3900] * 12))
    saved = high + 18 * M
    both.run(T0 + 12 * H, [(saved, commit)])
    assert hub.titles() == [] and set(hub.titles("closed")) == {"Over: The site needs attention"}
    assert len(hub.mails) == (1 if commit else 2)
    if not commit:
        assert f"since {iso(saved)[11:16]} UTC" in hub.mails[1][1], "its own time, not the age of the memory alarm"


@pytest.mark.parametrize("back", [False, True])
def test_the_site_starts_from_a_record_of_before_the_end(both, hub, back):
    """Both halves: the disk took no more after the alarm, so the next process finds it open. Only when it is wrong again is it told."""
    first, saved = (T0 + H, T0 + 3 * H), {}
    again = T0 + 6 * H

    def change(f, now):
        if first[0] <= now < first[1] or back and now >= again:
            breaker("nba_board")(f, now, first[0] if now < again else again - 2 * H)
    both.change = change
    both.run(first[1] - M)
    saved["raw"] = sw.path().read_bytes()
    both.run(again - M)
    assert hub.titles("closed") == ["Over: " + NBA] and len(hub.mails) == 1
    sw.path().write_bytes(saved["raw"])
    both.run(again + 4 * H, [(hub.now, "release2")])
    assert len(hub.mails) == 1 + back and hub.titles() == (["Wrong now: " + NBA] if back else [])


def test_a_restart_during_a_memory_alarm_and_an_outage_after_a_bad_day(both, hub):
    both.change = lambda f, now: (now < T0 + 6 * H and f.update(memory=memory(now, *[3900] * 12)),
                                  now > T0 + H and [breaker(k)(f, now, T0) for k in ("soccer_lines", "tennis_lines", "slip_list", "potd", "lol_grades", "dota_grades",
                                                                                    "cs2_odds", "member_alerts", "app_splash", "results_page", "nba_board")])
    both.down = lambda now: T0 + 7 * H <= now < T0 + 9 * H
    both.run(T0 + 10 * H, [(T0 + 3 * H, None)])
    attention = [(t - T0, x.split(":")[0]) for t, x in hub.mails if "The site needs attention" in x]
    assert [x for _, x in attention] == ["Wrong now", "Again, the 2nd time in 24 hours"] and 3 * H <= attention[1][0] <= 3 * H + 11 * M
    down = [t - T0 for t, x in hub.mails if "The site does not answer" in x]
    assert len(down) == 1 and 7 * H + 5 * M <= down[0] <= 7 * H + 20 * M, "whatever else was told that day"
    small = " ".join(x for _, x in hub.mails)
    assert all(out.text(k) in small for k in ("soccer_lines", "tennis_lines", "slip_list", "potd", "lol_grades", "dota_grades", "cs2_odds", "nba_board"))


def test_both_halves_for_four_days(both, hub):
    """Releases every 40 minutes, two real problems, one hiccup, one outage, one app that begins to refuse us."""
    stops = {"nba_board": (T0 + 6 * H, T0 + 11 * H), "lol_prizepicks": (T0 + 30 * H, T0 + 33 * H), "slip_list": (T0 + 50 * H, T0 + 50 * H + 40 * M)}
    outage, refuses = (T0 + 70 * H, T0 + 72 * H), T0 + 60 * H

    def change(f, now):
        for rid, (a, b) in stops.items():
            if a <= now < b:
                breaker(rid)(f, now, a)
        if now >= refuses:
            f["apps"][0].update(state="refused", last_status=403, last_ok=sw._iso(refuses))
    both.change = change
    both.down = lambda now: outage[0] <= now < outage[1]
    both.run(T0 + 4 * D, [(T0 + 40 * M * k, f"release{k}") for k in range(1, 144)])
    told = [(i["title"], i["state"], out.gh._ts(i["created_at"]) - T0, out.gh._ts(i["closed_at"]) - T0) for i in hub.issues]
    assert [t for t, _, _, _ in told] == [f"Over: {NBA}", "Over: LoL lines from PrizePicks are old", "Closed: Sleeper refuses our reads, so its lines are not shown",
                                          "Over: The site does not answer"]
    spans = (stops["nba_board"], stops["lol_prizepicks"], (refuses, refuses + D), outage)
    for (_, state, opened, closed), (a, b), limit in zip(told, spans, (45 * M, 30 * M, 3 * H, 5 * M)):
        assert state == "closed" and a - T0 + limit < opened < a - T0 + limit + 30 * M and b - T0 < closed < b - T0 + 35 * M
    assert len(hub.mails) == 4
