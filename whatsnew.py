"""changelog-bell-1220 (owner PDF "PickFinder vs Prop Grader", Product polish: "What's new changelog with dates - in-app changelog;
doubles as content for X posts and win-back emails"; "Video Guide button"; "Keep the Discord link in-app").

One committed data file, content/whatsnew.json, is the only source:
  - the member bell's "What's new" list (served inside /api/upgrade/bell, bell_feed.py),
  - the X post drafts and the win-back email text (python whatsnew.py export x|email [--since YYYY-MM-DD]); nothing is posted or
    sent from here - the owner copies the text,
  - the Discord invite link and the per-page Video guide clip paths (null = no button).
validate() is the copy gate (tests/test_changelog_bell_1220.py runs it on the committed file): dated newest first, site links only,
and none of the words member pages never use (accuracy / money / win claims, hedge labels, codenames, gendered pronouns, the rival)."""
import json
import re
import sys
import threading
from datetime import date
from pathlib import Path

PATH = Path(__file__).resolve().parent / "content" / "whatsnew.json"
BRAND = "https://propsgrader.com"                     # seo.BRAND (not imported: seo pulls the landing modules)
MEMBER_MAX = 12                                       # entries the bell carries
TITLE_MAX, TEXT_MAX = 60, 240
LINK = re.compile(r"^/(?:[a-z0-9-]*)?(?:#(?:/|scout/)[a-z]+(?:\?[a-z0-9=&_.-]+)?)?$")
VIDEO = re.compile(r"^/media/[a-z0-9-]{1,40}\.(?:mp4|webm)$")
PAGES = ("board", "card", "games", "heat", "discrepancies", "split", "ev")   # the page tours (web/v3/page-tours.js TOURS)
DISCORD = re.compile(r"^https://discord\.gg/[A-Za-z0-9]{4,20}$")
# Member copy rules (owner): never "hit rate"/"win rate", no profit / ROI / win claims, no hedge or status labels, no rival name,
# no gendered pronouns, no internal codenames or test numbers.
BANNED = re.compile(r"hit rate|win rate|winrate|profit|\broi\b|guarantee|\block\b|sure thing|wins? more|beat the books|"
                    r"unconfirmed|not confirmed|provisional|\bbeta\b|research only|coming soon|updating|may vary|shadow|"
                    r"pickfinder|no bet|\bfade\b|\bsharp\b|\b(?:he|she|his|her|him|hers)\b|"
                    r"\b[a-z]{1,4}-\d{1,4}[a-z]?\b|walk-forward|holdout|\bci\b|p-value|\$\d", re.I)

_LOCK = threading.Lock()
_CACHE = {}                                           # path -> (mtime, doc)


def _read(path=None):
    p = Path(path or PATH)
    mt = p.stat().st_mtime
    hit = _CACHE.get(str(p))
    if hit and hit[0] == mt:
        return hit[1]
    with _LOCK:
        doc = json.loads(p.read_text(encoding="utf-8"))
        _CACHE[str(p)] = (mt, doc)
        return doc


def validate(doc):
    """-> [problem, ...]; [] = the file may ship."""
    out = []
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        return ["entries missing"]
    if doc.get("discord_url") is not None and not DISCORD.match(str(doc["discord_url"])):
        out.append("discord_url is not a discord.gg invite")
    for k, v in (doc.get("videos") or {}).items():
        if k not in PAGES:
            out.append(f"videos: unknown page {k}")
        elif v is not None and not VIDEO.match(str(v)):
            out.append(f"videos.{k}: a site-hosted /media/<name>.mp4|webm path or null")
    seen, last = set(), None
    for i, e in enumerate(doc["entries"]):
        w = f"entry {i} ({e.get('id')})"
        if not isinstance(e, dict):
            out.append(f"{w}: not an object")
            continue
        if not re.match(r"^[a-z0-9-]{2,40}$", str(e.get("id") or "")) or e["id"] in seen:
            out.append(f"{w}: id missing, malformed or repeated")
        seen.add(e.get("id"))
        try:
            d = date.fromisoformat(str(e.get("date")))
        except ValueError:
            out.append(f"{w}: date is not YYYY-MM-DD")
            continue
        if last and d > last:
            out.append(f"{w}: not newest first")
        last = d
        t, x = str(e.get("title") or ""), str(e.get("text") or "")
        if not t or len(t) > TITLE_MAX:
            out.append(f"{w}: title empty or over {TITLE_MAX}")
        if not x or len(x) > TEXT_MAX:
            out.append(f"{w}: text empty or over {TEXT_MAX}")
        m = BANNED.search(t + " " + x)
        if m:
            out.append(f"{w}: banned wording {m.group(0)!r}")
        if not LINK.match(str(e.get("link") or "")):
            out.append(f"{w}: link must be a site route")
        if not isinstance(e.get("sports", []), list):
            out.append(f"{w}: sports must be a list")
    return out


def member_doc(path=None):
    """{"entries": newest MEMBER_MAX, "discord": url|None, "videos": {page: path} (set ones only)} - what the bell serves.
    A file that fails validate() serves no entries (never half-checked copy); the Discord link stays if it is valid."""
    try:
        doc = _read(path)
    except (OSError, ValueError):
        return {"entries": [], "discord": None, "videos": {}}
    ok = not validate(doc)
    disc = doc.get("discord_url") if DISCORD.match(str(doc.get("discord_url") or "")) else None
    return {"entries": [{k: e.get(k) for k in ("id", "date", "title", "text", "link")} for e in doc["entries"][:MEMBER_MAX]] if ok else [],
            "discord": disc, "videos": {k: v for k, v in (doc.get("videos") or {}).items() if ok and v and k in PAGES}}


def _since(doc, since):
    es = doc.get("entries") or []
    return [e for e in es if not since or str(e.get("date")) >= since]


def x_posts(doc, since=None):
    """One X post per entry, each within X's 280 (posts.x_len weighting): title, text, link. Text is cut at a word if needed."""
    import posts
    out = []
    for e in _since(doc, since):
        url = BRAND + str(e["link"])
        head = f"New in Prop Grader: {e['title']}\n\n"
        body = str(e["text"])
        while body and posts.x_len(head + body + "\n\n" + url) > posts.X_LIMIT:
            body = body[:body.rfind(" ", 0, len(body) - 1)].rstrip(" ,;:") + "…" if " " in body else ""
        out.append(head + body + "\n\n" + url)
    return out


def email(doc, since=None):
    """{"subject", "text"} - a plain win-back email body listing what changed since `since` (all entries when None)."""
    es = _since(doc, since)
    lines = ["Here is what changed in Prop Grader" + (f" since {_day(since)}" if since else "") + ":", ""]
    for e in es:
        lines.append(f"- {_day(e['date'])}: {e['title']}. {e['text']}")
    lines += ["", f"Open Prop Grader: {BRAND}/#/board", "Research tool, not betting advice."]
    n = len(es)
    return {"subject": f"{n} new thing{'s' if n != 1 else ''} in Prop Grader" if n else "What's new in Prop Grader", "text": "\n".join(lines)}


def _day(iso):
    d = date.fromisoformat(str(iso))
    return d.strftime("%b ") + str(d.day)


def main(argv):
    args = list(argv)
    since = None
    if "--since" in args:
        i = args.index("--since")
        since = args[i + 1]
        del args[i:i + 2]
    doc = _read()
    cmd = args[0] if args else "check"
    if cmd == "check":
        probs = validate(doc)
        print("\n".join(probs) if probs else f"ok: {len(doc['entries'])} entries")
        return 1 if probs else 0
    if cmd == "x":
        print("\n\n-----\n\n".join(x_posts(doc, since)))
    elif cmd == "email":
        e = email(doc, since)
        print("Subject: " + e["subject"] + "\n\n" + e["text"])
    elif cmd == "json":
        print(json.dumps({"x": x_posts(doc, since), "email": email(doc, since)}, ensure_ascii=False, indent=1))
    else:
        print("usage: python whatsnew.py check | export x|email|json [--since YYYY-MM-DD]")
        return 2
    return 0


if __name__ == "__main__":                            # python whatsnew.py export x --since 2026-12-10
    a = sys.argv[1:]
    if a and a[0] == "export":
        a = a[1:]
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main(a))
