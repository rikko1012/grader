"""site_watch_outside.py (sw-1, Dec 23 2026): the half of the watch that runs on GitHub, never on a PC.

Every run (.github/workflows/site-watch.yml) does three things:
  1. looks at both services from outside, and reads what the watch inside the site says is wrong (GET /health/watch: a list of row
     names and how long; the sentences come from our own table in site_watch.py, never from the answer);
  2. starts the schedule keeper again when nobody runs it (at most once an hour);
  3. opens one issue per problem, assigned to the repository's owner so that GitHub mails them, and closes it when it is over.
Nothing is kept between runs except those issues. This repository is public, so an issue says what is wrong and for how long and
nothing else.

It would rather stay silent than be wrong: "down" needs TRIES failed tries over about five minutes (a release is shorter), what
cannot be read is neither a problem nor over, and when GitHub does not give the list of issues nothing is opened. At most PER_DAY
issues a day, three or more new problems at once become one issue, and an issue the owner closes by hand is not opened again that day.

Who starts it: the schedule keeper every 10 minutes, every push to main, and GitHub's own clock (rare in this repository). The last
two are what brings a dead keeper back.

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
from site_watch import BY_ID, age_text, repairs_on  # noqa: E402 - the table of rows and their sentences

M, H = 60, 3600
SITE, DOMAIN, SPORTS = "https://cs2-scout.onrender.com", "https://propsgrader.com", "https://scout-sports-api.onrender.com"
KEEPER, HARDROCK = "schedule-keeper.yml", "hardrock-collector.yml"
TRIES, GAP_S, ASK_S = 5, 75, 15     # five tries over five minutes
STOPPED_S = 20 * M                  # the watch inside looks every 5 minutes: no look for this long = it stopped
YOUNG_S = 35 * M                    # ... unless the site has only just started: a slow warm start is waited for up to 25
KEEPER_GAP_S = 5 * M                # a hand-over between two keepers takes seconds
RESTART_EVERY_S = H
HARDROCK_RUNS = 12                  # one hour of runs
PER_DAY = 8
LABEL, BOT = "site-watch", "github-actions[bot]"
MARK = re.compile(r"<!-- site-watch: ([a-z0-9_ ]+) -->")

TEXT = {
    "site_down": "The site does not answer",
    "domain_down": "propsgrader.com does not open, although the server behind it answers",
    "watch_stopped": "The watch inside the site has stopped looking",
    "keeper_down": "The job runner on GitHub has stopped (it starts the Hard Rock and history jobs)",
    "drill": "This is a test message from the site watch",
}


def text(rid):
    return TEXT.get(rid) or (BY_ID[rid].wrong if rid in BY_ID else "") or "Something else members see is wrong"


def once(rid):
    return rid in BY_ID and BY_ID[rid].once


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


ASK = {
    "site": (SITE + "/health", lambda status, doc: status == 200 and (doc or {}).get("ok") is True),
    "domain": (DOMAIN + "/health", lambda status, doc: 0 < status < 500),      # any answer: the name and its certificate work
    "sports": (SPORTS + "/api/sports/health", lambda status, doc: status == 200),
}


def observe(get=fetch, sleep=time.sleep):
    """{site, domain, sports: does it answer}. One good answer is enough; "no" needs every try over about five minutes."""
    up = dict.fromkeys(ASK, False)
    for k in range(TRIES):
        if k:
            sleep(GAP_S)
        for name, (url, good) in ASK.items():
            up[name] = up[name] or good(*get(url))
        if all(up.values()):
            break
    return up


def inside(get=fetch):
    """What the watch inside the site says, or None when it cannot be read (an older release, a rate limit, no answer)."""
    status, doc = get(SITE + "/health/watch?from=outside")
    return doc if status == 200 and doc and isinstance(doc.get("on"), bool) else None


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

def decide(up, doc, keeper_ok, hardrock_ok):
    """({row id: seconds it has lasted, None = not known}, over(row id): is there proof that it is fine again?)"""
    doc = doc or {}
    looked = doc.get("look_age_s")
    fresh = doc.get("on") is True and isinstance(looked, (int, float)) and looked <= STOPPED_S
    wrong = {str(w.get("id")): w.get("for_s") for w in doc.get("wrong") or () if isinstance(w, dict) and re.fullmatch(r"[a-z0-9_]{2,40}", str(w.get("id")))}
    not_over = {*wrong, *map(str, doc.get("watching") or ())}
    # a restart is noted by the new process as it starts, so it counts before that process has looked for the first time
    alarms = {k: v if isinstance(v, (int, float)) and v >= 0 else None for k, v in wrong.items() if fresh or (doc.get("on") is True and once(k))}
    said = {"site_down": not up["site"], "domain_down": up["site"] and not up["domain"], "sports_down": not up["sports"],
            "watch_stopped": doc.get("on") is True and not fresh and (doc.get("up_s") or 0) > YOUNG_S,
            "keeper_down": keeper_ok is False, "book_hardrockbet": hardrock_ok is False}
    for rid, bad in said.items():
        if bad:
            alarms.setdefault(rid, None)

    def over(rid):
        inner = fresh and rid not in not_over           # the watch inside was read, is awake and does not name it
        return rid not in alarms and bool({
            "site_down": up["site"], "domain_down": up["domain"], "watch_stopped": fresh, "keeper_down": keeper_ok, "drill": True,
            "sports_down": up["sports"] and inner, "book_hardrockbet": hardrock_ok and inner}.get(rid, inner))
    return alarms, over


# ------------------------------------------------------------------------------------------------------------------------- telling

def load_issues():
    """This job's own issues, newest first, or None when GitHub does not give the list. Issues by anybody else are never touched."""
    code, body = gh._req("GET", f"/issues?labels={LABEL}&state=all&sort=created&direction=desc&per_page=100")
    if code != 200 or not isinstance(body, list):
        return None
    out = []
    for i in body:
        mark = MARK.search(str(i.get("body") or ""))
        if mark and "pull_request" not in i and (i.get("user") or {}).get("login") == BOT:
            out.append({"number": i["number"], "open": i.get("state") == "open", "title": str(i.get("title") or ""), "ids": mark[1].split(),
                        "created": gh._ts(i["created_at"]), "closed": gh._ts(i["closed_at"]) if i.get("closed_at") else None})
    return out


def open_issue(ids, alarms, first, log):
    one = len(ids) == 1
    title = ("" if once(ids[0]) else "Wrong now: ") + text(ids[0]) if one else f"Wrong now: {len(ids)} things on the site"
    lines = [f"- {text(r)}" + (f" ({age_text(alarms[r])} ago)" if once(r) else f" (for {age_text(alarms[r])})") * bool(alarms.get(r)) for r in ids]
    end = ("If this reached your mail, messages from the site watch work. It closes by itself at the next look, in about ten minutes."
           if ids == ["drill"] else "The site came back by itself. This issue closes by itself when it has run for an hour without another "
           "restart.\n\nWhat was noted about it: the page /admin/watch on the site." if all(map(once, ids)) else "It has not been repaired by itself. This issue closes by itself when it is over.\n\n"
           "Every board and feed with its age: the page /admin/watch on the site.")
    doc = {"title": title, "body": "\n".join(lines) + f"\n\n{end}\n\n<!-- site-watch: {' '.join(ids)} -->", "labels": [LABEL]}
    if first:
        gh._req("POST", "/labels", {"name": LABEL, "color": "d73a4a", "description": "Opened and closed by the site watch"})
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
    code, _ = gh._req("POST", "/issues", {**doc, **({"assignees": [owner]} if owner else {})})
    if code == 422 and owner:                           # refused, so not created: once more without the assignee
        code, _ = gh._req("POST", "/issues", doc)
    log(f"Told: {title} (HTTP {code})")                 # a lost answer is not repeated: the next run sees whether it exists
    return code == 201


def sync(alarms, over, issues, now, log):
    """Close what is over, then tell what is new. One issue per problem."""
    known = set()
    for i in issues:
        if not i["open"]:
            continue
        if all(over(r) for r in i["ids"]):
            code, _ = gh._req("PATCH", f"/issues/{i['number']}", {"state": "closed", "state_reason": "completed",
                                                                 "title": "Over: " + i["title"].removeprefix("Wrong now: ")})
            log(f"Over: {', '.join(i['ids'])} (HTTP {code})")
        else:
            known.update(i["ids"])
    for i in issues:                                    # closed by a person while it goes on: the owner knows
        if not i["open"] and not i["title"].startswith("Over: ") and i["closed"] and now - i["closed"] < 24 * H:
            known.update(r for r in i["ids"] if alarms.get(r) is None or now - alarms[r] <= i["closed"])
    new = [r for r in alarms if r not in known]
    today = sum(now - i["created"] < 24 * H and i["ids"] != ["drill"] for i in issues)
    told = 0
    for ids in [[r] for r in new] if len(new) <= 2 else [new]:
        if today + told >= PER_DAY:
            log(f"Not told, {PER_DAY} messages went out today already: {', '.join(ids)}")
            continue
        told += open_issue(ids, alarms, not issues and not told, log)
    return new


def main(argv=(), get=fetch, sleep=time.sleep, clock=time.time):
    lines = []

    def log(line):
        lines.append(line)
        print(line, flush=True)
    up = observe(get, sleep)
    doc = inside(get) if up["site"] else None
    log("Answers: " + ", ".join(f"{k} {'yes' if v else 'NO'}" for k, v in up.items()))
    if doc and not doc["on"]:
        log("The watch is switched off on the site: nothing is told and nothing is repaired.")
    else:
        now = clock()
        mend = repairs_on({k: v for k, v in os.environ.items() if k != "SCOUT_SITE_WATCH"}) and (doc or {}).get("repairs") is not False
        looked = age_text((doc or {}).get("look_age_s"))
        log("The watch inside: " + ("could not be read" if doc is None else (f"last look {looked} ago, " if looked else "no look yet, ")
                                    + f"{len(doc.get('wrong') or ())} wrong, {len(doc.get('watching') or ())} being watched"))
        alarms, over = decide(up, doc, keeper(now, mend, log), hardrock())
        if "--drill" in argv or os.environ.get("DRILL") == "true":
            alarms["drill"] = None
        issues = load_issues()
        if issues is None:
            log("GitHub did not give the list of issues: nothing opened or closed this time.")
        else:
            sync(alarms, over, issues, now, log)
        log("Wrong now: " + (", ".join(alarms) or "nothing"))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(f"- {x}" for x in lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
