"""site_watch_outside.py (sw-1, Dec 23 2026): the half of the watch that runs on GitHub, never on a PC.

Every run (.github/workflows/site-watch.yml) does three things:
  1. looks at both services from outside, and reads what the watch inside the site says is wrong (GET /health/watch: a list of row
     names and how long; the sentences come from our own table in site_watch.py, never from the answer);
  2. starts the schedule keeper again when nobody runs it (at most once an hour);
  3. tells the owner: an issue assigned to them, so that GitHub mails it, and closes it when it is over.
Nothing is kept between runs except those issues: a comment nobody sees in each of them says which row it is about and when it was
told. This repository is public, so an issue says what is wrong and for how long and nothing else.

One issue per problem
  Once more while its issue is open = a comment there. Back within a day after it was closed = a new issue; both say how many times it
  has happened. A closed issue is never opened again: the comment and the opening were two mails about one thing (Dec 25, #521).
  URGENT rows are always told on the first run that sees them, whatever else went out that day.
  Small things: PER_DAY mails a day in issues of their own. What is over that, or three and more at once, goes into ONE collecting
  issue: its list always shows what is wrong now, a row that ended leaves it, and one that comes back is told again.
  About one issue the first FREE mails of a day go out at once, later ones at most one an hour (a site that restarts every ten
  minutes would else send 144). So a small thing over the day's limit that is gone again within that hour is not mailed: it is in the
  log of the site's own page /admin/watch.

It would rather stay silent than be wrong: "down", "too slow" and "the watch has stopped" need TRIES tries over about five minutes (a
release is shorter), what cannot be read is neither a problem nor over, and an issue the owner closes by hand is not opened again while
it goes on.
It is never silent about itself: a message GitHub did not take is written as NOT told and the run ends red.

Who starts it: the schedule keeper every 10 minutes. Every push to main, the end of the other jobs that GitHub's clock or a person started,
and GitHub's own clock (hours apart in this repository) are the second way in: they are what brings a dead keeper back.

Off switches: SCOUT_SITE_WATCH=0 on cs2-scout (nothing is told or repaired as long as the site answers) and the repository variable
SCOUT_SITE_WATCH=0 (this job does not run at all). SCOUT_SITE_WATCH_REPAIR=0 at either place = no repairs.

Standard library only. The token is read from the environment and never printed."""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (HERE, HERE.parent):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))
import schedule_keeper as gh  # noqa: E402 - _req and _runs never raise and never print the token
from site_watch import BY_ID, NEUTRAL, age_text, off_text, refused_text, repairs_on  # noqa: E402 - the table of rows and their sentences

M, H = 60, 3600
DAY = 24 * H
SITE, DOMAIN, SPORTS = "https://cs2-scout.onrender.com", "https://propsgrader.com", "https://scout-sports-api.onrender.com"
INSIDE = SITE + "/health/watch?from=outside"
KEEPER, HARDROCK, SELF = "schedule-keeper.yml", "hardrock-collector.yml", "site-watch.yml"
TRIES, GAP_S = 5, 75                # five tries over five minutes, counted from start to start
ASK_S, SITE_ASK_S = 15, 30          # how long one question waits; the site gets longer, so that slow is told apart from gone
SLOW_S = 5                          # the small answer of /health takes well under a second: no try quicker than this = too slow
MISSES = 3                          # the site answers and its watch does not, this many tries in a row
STOPPED_S = 20 * M                  # the watch inside looks every 5 minutes: no look for this long = it stopped
RELEASED_S = 3 * H                  # a site whose watch does not answer is a release on its way for this long after the merge
KEEPER_GAP_S = 5 * M                # a hand-over between two keepers takes seconds
RESTART_EVERY_S = H
HARDROCK_RUNS = 12                  # one hour of runs
PER_DAY = 8                         # mails a day about small things, each in an issue of its own
FREE, EVERY_S = 4, H                # one issue: this many mails a day at once, later ones at most this often
SAME_S = 60                         # two clocks and rounded ages: less than this apart is the same moment
LABEL, BOT, SEVERAL = "site-watch", "github-actions[bot]", "several"
WORDS = {"seen", "fine", SEVERAL}   # words of the mark in an issue that are no row
MARK = re.compile(r"<!-- site-watch: ([a-z0-9_ ]+) -->")
ID = re.compile(r"[a-z][a-z0-9_]{1,39}")
COVERAGE = frozenset(k for k in BY_ID if k.startswith("coverage_"))
HISTORY_TITLE = "Recovered player data checks on {} UTC"
HISTORY_DAY = re.compile(HISTORY_TITLE.format(r"([0-9]{4}-[0-9]{2}-[0-9]{2})"))
HISTORY = re.compile(r"<!-- site-watch-recovered: (coverage_[a-z0-9_]{1,28}) ([0-9]{1,11}) ([0-9]{1,11}) -->")
DAILY_LIMIT = 12 * len(COVERAGE)  # the site limits each row to its latest 12 confirmed incidents
NOTIFIED = re.compile(r"<!-- site-watch-notified: ([a-z0-9_ ]{1,3072}) -->")

TEXT = {
    "site_down": "The site does not answer",
    "too_slow": "The site answers too slowly",
    "domain_down": "propsgrader.com does not open, although the server behind it answers",
    "watch_stopped": "The watch inside the site has stopped or does not answer",
    "keeper_down": "The job runner on GitHub has stopped (it starts the Hard Rock and history jobs)",
    "drill": "This is a test message from the site watch",
}
URGENT = frozenset({*TEXT, *NEUTRAL, "sports_down"})     # never counted, never held back, never put together with others


def text(rid):
    return TEXT.get(rid) or NEUTRAL.get(rid) or (BY_ID[rid].wrong if rid in BY_ID else "") or "Something else members see is wrong"


# ------------------------------------------------------------------------------------------------------------------------- reading

def fetch(url, timeout=ASK_S):
    """(status, document or None). Never raises; 0 = no answer. No key is ever sent."""
    req = urllib.request.Request(url, headers={"User-Agent": "1TimeScout site watch", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read(200_000)
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError, http.client.HTTPException):
        return 0, None
    try:
        doc = json.loads(raw)
    except ValueError:
        doc = None
    return status, doc if isinstance(doc, dict) else None


ASK = {     # name: (address, is this a good answer?, seconds it may wait, quick enough to stop asking)
    "site": (SITE + "/health", lambda status, doc: status == 200 and (doc or {}).get("ok") is True, SITE_ASK_S, SLOW_S),
    "domain": (DOMAIN + "/health", lambda status, doc: 0 < status < 500, ASK_S, ASK_S),    # any answer: the name and its certificate work
    "sports": (SPORTS + "/api/sports/health", lambda status, doc: status == 200, ASK_S, ASK_S),
}


def _seconds(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def _fresh(doc):
    """Is the watch inside awake? doc: its own document."""
    looked = _seconds(doc.get("look_age_s"))
    return doc.get("on") is True and looked is not None and looked <= STOPPED_S


def observe(get=fetch, sleep=time.sleep, clock=time.time):
    """({site, domain, sports: seconds of its quickest good answer, None = none}, the watch's own document or None, {how reading it went:
    tries, the last status, when}). One quick answer is enough; "no answer", "too slow" and a last look that is old need every try over
    about five minutes."""
    def settled(d):
        return d is not None and (not d["on"] or _fresh(d) or d.get("starting") is True)

    best, doc, read, t0 = dict.fromkeys(ASK), None, {"tries": 0, "status": None, "at": None}, clock()
    for k in range(TRIES):
        if k:
            sleep(max(0.0, t0 + k * GAP_S - clock()))
        for name, (url, good, wait, enough) in ASK.items():
            if best[name] is not None and best[name] <= enough:
                continue
            t = clock()
            if good(*get(url, wait)):
                best[name] = min(clock() - t, wait if best[name] is None else best[name])
        if best["site"] is not None and not settled(doc):
            t = clock()
            status, got = get(INSIDE, ASK_S)
            if status == 200 and got and isinstance(got.get("on"), bool):
                doc, read = got, {**read, "at": t}
            read = {**read, "tries": read["tries"] + 1, "status": status}
        if settled(doc) and all(b is not None and b <= ASK[n][3] for n, b in best.items()):
            break
    return best, doc, read


def released(now):
    """Has this job, and with it the watch inside, been part of main for hours? A site without an answer from it is no longer a release on
    its way then. None = cannot be told."""
    code, doc = gh._req("GET", f"/actions/workflows/{SELF}")
    try:
        return now - gh._ts(doc["created_at"]) >= RELEASED_S if code == 200 else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def keeper(now, mend, log):
    """True = it runs, False = it stopped, None = cannot be told, or it was just started again."""
    code, runs = gh._runs(KEEPER, 5)
    if code != 200:
        return None
    if any(r.get("status") in gh.IN_FLIGHT for r in runs):
        return True
    ended = max((gh._ts(r["updated_at"]) for r in runs if r.get("updated_at")), default=0)
    if now - ended < KEEPER_GAP_S:
        return None
    if mend and now - (gh.last_start(runs) or 0) >= RESTART_EVERY_S:
        code, _ = gh._req("POST", f"/actions/workflows/{KEEPER}/dispatches", {"ref": gh.BRANCH})
        log(f"Repair: the schedule keeper had stopped and was started again (HTTP {code})")
        if code == 204:
            return None
    return False


def hardrock():
    """Did any of the last hour's finished Hard Rock runs succeed? None = cannot be told."""
    code, doc = gh._req("GET", f"/actions/workflows/{HARDROCK}/runs?branch={gh.BRANCH}&status=completed&per_page={HARDROCK_RUNS}")
    runs = doc.get("workflow_runs") if code == 200 and isinstance(doc, dict) else None
    if not isinstance(runs, list) or len(runs) < HARDROCK_RUNS:
        return None
    return any(r.get("conclusion") == "success" for r in runs)


# ------------------------------------------------------------------------------------------------------------------------ deciding

def decide(best, doc, read, keeper_ok, hardrock_ok, now, on_main=None):
    """({row id: {"since": when it began, "fired": when the site last had to tell it, "times": how often in 24 hours, "read": when the site last
    read it as wrong}, each None = not known},
    over(row id): None = not over or not known, "over" = there is proof that it is fine again, "refused" / "off" = the site closed it as that)"""
    unread, doc, at = doc is None, doc or {}, read["at"] or now             # its ages count from the moment it was read
    fresh = _fresh(doc)
    wrong = {w["id"]: w for w in doc.get("wrong") or () if isinstance(w, dict) and ID.fullmatch(str(w.get("id"))) and w["id"] not in WORDS}
    not_over, ended = {*wrong, *map(str, doc.get("watching") or ())}, doc.get("ended") if isinstance(doc.get("ended"), dict) else {}
    when = lambda s: None if s is None else at - s      # noqa: E731
    alarms = {}
    for rid, w in wrong.items():
        # what a new process notes as it starts counts before that process has looked for the first time
        # During warmup the local board checks can run before the full watch.
        # Only a fresh positive read of that row counts. Never infer recovery
        # or freshness of any other check from a partial observation.
        age = _seconds(w.get("read_s"))
        current_board = (doc.get("starting") is True and rid in BY_ID and rid.startswith("coverage_")
                         and age is not None and age <= STOPPED_S)
        if fresh or (doc.get("on") is True and (rid in NEUTRAL or current_board)):
            alarms[rid] = {"since": when(_seconds(w.get("for_s"))), "fired": when(_seconds(w.get("last_s"))), "times": _seconds(w.get("times")),
                           "read": when(_seconds(w.get("read_s", 0)))}     # a site of an older release does not say: then it counts as just read
    up = {k: b is not None for k, b in best.items()}
    stopped = doc.get("on") is True and not fresh and doc.get("starting") is not True
    mute = up["site"] and unread and read["tries"] >= MISSES and (on_main is True or on_main is None and read["status"] != 404)
    said = {"site_down": not up["site"], "too_slow": up["site"] and best["site"] > SLOW_S, "domain_down": up["site"] and not up["domain"],
            "sports_down": not up["sports"], "watch_stopped": stopped or mute, "keeper_down": keeper_ok is False,
            "book_hardrockbet": hardrock_ok is False}
    for rid, bad in said.items():
        if bad:
            alarms.setdefault(rid, {"since": None, "fired": None, "times": None})

    def over(rid):
        if rid in alarms:
            return None
        inner = fresh and rid not in not_over           # the watch inside was read, is awake and does not name it
        if not {"site_down": up["site"], "too_slow": up["site"], "domain_down": up["domain"], "watch_stopped": fresh, "keeper_down": keeper_ok,
                "drill": True, "sports_down": up["sports"] and inner, "book_hardrockbet": hardrock_ok and inner}.get(rid, inner):
            return None
        return ended[rid] if ended.get(rid) in ("refused", "off") else "over"
    return alarms, over


# ------------------------------------------------------------------------------------------------------- the issues, as they are now

def _marks(words):
    """'nba_board 1798049000 1798052000 fine 1798053000' -> {'nba_board': [1798049000, 1798052000], 'fine': [1798053000]}"""
    out, last = {}, []
    for w in words.split():
        if w.isdigit():
            last.append(int(w))
        else:
            last = out.setdefault(w, [])
    return out


def _assigned(issue):
    """Only the returned assignee list confirms routing. GitHub cannot confirm email delivery here."""
    owner = (os.environ.get("GITHUB_REPOSITORY_OWNER") or "").strip().casefold()
    people = issue.get("assignees") if isinstance(issue, dict) else None
    return bool(owner and isinstance(people, list) and any(
        isinstance(user, dict) and str(user.get("login") or "").casefold() == owner for user in people))


def _receipt(body):
    """Each previously mailed interval is retained even when a group shrinks twice in a day."""
    mark = NOTIFIED.search(body)
    if not mark:
        return {}
    rows = _marks(mark[1])
    return {r: [s for s in times[-12:] if 0 < s < 10**11] for r, times in rows.items() if r in COVERAGE}


def _stamp(rows):
    return " ".join(r + " " + " ".join(str(round(t)) for t in times) for r, times in sorted(rows.items()))


def load_issues(history=None, now=None):
    """This job's own issues, the open ones first, or None when GitHub does not give the list. Issues by anybody else are never touched.
    rows: {row id: when it was told or put on the list}; mails: when this issue sent one; fine: good again since (still open); seen: the
    newest time the site had to tell it that a mail of this issue covers."""
    found = {}
    for state in ("open", "closed"):                    # two lists: one that has been open for weeks is not pushed out by a hundred closed ones
        code, body = gh._req("GET", f"/issues?labels={LABEL}&state={state}&sort=updated&direction=desc&per_page=100")
        if code != 200 or not isinstance(body, list):
            return None
        if history is not None and len(body) >= 100:
            # A full page extending past the retention window still covers all
            # relevant deliveries. Otherwise avoid creating a duplicate digest.
            try:
                last = gh._ts(body[-1]["updated_at"])
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
                last = None
            if now is None or last is None or now - last <= DAY + SAME_S:
                history["incomplete"] = True
        for i in body:
            found[i["number"]] = i
    out = []
    for i in found.values():
        if "pull_request" in i or (i.get("user") or {}).get("login") != BOT:
            continue
        body = str(i.get("body") or "")
        mark = MARK.search(body)
        if not mark:
            if history is not None and (day := HISTORY_DAY.fullmatch(str(i.get("title") or ""))):
                history[day[1]] = None if day[1] in history else {
                    "number": i["number"], "open": i.get("state") == "open", "assigned": _assigned(i),
                    "rows": _digest_rows(body)}
            continue
        rows = _marks(mark[1])
        fine, seen, many = rows.pop("fine", None), rows.pop("seen", None), rows.pop(SEVERAL, None)
        if not rows:
            continue
        mails = many if many is not None else [t for v in rows.values() for t in v]
        out.append({"number": i["number"], "open": i.get("state") == "open", "assigned": _assigned(i),
                    "title": str(i.get("title") or ""), "rows": rows, "many": many is not None,
                    "mails": sorted(mails) or [gh._ts(i["created_at"])], "fine": fine[-1] if fine else None,
                    "seen": seen[-1] if seen else None, "closed": gh._ts(i["closed_at"]) if i.get("closed_at") else None})
        if many is not None:
            out[-1]["notified"] = _receipt(body)
    return out


# ------------------------------------------------------------------------------------------------------------------------- telling

def _nth(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _line(rid, alarm, now):
    t = (alarm or {}).get("since")
    return text(rid) + ("" if t is None else f" (for {age_text(now - t)}, since {time.strftime('%H:%M', time.gmtime(t))} UTC)")


class Desk:
    """What this run writes on GitHub. ok turns False when GitHub did not take something: the run ends red then."""

    def __init__(self, issues, alarms, now, log):
        self.issues, self.alarms, self.now, self.log, self.ok = issues, alarms, now, log, True

    # ---- one request each
    def _say(self, code, good, did, words):
        """A message GitHub did not take is not told. It is not sent again in this run: the next one sees whether it exists."""
        self.log(f"{did}: {words} (HTTP {code})" if good else f"NOT {did.lower()}: {words} (GitHub answered HTTP {code})")
        self.ok = self.ok and good
        return good

    def _open(self, rows, mails, many):
        doc = {**self._words(rows, mails, many, seen=None if many else self._fired(next(iter(rows)))), "labels": [LABEL]}     # the only mail
        if not self.issues:
            gh._req("POST", "/labels", {"name": LABEL, "color": "d73a4a", "description": "Opened and closed by the site watch"})
        owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
        code, issue = gh._req("POST", "/issues", {**doc, **({"assignees": [owner]} if owner else {})})
        if code == 422 and owner:                       # refused, so not created: once more without the assignee
            code, issue = gh._req("POST", "/issues", doc)
        if code == 201 and not _assigned(issue):
            self.log("Issue created, owner assignment unconfirmed. Check the site-watch issue assignees.")
            self.ok = False
            return False
        return self._say(code, code == 201, "Told", doc["title"])

    def _edit(self, i, words, **change):
        if i["many"] and "body" in change:
            # A group can lose a covered row while other alarms continue. Material
            # added after the last mail is still waiting, not a delivery receipt.
            known = {}
            for rid in COVERAGE:
                times = set(i.get("notified", {}).get(rid, ()))
                times.update(t for t in i["rows"].get(rid, ()) if t <= i["mails"][-1])
                recent = sorted(t for t in times if 0 <= self.now - t < DAY)
                if recent:
                    known[rid] = recent[-12:]
            if known:
                change["body"] += f"\n\n<!-- site-watch-notified: {_stamp(known)} -->"
        code, _ = gh._req("PATCH", f"/issues/{i['number']}", change)
        return self._say(code, code == 200, "Changed", words)

    def _comment(self, i, words, rows):
        mark = " ".join(f"{r} {round(self.now)}" for r in rows)
        code, _ = gh._req("POST", f"/issues/{i['number']}/comments", {"body": f"{words}\n\n<!-- site-watch: {mark} -->"})
        return code

    def _went_out(self, i):
        """{row id: when} of the comments that went out although the issue does not know it: GitHub took the comment and then not the new
        text of the issue, or its answer was lost. They are not sent again."""
        code, got = gh._req("GET", f"/issues/{i['number']}/comments?since={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(i['mails'][-1]))}&per_page=100")
        out = {}
        for c in got if code == 200 and isinstance(got, list) else ():
            mark = MARK.search(str(c.get("body") or ""))
            if mark and (c.get("user") or {}).get("login") == BOT:
                out.update({r: t[-1] for r, t in _marks(mark[1]).items() if t and t[-1] > i["mails"][-1]})
        return out

    # ---- the words
    def _words(self, rows, mails, many, fine=None, seen=None):
        names = list(rows)
        lines = [f"- {_line(r, self.alarms.get(r), self.now)}" for r in names]
        times = max(len(self._today(mails)), (self.alarms.get(names[0]) or {}).get("times") or 0) if not many else 0
        if times > 1:
            lines += ["", f"The {_nth(times)} time in 24 hours."]
        if names == ["drill"]:
            end = "If this reached your mail, messages from the site watch work. It closes by itself at the next look, in about ten minutes."
        else:
            end = ("What is behind it: the page /admin/watch on the site." if names[0] in NEUTRAL and not many else
                   "Every board and feed with its age: the page /admin/watch on the site.")
            end = ("This list shows what is wrong now. It closes by itself when all of it is over.\n\n" if many else
                   "This issue closes by itself when it is over.\n\n") + end
        keep = [f"{r} {' '.join(str(round(t)) for t in v)}".strip() for r, v in rows.items()]
        if many:
            keep.insert(0, f"{SEVERAL} {' '.join(str(round(t)) for t in self._today(mails))}")
        keep += [f"{k} {round(t)}" for k, t in (("seen", seen), ("fine", fine)) if t]
        return {"title": f"Wrong now: {len(names)} thing{'s' * (len(names) != 1)} on the site" if many else "Wrong now: " + text(names[0]),
                "body": "\n".join(lines) + f"\n\n{end}\n\n<!-- site-watch: {' '.join(keep)} -->"}

    # ---- when a mail may go out
    def _today(self, mails):
        return [t for t in mails if self.now - t < DAY]

    def _may(self, i):
        mails = self._today(i["mails"])
        if len(mails) < FREE or self.now - mails[-1] >= EVERY_S:
            return True
        self.log(f"Later: {', '.join(i['rows'])}. {len(mails)} mails went out about it today, the next one an hour after the last")
        return False

    def _fired(self, rid):
        return (self.alarms.get(rid) or {}).get("fired")

    def _newer(self, i, rid):
        """Did the site have to tell it once more since the last mail about it? A restart while the memory alarm is open is such a case."""
        fired = self._fired(rid)
        if fired is None:
            return bool(i["fine"])                      # it was fine in between, as far as this job can see
        if i["seen"] is None and i["fine"]:
            return True
        if i["seen"] is None:                           # this job saw it before the site did: the same thing, now with the site's own time
            self._edit(i, f"the time of it, {rid}", body=self._words(i["rows"], i["mails"], False, i["fine"], fired)["body"])
            return False
        return fired > i["seen"] + SAME_S

    # ---- a problem of its own
    def again(self, i, rid):
        """The same problem once more. Its issue is open: a comment, which is the mail, and then the new count in its text. It is closed: a new
        issue that goes on counting, which is one mail as well."""
        if not self._may(i):
            return False
        mails = [*self._today(i["mails"]), self.now]
        if not i["open"]:
            return self._open({rid: mails}, mails, False)
        sent, fired = self._went_out(i).get(rid), self._fired(rid)
        if sent and (fired is None or fired <= sent + SAME_S):
            mails[-1] = sent
            return self._edit(i, f"told before, {rid}", **self._words({rid: mails}, mails, False, seen=fired or i["seen"]))
        times = max(len(mails), (self.alarms[rid] or {}).get("times") or 0)
        words = ("Again" + (f", the {_nth(times)} time in 24 hours" if times > 1 else "")) + f": {_line(rid, self.alarms[rid], self.now)}"
        code = self._comment(i, words, [rid])
        if code in (403, 404, 410, 422):                # deleted or locked by a person: a new issue instead
            return self._open({rid: mails}, mails, False)
        if not self._say(code, code == 201, "Told", words):
            return False
        return self._edit(i, f"told once more, {rid}", **self._words({rid: mails}, mails, False, seen=self._fired(rid) or i["seen"]))

    def one(self, rid):
        old = max((i for i in self.issues if not i["open"] and not i["many"] and list(i["rows"]) == [rid] and rid != "drill"
                   and self.now - max(i["closed"] or 0, i["mails"][-1]) < DAY), key=lambda i: i["mails"][-1], default=None)
        fired = self._fired(rid)
        if old and fired is not None and old["seen"] is not None and fired <= old["seen"] + SAME_S:
            # the site started again from a record of before the end of this alarm. Only a look that read it as wrong after that is news
            if (self.alarms[rid].get("read") or 0) <= (old["closed"] or old["mails"][-1]) + SAME_S:
                self.log(f"Not told again: {rid}. The closed issue #{old['number']} was about this very time")
                return True
            self.alarms[rid] = {**self.alarms[rid], "since": None}      # it was fine in between: how long it has lasted now is not known
        return self.again(old, rid) if old else self._open({rid: [self.now]}, [self.now], False)

    def end(self, i, how):
        """Close what is over. An issue that sent FREE mails today waits until it has been fine for an hour. -> is it closed?"""
        rid = next(iter(i["rows"]))
        if not i["many"] and len(self._today(i["mails"])) >= FREE and self.now - (i["fine"] or self.now) < EVERY_S:
            if i["fine"] is None:
                self._edit(i, f"fine again, closed after an hour of that, {rid}", body=self._words(i["rows"], i["mails"], False, self.now, i["seen"])["body"])
            return False
        words = {"refused": refused_text, "off": off_text}.get(how)
        title = "Closed: " + words(rid) if words and not i["many"] else "Over: " + i["title"].removeprefix("Wrong now: ")
        return self._edit(i, title, state="closed", state_reason="completed", title=title)

    # ---- the collecting issue
    def collect(self, i, left, new):
        """i: the collecting issue or None; left: its rows that go on; new: rows that join it now."""
        rows = {**left, **{r: [self.now] for r in new}}
        if i is None:
            return self._open(rows, [self.now], True)
        if not i["open"]:                               # as in again(): a new list that goes on counting, never the old one once more
            return self._may({**i, "rows": rows}) and self._open(rows, [*self._today(i["mails"]), self.now], True)
        late = [r for r, t in rows.items() if not t or t[-1] > i["mails"][-1]]      # on the list, but no mail has named them yet
        mails, sent = i["mails"], self._went_out(i) if late else {}
        if sent:
            rows.update({r: [sent[r]] for r in late if r in sent})
            late, mails = [r for r in late if r not in sent], sorted({*mails, *sent.values()})
        if late:
            if self._may({**i, "rows": dict.fromkeys(late)}):
                words = "Also wrong now:\n" + "\n".join(f"- {_line(r, self.alarms.get(r), self.now)}" for r in late)
                code = self._comment(i, words, late)
                if code in (403, 404, 410, 422):
                    return self._open(rows, [self.now], True)
                if not self._say(code, code == 201, "Told", "also wrong now: " + ", ".join(late)):
                    return False
                mails = [*mails, self.now]
        if new or len(left) < len(i["rows"]) or mails is not i["mails"]:
            return self._edit(i, f"the list is now {', '.join(rows)}", **self._words(rows, mails, True))
        return True


def sync(alarms, over, issues, now, log):
    """Close what is over, then tell what is new. -> did GitHub take everything?"""
    desk, known, many = Desk(issues, alarms, now, log), set(), None
    open_ = sorted((i for i in issues if i["open"]), key=lambda i: -i["mails"][-1])     # the newest first: only it speaks for its row
    for i in open_:
        left = {r: t for r, t in i["rows"].items() if not over(r)}
        if left and not i["assigned"]:
            # Keep the issue as the record. Never duplicate it to retry delivery.
            desk.log(f"Issue #{i['number']} still has no confirmed owner assignment.")
            desk.ok = False
        if i["many"] and many is None:
            many = (i, left)
            known.update(left)
        elif not left:
            if not desk.end(i, over(next(iter(i["rows"])))):
                known.update(i["rows"])
        else:
            rid = next(iter(left))
            if not i["many"] and rid not in known and rid in alarms and desk._newer(i, rid):
                desk.again(i, rid)
            known.update(i["rows"])
    for i in issues:                                    # closed by a person while it goes on: the owner knows
        if i["open"] or not i["closed"] or now - i["closed"] >= DAY or i["title"].startswith(("Over: ", "Closed: ")):
            continue
        if all(over(r) for r in i["rows"]):             # ... and now it is over: the next time is news again
            desk._edit(i, f"over, {', '.join(i['rows'])}", title="Over: " + i["title"].removeprefix("Wrong now: "))
            continue
        for r in i["rows"]:
            a = alarms.get(r) or {}
            if max(a.get("fired") or 0, a.get("since") or 0) <= i["closed"] + SAME_S:
                known.add(r)
    new = [r for r in alarms if r not in known]
    small = [r for r in new if r not in URGENT]
    spent = len({(r, round(t)) for i in issues if not i["many"] and not URGENT.intersection(i["rows"]) for r in i["rows"] for t in desk._today(i["mails"])})
    alone = [r for r in new if r in URGENT] + (small if len(small) <= 2 and spent + len(small) <= PER_DAY else [])
    for rid in alone:
        desk.one(rid)
    small = [r for r in small if r not in alone]
    if many and not many[1] and not small:
        desk.end(many[0], "over")
    elif many or small:
        i, left = many or (max((i for i in issues if i["many"] and i["closed"] and now - i["closed"] < DAY), key=lambda i: i["mails"][-1], default=None), {})
        desk.collect(i, left, small)
    return desk.ok


def _day(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def _resolved(doc, at, over):
    """A fresh site can report confirmed intervals that fell entirely between outside looks."""
    rows = doc.get("recovered")
    if (not _fresh(doc) or doc.get("starting") is not False or not isinstance(rows, list)
            or len(rows) > DAILY_LIMIT):
        return {}
    found, recent = {}, {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid, begin, end = row.get("id"), row.get("confirmed_s"), row.get("closed_s")
        if (isinstance(rid, str) and rid in COVERAGE and over(rid) == "over"
                and type(begin) is int and type(end) is int and 0 <= end < begin < DAY
                and end >= doc["look_age_s"] and begin - end >= 9 * M):
            start, stop = round(at - begin), round(at - end)
            day = row.get("day")
            if day not in (_day(stop), _day(stop - SAME_S), _day(stop + SAME_S)):
                continue
            # One row has at most one open interval. Never accept duplicate or overlapping records.
            if start <= recent.get(rid, 0):
                return {}
            recent[rid] = stop
            found.setdefault(day, []).append((rid, start, stop))
    return found


def _covered(i, rid, begin, end):
    times = i["rows"].get(rid, ())
    if not i["many"] and times and i["seen"] and abs(i["seen"] - begin) <= SAME_S:
        return True
    if i["many"]:
        times = [t for t in times if t <= i["mails"][-1]] + i.get("notified", {}).get(rid, [])
    return any(begin - SAME_S <= t <= end + SAME_S for t in times)


def _digest_body(rows):
    def utc(t):
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t))

    lines = ["These checks crossed the alert threshold and later cleared it. See /admin/watch for details.", ""]
    for rid, start, stop in rows:
        lines.append(f"- {BY_ID[rid].name} was confirmed affected at {utc(start)} and cleared at {utc(stop)}."
                     f" <!-- site-watch-recovered: {rid} {start} {stop} -->")
    return "\n".join(lines)


def _digest_rows(body):
    """Never overwrite an edited issue or copy free text into a request."""
    if len(body) > 60000:
        return None
    rows = [(r, int(b), int(e)) for r, b, e in HISTORY.findall(body) if r in COVERAGE and 0 < int(b) < int(e)]
    if rows and len(rows) <= DAILY_LIMIT and _digest_body(rows) == body.replace("\r\n", "\n").strip():
        return rows
    return None


def _digest(day, rows, old, log):
    """One assigned issue per UTC recovery date. Append on the closed issue, never comment or reopen."""
    if old is None:
        owner = (os.environ.get("GITHUB_REPOSITORY_OWNER") or "").strip()
        if not owner:
            log("Cannot assign a historical report without the repository owner.")
            return False
        code, issue = gh._req("POST", "/issues", {"title": HISTORY_TITLE.format(day), "body": _digest_body(rows),
                                                 "labels": [LABEL], "assignees": [owner]})
        if code != 201 or not _assigned(issue) or type(issue.get("number")) is not int:
            log(f"Historical report or owner assignment unconfirmed (HTTP {code}).")
            return False
        old = {"number": issue["number"], "open": True, "rows": rows}
    change = {"state": "closed", "state_reason": "completed"} if old["open"] else {}
    if len(rows) > len(old["rows"]):
        change["body"] = _digest_body(rows)
    if change:
        code, reply = gh._req("PATCH", f"/issues/{old['number']}", change)
        if code != 200 or not isinstance(reply, dict) or reply.get("state", "closed") != "closed":
            log(f"Could not finish historical report #{old['number']} (HTTP {code}).")
            return False
        log(f"Historical report #{old['number']} covers {len(rows)} recovered checks for {day} UTC.")
    return True


def sync_history(doc, at, over, issues, history, now, log):
    """Active alarms take priority. The closed issue is also the durable delivery receipt."""
    grouped = _resolved(doc, at, over)
    for day in {_day(now), _day(now - DAY)}:
        if (history.get(day) or {}).get("open"):
            grouped.setdefault(day, [])   # repair a lost close response even after the site stops listing it
    pending = {}
    for day, events in grouped.items():
        old = history.get(day)
        if day in history and (not old or not old["rows"] or not old["assigned"]):
            log("Historical report has no confirmed owner assignment or its contents changed.")
            return False
        rows = list(old["rows"]) if old else []
        for rid, begin, end in events:
            if any(r == rid and abs(b - begin) <= SAME_S for r, b, e in rows):
                continue
            previous = [i for i in issues if _covered(i, rid, begin, end)]
            if any(i["assigned"] for i in previous):
                continue
            if previous:
                log("A previous coverage issue has no confirmed owner assignment.")
                return False
            rows.append((rid, begin, end))
        if rows and (not old or len(rows) > len(old["rows"]) or old["open"]):
            if len(rows) > DAILY_LIMIT or history.get("incomplete"):
                log("Too many records for a safe historical update.")
                return False
            pending[day] = rows
    if pending and not issues and not history:
        gh._req("POST", "/labels", {"name": LABEL, "color": "d73a4a", "description": "Opened and closed by the site watch"})
    return all(_digest(day, rows, history.get(day), log) for day, rows in sorted(pending.items()))


def main(argv=(), get=fetch, sleep=time.sleep, clock=time.time):
    lines, ok = [], True

    def log(line):
        lines.append(line)
        print(line, flush=True)
    best, doc, read = observe(get, sleep, clock)
    log("Answers: " + ", ".join(f"{k} {'NO' if b is None else f'yes ({b:.1f} s)'}" for k, b in best.items()))
    if doc and not doc["on"]:
        log("The watch is switched off on the site: nothing is told and nothing is repaired.")
    else:
        now = clock()
        mend = repairs_on({k: v for k, v in os.environ.items() if k != "SCOUT_SITE_WATCH"}) and (doc or {}).get("repairs") is not False
        looked = age_text((doc or {}).get("look_age_s"))
        log("The watch inside: " + (f"could not be read ({read['tries']} tries, the last answer HTTP {read['status']})" if doc is None else (
            f"last look {looked} ago, " if looked else "no look yet, ") + f"{len(doc.get('wrong') or ())} wrong, {len(doc.get('watching') or ())} being watched"))
        on_main = released(now) if doc is None and best["site"] is not None else None
        if on_main is False:
            log("The watch came to main less than three hours ago: the release that has it is on its way.")
        alarms, over = decide(best, doc, read, keeper(now, mend, log), hardrock(), now, on_main)
        if "--drill" in argv or os.environ.get("DRILL") == "true":
            alarms["drill"] = {"since": None, "fired": None, "times": None}
        for k in range(3):                              # a list that does not load once is asked for again before the run ends red
            if k:
                sleep(10)
            history = {}
            issues = load_issues(history, now)
            if issues is not None:
                break
        if issues is None:
            ok = False
            log("GitHub did not give the list of issues. NOT told: " + (", ".join(alarms) or "nothing was wrong") + ".")
        else:
            ok = sync(alarms, over, issues, now, log)
            if ok:
                ok = sync_history(doc or {}, read["at"] or now, over, issues, history, now, log)
        log("Wrong now: " + (", ".join(alarms) or "nothing"))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(f"- {x}" for x in lines) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
