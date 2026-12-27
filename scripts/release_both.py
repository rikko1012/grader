"""Put both Render services on one commit and wait until both say they run it.

    python scripts/release_both.py <commit>                                release
    python scripts/release_both.py <commit> --web-only                     website files only: no restart of the sports service
    python scripts/release_both.py <commit> --urgent                       urgent recovery without waiting for Dota training
    python scripts/release_both.py --web-back <commit> --sports-back <commit>    undo (the release prints this line filled in)

cs2-scout deploys itself on every push to main, so the commit is pushed to main (fast-forward only, never forced). scout-sports-api
gets the same commit through its deploy hook after the new web worker finishes its first warmup. No CI or approval wait.

--web-back adds one commit to main whose files are exactly those of the older commit, because Render follows main; history stays.
The hook address is read from RENDER_DEPLOY_HOOK_SPORTS (environment, or .env.render-deploy in the main checkout) and never printed.
Exit: 0 both services run it, 1 one did not come up, 2 nothing was released.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HEALTH = {"web": "https://cs2-scout.onrender.com/health", "sports": "https://scout-sports-api.onrender.com/api/sports/health"}
LABEL = {"web": "cs2-scout", "sports": "scout-sports-api"}
HOOK = "RENDER_DEPLOY_HOOK_SPORTS"
SPORTS_FILES = ("sports/", "gradecore/", "forecast_feedback/", "scout_flags/")     # what a website-only release leaves behind there
SHA = re.compile(r"[0-9a-f]{40}\Z")


class Stop(Exception):
    """Nothing (more) was released; the text says why."""


def git(*args, ok=(0,)):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if r.returncode not in ok:
        # a remote address can carry a token: drop anything before the @
        raise Stop(f"git {args[0]} failed: {re.sub(r'//[^/@ ]*@', '//', r.stderr.strip())[-300:]}")
    return r.stdout.strip() if len(ok) == 1 else r.returncode


def full(commit):
    return git("rev-parse", "--verify", f"{commit}^{{commit}}")


def contains(newer, older):
    return git("merge-base", "--is-ancestor", older, newer, ok=(0, 1, 128)) == 0


def http(url, method="GET"):
    with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=30) as r:
        return r.status, r.read(20000)


def live(service):
    """The commit a service says it runs, or None while it does not answer."""
    try:
        c = json.loads(http(HEALTH[service])[1]).get("commit") or ""
        return c if SHA.match(c) else None
    except (OSError, ValueError, AttributeError):
        return None


def hook():
    if os.environ.get(HOOK):
        return os.environ[HOOK].strip()
    path = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).parent / ".env.render-deploy"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith(HOOK + "="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    raise Stop(f"{HOOK} is not set and .env.render-deploy has no such line")


def deploy_sports(url, commit):
    try:
        status = http(f"{url}{'&' if '?' in url else '?'}ref={commit}", "POST")[0]
    except urllib.error.HTTPError as e:
        raise Stop(f"the sports deploy hook answered {e.code}") from None
    except (OSError, ValueError) as e:                          # the text of either can hold the address
        raise Stop(f"the sports deploy hook could not be reached ({type(e).__name__})") from None
    print(f"scout-sports-api: deploy asked for {commit[:9]} (HTTP {status})", flush=True)


def ask_sports(url, commit):
    """deploy_sports after main may already be pushed: a refusal is reported, not raised, so the way back is still printed."""
    try:
        deploy_sports(url, commit)
        return ()
    except Stop as e:
        print(f"scout-sports-api: {e}. Run the same command again to retry it.", flush=True)
        return ("sports",)


class Lock:
    """The lock the ship_*.sh scripts use: two releases never push at once."""
    def __init__(self):
        ops = Path(os.environ.get("SCOUT_OPS_DIR") or Path.home() / "cs2_scout_ops")
        self.path = ops / "ship.lock" if ops.is_dir() else None

    def __enter__(self):
        if self.path:
            try:
                self.path.mkdir()
            except FileExistsError:
                raise Stop(f"another release is running ({self.path})") from None

    def __exit__(self, *a):
        if self.path:
            self.path.rmdir()


def wait(targets, timeout, every, exact=()):
    """{service: commit} -> the services that never reported their commit. A later commit that contains it counts, since someone may
    push again meanwhile; not for a service in `exact`, which goes back and so starts on a later one."""
    left, end, last = dict(targets), time.monotonic() + timeout, {}
    while left:
        for service, want in list(left.items()):
            now = live(service)
            if now and now != want and now != last.get(service):
                git("fetch", "-q", "origin", ok=(0, 1, 128))
            if now and (now == want or (service not in exact and last.get(service) != now and contains(now, want))):
                print(f"{LABEL[service]}: up on {now[:9]}" + ("" if now == want else f", a later commit that contains {want[:9]}"),
                      flush=True)
                del left[service]
            last[service] = now
        if not left or time.monotonic() >= end:
            break
        time.sleep(every)
    for service in left:
        print(f"{LABEL[service]}: NOT up. It reports {(last.get(service) or 'nothing')[:9]}, wanted {left[service][:9]}", flush=True)
    return list(left)


def undo_line(before, targets):
    """The command that puts back what this run changed."""
    parts = [f"--{s}-back {before[s]}" for s in ("web", "sports") if s in targets and before.get(s) and before[s] != targets[s]]
    return "python scripts/release_both.py " + " ".join(parts) if parts else None


def finish(targets, before, timeout, every, refused=(), exact=()):
    failed = wait({s: c for s, c in targets.items() if s not in refused}, timeout, every, exact) + list(refused)
    if not failed:
        print("RELEASED: " + ", ".join(f"{LABEL[s]} {c[:9]}" for s, c in targets.items()))
        return 0
    line = undo_line(before, targets)
    print("NOT RELEASED on " + " and ".join(LABEL[s] for s in failed) + ".")
    print(f"To go back:\n  {line}" if line else "No earlier commit is known for it. Look at its deploy log in Render.")
    return 1


def web_warm(sha, timeout, every):
    """Keep the existing sports API answering until web has passed its initial board reads.

    Render starts answering /health before the first league pass. Only the exact target
    with an affirmative worker completion signal can start the second restart.
    """
    print("Waiting for the new web worker to warm up before restarting sports.", flush=True)
    end = time.monotonic() + timeout
    while True:
        try:
            status, raw = http(HEALTH["web"])
            doc = json.loads(raw)
            if (status == 200 and isinstance(doc, dict) and doc.get("ok") is True
                    and doc.get("commit") == sha and isinstance(doc.get("warm_start"), dict)
                    and doc["warm_start"].get("finished") is True):
                print(f"cs2-scout: warm on {sha[:9]}", flush=True)
                return True
        except (OSError, ValueError):
            pass
        left = end - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(every, left))


def wait_for_training():
    """Check only from a configured operator checkout. Never hold the ship lock while waiting."""
    ops = Path(os.environ.get("SCOUT_OPS_DIR") or Path.home() / "cs2_scout_ops")
    if not (ops / ".admin_token").is_file():
        return False
    if __name__ == "__main__" and not __package__:
        import dota_release_guard
    else:
        from scripts import dota_release_guard
    return dota_release_guard.wait(ops, git("remote", "get-url", "--push", "origin"))


def release(commit, timeout, every, web_only=False, urgent=False):
    git("fetch", "-q", "origin")
    sha, main = full(commit), full("origin/main")
    if sha != main and contains(main, sha):
        raise Stop(f"main is already past {sha[:9]}. Release {main}, or go back with --web-back.")
    if not contains(sha, main):
        raise Stop(f"main has moved on: merge origin/main ({main[:9]}) into {sha[:9]} first")
    url = None if web_only else hook()                          # before the push: a missing hook must not leave half a release
    if sha != main and not urgent and wait_for_training():
        # An urgent release or rollback may have overtaken this one.
        git("fetch", "-q", "origin", "main")
        if full("origin/main") != main:
            raise Stop("main changed while waiting for Dota training. Check the newer release first.")
    before = {s: live(s) for s in HEALTH}
    before["web"] = before["web"] or main
    print(f"now: cs2-scout {before['web'][:9]}, scout-sports-api {(before['sports'] or 'unknown')[:9]}", flush=True)
    targets = {"web": sha} if web_only else {"web": sha, "sports": sha}
    if web_only and before["sports"] and contains(sha, before["sports"]):
        left = [f for f in git("diff", "--name-only", before["sports"], sha).splitlines() if f.startswith(SPORTS_FILES) and "/tests/" not in f]
        if left:
            print(f"scout-sports-api stays on {before['sports'][:9]} without: {', '.join(left[:8])}{' ...' if len(left) > 8 else ''}", flush=True)
    with Lock():
        if sha != main:
            git("push", "-q", "origin", f"{sha}:refs/heads/main")
            print(f"cs2-scout: main is {sha[:9]}, Render deploys it", flush=True)
        refused = ()
        if not web_only and before["sports"] != sha:
            end = time.monotonic() + timeout
            ready = web_warm(sha, timeout, every)
            # A different machine can advance main outside our local ship lock.
            # Never restart sports on a superseded commit or suggest undoing it.
            try:
                git("fetch", "-q", "origin", "main")
                current = full("origin/main")
            except Stop:
                print("Web release started. Could not verify main again. Sports was left running.", flush=True)
                return 1
            if current != sha:
                print(f"Web release superseded on main by {current[:9]}. Sports was left running.", flush=True)
                return 1
            if not ready:
                print("Web warmup was not confirmed. Sports was left running.", flush=True)
                return finish({"web": sha}, before, 0, every, refused=("web",))
            refused = ask_sports(url, sha)
            timeout = max(0, end - time.monotonic())
    return finish(targets, before, timeout, every, refused)


def back(web, sports, timeout, every):
    git("fetch", "-q", "origin")
    targets, before, refused = {}, {s: live(s) for s in HEALTH}, ()
    web, sports = web and full(web), sports and full(sports)
    url = hook() if sports else None
    with Lock():
        if web:
            main = full("origin/main")
            undone = git("log", "--oneline", f"{web}..{main}")
            new = git("commit-tree", f"{web}^{{tree}}", "-p", main, "-m", f"Go back to the files of {web[:9]}")
            print("Undone on main:\n" + "\n".join("  " + x for x in undone.splitlines()), flush=True)
            git("push", "-q", "origin", f"{new}:refs/heads/main")
            targets["web"] = new
        if sports:
            targets["sports"] = sports
            refused = ask_sports(url, sports)
    return finish(targets, before, timeout, every, refused, exact=("sports",))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("commit", nargs="?")
    p.add_argument("--web-only", action="store_true", help="leave scout-sports-api on its commit; its jobs need about 25 minutes after a restart")
    p.add_argument("--urgent", "--no-wait", action="store_true", help="emergency release without waiting for Dota training")
    p.add_argument("--web-back", metavar="COMMIT")
    p.add_argument("--sports-back", metavar="COMMIT")
    p.add_argument("--timeout", type=float, default=1500, help="seconds to wait for both health pages (default 1500)")
    p.add_argument("--every", type=float, default=10, help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if bool(a.commit) == bool(a.web_back or a.sports_back):
        p.error("give one commit, or --web-back / --sports-back")
    if a.web_only and not a.commit:
        p.error("--web-only goes with a commit to release")
    try:
        if a.commit:
            return release(a.commit, a.timeout, a.every, a.web_only, a.urgent)
        return back(a.web_back, a.sports_back, a.timeout, a.every)
    except Stop as e:
        print(f"Nothing released: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
