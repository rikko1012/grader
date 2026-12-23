"""every-line-1223: PrizePicks' alternate lines (goblins and demons) of the newer leagues.

Owner, Dec 23 2026: "we need to have every single player prop available with a model grade and stake no expectations".

Until then sports/new_sports/offers.py left every one of them out (CFB 2,641 of 3,909 lines, CBB 790 of 1,004, NHL 69 of 102). They
live in a file of their own, one entry per prop with its lines under it:

  <root>/<sport>/alternates.json       the app's last list (rewritten with every read; the collector's standard file is untouched)
  <root>/<sport>/alternate-logs.json   past games of the props that have no row on the board (made by the member job, kept 3 hours)

so nothing that reads offers.json sees them: no forecast receipt, no quote revision and no settlement is stored for an alternate line,
and the readers of the standard lines work on the same rows as before. The board route adds them for a caller that asks
(?alternates=1); the web service (workspace_alternates.py) turns them into rows. No provider is asked for anything here."""
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

FILE, LOGS = "alternates.json", "alternate-logs.json"
SCHEMA = 1
MAX_AGE_S = 300                     # = member.QUOTE_MAX_AGE_S: an older list is not on the board
MAX_FILE = 12 * 1024 * 1024
LOG_KEEP_S = 3 * 3600               # past games are read again after this
LOG_RETRY_S = 1800                  # a player whose identity was not proved is asked again after this
LOG_PROPS = 160                     # props per sport and run whose past games are looked up
VARIANTS = ("goblin", "demon")
PROP = ("event_id", "player_id", "player", "role", "team", "team_name", "teams", "opponent", "opponent_name", "match", "stat",
        "label", "scope", "start", "competition_code", "team_aliases", "team_names")
KEY = ("event_id", "player_id", "stat", "scope", "start")
SIDES = {("over",): 1, ("under",): 2, ("over", "under"): 3}


def prop_id(o):
    return "|".join(str(o.get(k)) for k in KEY)


def gather(rows, props):
    """Add rows to `props` ({prop: entry}): soccer gives its list in parts, so its 10,000 rows never stand in memory together."""
    for r in rows:
        k = prop_id(r)
        p = props.get(k)
        if p is None:
            p = props[k] = {"o": {f: r[f] for f in PROP if r.get(f) is not None}, "l": []}
        p["l"].append([r["offer_id"], r["line"], r["variant"], SIDES[tuple(s for s in ("over", "under") if s in r["sides"])],
                       r["revision"][:16]])
    return props


def compact(rows):
    """[{"o": the prop, "l": [[offer id, line, variant, sides, revision], ...]}], each prop's lines in line order."""
    return _sorted(gather(rows, {}))


def _sorted(props):
    for p in props.values():
        p["l"].sort(key=lambda x: (x[1], x[2], x[0]))
    return sorted(props.values(), key=lambda p: (p["o"]["start"], p["o"].get("player") or "", p["o"]["stat"], p["o"]["scope"]))


def _write(path, doc):
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=True, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def publish(directory, sport, observed, rows, props=None):
    """Replace the sport's list (rows, or props already gathered). An answer without alternates takes the old ones off."""
    props = compact(rows) if props is None else _sorted(props)
    _write(Path(directory) / FILE, {"schema": SCHEMA, "sport": sport, "built_at": observed,
                                    "lines": sum(len(p["l"]) for p in props), "props": props})


def beside(body, lines):
    """An encoded answer with the lines added, and a stamp of what it holds: the caller knows an unchanged board without reading it."""
    if not isinstance(body, bytes) or not body.startswith(b'{"') or not body.endswith(b"}"):
        return body
    h = hashlib.blake2b(body, digest_size=12)
    h.update(lines or b"")
    return b"".join((memoryview(body)[:-1], *((b',"alternates":', lines) if lines else ()), b',"stamp":"', h.hexdigest().encode(), b'"}'))


def _load(path, sport):
    try:
        if path.stat().st_size > MAX_FILE:
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA and doc.get("sport") == sport else None
    except (OSError, ValueError):
        return None


def _age(doc, now):
    try:
        return now - datetime.fromisoformat(doc["built_at"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return float("inf")


def _stamp(path):
    try:
        st = path.stat()
        return st.st_ino, st.st_mtime_ns, st.st_size
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------ the board route
_PANEL, _LOCK = {}, threading.Lock()


def panel(root, sport, now=None):
    """The current list with its past games as bytes, or None. Encoded once per file version and shared; only the bytes are kept."""
    now = time.time() if now is None else now
    d = Path(root) / sport
    key = str(d), _stamp(d / FILE), _stamp(d / LOGS)
    if key[1] is None:
        return None
    with _LOCK:
        hit = _PANEL.get(sport)
        if hit is None or hit[0] != key:
            doc = _load(d / FILE, sport)
            body, built = None, 0.
            if doc and doc.get("props"):
                built = datetime.fromisoformat(doc["built_at"]).timestamp()
                logs = (_load(d / LOGS, sport) or {}).get("logs") or {}
                for p in doc["props"]:
                    got = logs.get(prop_id(p["o"])) or {}
                    if got.get("log"):
                        p["log"] = got["log"]
                body = json.dumps({"at": doc["built_at"], "lines": doc["lines"], "props": doc["props"]}, separators=(",", ":"),
                                  ensure_ascii=True, allow_nan=False).encode()
            hit = _PANEL[sport] = (key, built, body)
    return hit[2] if hit[2] and 0 <= now - hit[1] <= MAX_AGE_S else None


# ------------------------------------------------------------------------------------------------ past games (member job)
def missing(root, sport, doc, now=None):
    """Props of the current list whose player has no row with past games at that stat and period on the board just built."""
    now = time.time() if now is None else now
    d = Path(root) / sport
    alt = _load(d / FILE, sport)
    if not alt or not alt.get("props") or not 0 <= _age(alt, now) <= MAX_AGE_S:
        return []
    links, have = {}, set()
    for r in doc.get("rows") or ():
        o, who = r["offer"], r.get("identity") or r.get("link") or r.get("research_log") or {}
        for k in ("event_id", "player_id"):
            if who.get(k):
                links.setdefault((k, o.get(k)), set()).add(who[k])
        if who.get("player_id") and ((r.get("history") or {}).get("games") or (r.get("research_log") or {}).get("games")):
            have.add((who["player_id"], o["stat"], o["scope"]))
    from . import research, splits
    old = (_load(d / LOGS, sport) or {}).get("logs") or {}
    out = []
    for p in alt["props"]:
        o = dict(p["o"], sport=sport, platform="prizepicks", variant="standard", line=p["l"][0][1], sides={"over": {}},
                 offer_id=p["l"][0][0], revision=p["l"][0][4], observed_at=alt["built_at"])
        link = {k: next(iter(links[k, o[k]])) for k in ("event_id", "player_id") if len(links.get((k, o[k])) or ()) == 1}
        if (link.get("player_id"), o["stat"], o["scope"]) in have:
            continue
        if not ((o["scope"] == "full_game" or sport in ("cod", "valorant")) and research.formula(sport, o["stat"]) or splits.supported(sport, o)):
            continue
        got = old.get(prop_id(o))
        if got and now - got["at"] < (LOG_KEEP_S if got.get("log") else LOG_RETRY_S):
            continue
        out.append({"offer": o, "quote": {"observed_at": alt["built_at"]}, **({"link": link} if link else {})})
    return out[:LOG_PROPS]


def logs(root, sport, rows, now, seconds):
    """Look up the past games of `rows` (missing) inside `seconds` and keep them beside the list. -> props with games found."""
    from . import member_research
    d, t0 = Path(root) / sport, time.monotonic()
    if not rows or seconds <= .5 or not (d / "history.db").exists():
        return 0
    at = datetime.fromtimestamp(now, timezone.utc).isoformat()
    member_research.attach(d, sport, rows, at, 4 * 1024 * 1024, seconds)
    finished = time.monotonic() - t0 < min(seconds, 7.) * .9       # stopped by the clock: the rest is asked again next run
    old = (_load(d / LOGS, sport) or {}).get("logs") or {}
    keep = {k: v for k, v in old.items() if now - v["at"] < LOG_KEEP_S}
    found = 0
    for r in rows:
        log = r.get("research_log")
        if log:
            keep[prop_id(r["offer"])] = {"at": now, "log": log}
            found += 1
        elif finished:
            keep[prop_id(r["offer"])] = {"at": now}
    _write(d / LOGS, {"schema": SCHEMA, "sport": sport, "logs": keep})
    return found


def key(label, combo=False):
    """The board's own key of a stat we have no name for: the app's exact words, never a guess at one of ours (the rule of
    sports/listed.stat_key, so an NBA and a college line with the same words share a key)."""
    return ("pp_combo_" if combo else "pp_") + hashlib.sha256((label + "|" + label).encode()).hexdigest()[:16]
