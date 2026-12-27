"""changelog-bell-1220 (WAVE_B_SPEC S22 / slice WB-9; owner PDF "PickFinder vs Prop Grader", Product polish): the member bell's
shared doc, board-drop records, and the page-tour step counter.

Flags (server.py DEFAULT_ON; read per call, Render "0" is the rollback and the route answers as an unknown route):
  SCOUT_WB_POLISH   the bell button, What's new, page tours, Share to Discord (web/v3/bell.js, page-tours.js), GET bell,
                    POST tour-step, /admin/tour_steps.json
  SCOUT_WB_ALERTS   board-drop records (the background pass below) and their bell items
Off by default, owner account steps first (spec 6.5):
  SCOUT_BOARD_DROP_PUSH=1     a board drop that matches a subscriber's saved filters is pushed through Whop, on workspace_alerts'
                              own subscription, cooldown (900 s), daily cap (12) and deliveries table - never a second sender
  SCOUT_BOARD_DROP_DISCORD=1  + DISCORD_BOARD_DROP_WEBHOOK: one summary post per drop to the owner's Discord webhook (no member data)

What the bell doc holds (one shared body per (sports this member sees, store generation), <= BODY_MAX, built at most once a minute):
  whatsnew  the dated What's new list (whatsnew.member_doc: content/whatsnew.json, copy-checked)
  drops     the last day's board drops of those sports: when PrizePicks / Underdog put up a batch of new lines, how many, how many
            carry a letter, how many B+ or better, the three best by Grader chance, and the new rows' keys (capped) so the page filters
            them through the member's saved views itself (no per-member work on the server)
Settled picks come from the member's own /mine page (cached by rev) and Pick of the Day from /potd; the page reads both itself.

Board drops are found by a background pass every PASS_S, never on a member request. A drop needs the app's feed state "ok" on
this pass AND the last one (a feed blip or a deploy never fires one: the first pass after a start is a baseline only), and a key
seen in the last GONE_KEEP_S does not count as new when it comes back. Rows of one app and sport within MERGE_S join one drop."""
import hashlib
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1
FLAG_POLISH = "SCOUT_WB_POLISH"
FLAG_ALERTS = "SCOUT_WB_ALERTS"
DROP_BOOKS = ("prizepicks", "underdog")
BOOK_LABEL = {"prizepicks": "PrizePicks", "underdog": "Underdog"}
SPORT_LABEL = {"cs2": "CS2", "lol": "LoL", "dota": "Dota 2", "nba": "NBA", "nfl": "NFL", "soccer": "Soccer", "tennis": "Tennis"}
DROP_SPORTS = ("cs2", "lol", "dota", "nba", "nfl", "soccer", "tennis")
BPLUS = ("A+", "A", "A-", "B+")
LETTERS = ("A+", "A", "A-", "B+", "B", "B-", "C")
PASS_S = 120
STALE_S = 3 * PASS_S                    # a (sport, app) not observed for this long starts again from a baseline
MERGE_S = 900
GONE_KEEP_S = 6 * 3600
KEEP_S = 3 * 86400
SHOW_S = 86400
KEYS_MAX = 400                          # the page matches saved views on these; body() trims the oldest drops' keys first
BEST_MAX = 3
STATS_MAX = 6
DROPS_MAX = 12
BODY_MAX = 96 * 1024
BODY_TTL = 60
POST_MAX = 2048
TOUR_PER_MIN = 6

# The page tours (web/v3/page-tours.js TOURS: the same ids, tests/test_changelog_bell_1220.py checks both lists). Spec S22: Board 4,
# Card 3, Games 5 (the rival's 8 cut to 5), Heat 2, Discrepancies 3, Split 3, EV Advanced 3.
TOURS = {
    "board": ("filters", "row", "grade", "add"),
    "card": ("stepper", "split", "evidence"),
    "games": ("card", "price", "form", "props", "build"),
    "heat": ("crowd", "grader"),
    "discrepancies": ("pair", "chance", "payout"),
    "split": ("filters", "sample", "chance"),
    "ev": ("fair", "kelly", "grader"),
}

_LOCK = threading.Lock()
_GEN = {"n": 0}
_STATUS = {"state": "not_started", "passes": 0, "drops": 0, "baselines": 0, "last_pass_at": None, "error": None}
_THREAD = None


def _on(name):
    return os.environ.get(name, "").strip() == "1"


def polish_on():
    return _on(FLAG_POLISH)


def alerts_on():
    return polish_on() and _on(FLAG_ALERTS)


def push_on():
    if not (alerts_on() and _on("SCOUT_BOARD_DROP_PUSH")):
        return False
    import workspace_alerts
    return workspace_alerts.configured()


def discord_on():
    return alerts_on() and _on("SCOUT_BOARD_DROP_DISCORD") and bool((os.environ.get("DISCORD_BOARD_DROP_WEBHOOK") or "").strip())


def gen():
    return _GEN["n"]


def _now_iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ------------------------------------------------------------------------------------------------------------------ storage

def _root(root=None):
    if root is not None:
        return Path(root)
    import workspace_api
    return workspace_api.data_dir()


@contextmanager
def connect(root=None):
    path = _root(root) / "bell.db"
    db = sqlite3.connect(path, timeout=3)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS drops(id TEXT PRIMARY KEY, at REAL NOT NULL, updated REAL NOT NULL, sport TEXT NOT NULL, "
                   "book TEXT NOT NULL, doc TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS drops_at ON drops(at)")
        db.execute("CREATE TABLE IF NOT EXISTS tour_counts(day TEXT NOT NULL, tour TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL, "
                   "PRIMARY KEY(day, tour, kind))")
        db.commit()
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ------------------------------------------------------------------------------------------------------------ board drops

def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x


def chance(rec):
    """The chance the board prints on Grader's side (potd.printed_p's rule), or None: held, withheld, or no side. Never 0 for missing."""
    sc = rec.get("scout") or {}
    if sc.get("chance_withheld") or sc.get("hold"):
        return None
    sh = sc.get("shown")
    if isinstance(sh, dict) and sh.get("basis") == "excl_push" and _num(sh.get("p_side")):
        return float(sh["p_side"])
    side = sc.get("side")
    p = sc.get("p_over") if side == "over" else sc.get("p_under") if side == "under" else None
    p = p if _num(p) else sc.get("p_side") if _num(sc.get("p_side")) else None
    return float(p) if p is not None and 0 < p < 1 else None


def letter(rec):
    sc = rec.get("scout") or {}
    g = sc.get("grade")
    return g if g in LETTERS and not sc.get("hold") else None


def row_key(rec):
    """The hub's own row key (upgrade-hub.js key()): sport|platform|offer_id."""
    o = rec.get("offer") or {}
    return "|".join((str(rec.get("sport") or ""), str(o.get("platform") or ""), str(o.get("offer_id") or "")))


def _live(rec, now):
    st = (rec.get("state") or {}).get("kind")
    if st not in ("fresh", "ok", "ready", "live"):
        return False
    try:
        start = datetime.fromisoformat(str(rec["event"]["start_utc"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, TypeError, ValueError):
        return False
    return start > now


def compact(rec, sport=None):
    """One row as the bell names it: player, side, line, stat, letter or Lean, chance (None = not shown)."""
    sc, o = rec.get("scout") or {}, rec.get("offer") or {}
    side = sc.get("side") if sc.get("side") in ("over", "under") else None
    if __import__("self_audit").held_record(str(sport or rec.get("sport") or ""), rec):     # sa-1221: a held line names no letter or chance
        return {"key": row_key(rec), "player": (rec.get("player") or {}).get("name"), "side": None, "line": o.get("line"),
                "stat": (rec.get("market") or {}).get("stat_label") or (rec.get("market") or {}).get("stat"), "grade": None, "p": None}
    return {"key": row_key(rec), "player": (rec.get("player") or {}).get("name"), "side": side, "line": o.get("line"),
            "stat": (rec.get("market") or {}).get("stat_label") or (rec.get("market") or {}).get("stat"),
            "grade": letter(rec), "p": round(chance(rec), 4) if chance(rec) is not None and side else None}


def _blocked_keys(recs):
    """ga-guards-1221 (rollback SCOUT_GA_ALERT_GUARD=0 = every lettered row as before): keys of the rows workspace_alerts.ga_row
    never alerts on."""
    import workspace_alerts as wa
    if not wa.ga_alert_guard_on():
        return set()
    return {row_key(r) for r in recs if wa.ga_row(r) or not wa.actionable(r)}


def summarize(sport, book, recs, now, prior=None):
    """The drop record for `recs` (new rows of one app and sport), merged into `prior` (same drop, earlier pass) when given."""
    recs = list(recs)
    rows = [compact(r, sport) for r in recs]
    if prior:
        n = int(prior.get("n") or 0) + len(rows)
        graded = int(prior.get("graded") or 0) + sum(1 for x in rows if x["grade"])
        bplus = int(prior.get("bplus") or 0) + sum(1 for x in rows if x["grade"] in BPLUS)
        stats = dict(prior.get("stats_all") or {})
        keys = list(prior.get("keys") or [])
        best = list(prior.get("best") or [])
        at = prior.get("at")
        did = prior.get("id")
    else:
        n, graded, bplus, stats, keys, best = len(rows), sum(1 for x in rows if x["grade"]), sum(1 for x in rows if x["grade"] in BPLUS), {}, [], []
        at = _now_iso(now)
        did = hashlib.sha256(f"{sport}|{book}|{now:.3f}".encode()).hexdigest()[:16]
    for x in rows:
        if x["stat"]:
            stats[x["stat"]] = stats.get(x["stat"], 0) + 1
    for x in rows:
        if len(keys) >= KEYS_MAX:
            break
        if x["key"] not in keys:
            keys.append(x["key"])
    blocked = _blocked_keys(recs)
    blocked.update(x["key"] for x in rows if not x["grade"] or x["p"] is None)
    # A new quote can downgrade an earlier best row within this same drop.
    pool = {b["key"]: b for b in best if b["key"] not in blocked}
    for x in rows:
        if x["grade"] and x["p"] is not None and x["key"] not in blocked:
            pool[x["key"]] = x
    best = sorted(pool.values(), key=lambda b: (-(b["p"] or 0), str(b["player"])))[:BEST_MAX]
    top = sorted(stats.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"id": did, "at": at, "updated": _now_iso(now), "sport": sport, "sport_label": SPORT_LABEL.get(sport, sport.upper()),
            "book": book, "book_label": BOOK_LABEL.get(book, book), "n": n, "graded": graded, "bplus": bplus,
            "stats": [{"stat": k, "n": v} for k, v in top[:STATS_MAX]], "stats_all": stats, "best": best, "keys": keys,
            "more_keys": max(0, n - len(keys))}


class Rows:
    """The rows of one (sport, app) on a board snapshot. keys() are the snapshot's own index keys (no copy of a record is kept
    between passes); rec(k) builds the display record of one key, only for the few keys a pass finds new. A plain list of
    records (tests, callers holding records already) is wrapped by from_records."""
    __slots__ = ("_index", "_book", "_make", "_keys")

    def __init__(self, index, book, make):
        self._index, self._book, self._make, self._keys = index, book, make, None

    @classmethod
    def from_records(cls, recs):
        index = {row_key(r): r for r in recs or []}
        rows = cls(index, None, lambda r: r)
        rows._keys = set(index)
        return rows

    def keys(self):
        if self._keys is None:
            self._keys = {k for k in self._index if k[0] == self._book}
        return self._keys

    def rec(self, k):
        try:
            r = self._make(self._index[k])
        except Exception:                               # noqa: BLE001 - one unreadable row is skipped, never a failed pass
            return None
        return r if isinstance(r, dict) else None

    def __len__(self):
        return len(self.keys())

    def __iter__(self):
        for k in self.keys():
            r = self.rec(k)
            if r is not None:
                yield r


def as_shown(sport, new, units):
    """std-1: the new rows of a drop with the letters members read. A goblin, a demon or an alternate has none and a side that pays less
    has its lower one, which only the prop's other lines can tell: they are read from `units` ({(sport, app): (ok, Rows)}, both apps of
    this pass). Runs for a drop only; nothing is kept."""
    import grade_every as ge
    try:
        props, have = {ge.prop_key(r) for r in new}, {row_key(r) for r in new}
        others = []
        for (s, _book), (_ok, rows) in units.items():
            for r in rows if s == sport else ():
                if ge.prop_key(r) in props and row_key(r) not in have:
                    have.add(row_key(r))
                    others.append(r)
        return ge.for_slips(sport, new + others)[:len(new)]
    except Exception:                                   # noqa: BLE001 - never a letter that was not checked: such a drop names none
        return [dict(r, scout=dict(r.get("scout") or {}, grade=None, units=None)) for r in new]


class Watcher:
    """Per (sport, app): the keys on the last pass, whether its feed was ok then and when; keys that left the board recently.
    observe() -> the new rows that count toward a drop, or [] (baseline, feed not ok either side, not seen for STALE_S, or fewer
    than drop_min). Only key sets are kept between passes; records are built for new keys only."""

    def __init__(self, drop_min=None):
        self.prev = {}
        self.gone = {}
        self.pending = {}
        self.drop_min = drop_min or drop_min_env()

    def observe(self, sport, book, ok, rows, now):
        unit = (sport, book)
        rows = rows if isinstance(rows, Rows) else Rows.from_records(rows)
        cur = rows.keys()                            # every row the app lists (a held row that turns ok later is not "new")
        was = self.prev.get(unit)
        gone = self.gone.setdefault(unit, {})
        for k in [k for k, t in gone.items() if now - t > GONE_KEEP_S]:
            del gone[k]
        if not ok:
            self.prev[unit] = {"keys": was["keys"] if was else set(), "ok": False, "t": now}
            return []
        if was is None or not was["ok"] or now - was.get("t", now) > STALE_S:
            for k in cur:
                gone.pop(k, None)
            self.prev[unit] = {"keys": cur, "ok": True, "t": now}
            self.pending[unit] = None
            _STATUS["baselines"] += 1
            return []
        for k in was["keys"] - cur:
            gone[k] = now
        new = []
        for k in cur - was["keys"]:
            if k in gone:
                continue
            r = rows.rec(k)
            if r is not None and _live(r, now):
                new.append(r)
        for k in cur:
            gone.pop(k, None)
        self.prev[unit] = {"keys": cur, "ok": True, "t": now}
        # pieces of one drop that land across passes: kept until they reach drop_min within MERGE_S
        p = self.pending.get(unit)
        if p and now - p["t"] > MERGE_S:
            p = None
        if new:
            p = {"t": p["t"] if p else now, "rows": (p["rows"] if p else []) + new}
        self.pending[unit] = p
        if p and len(p["rows"]) >= self.drop_min:
            self.pending[unit] = None
            return p["rows"]
        return []


def drop_min_env():
    try:
        v = int(os.environ.get("SCOUT_BOARD_DROP_MIN") or 6)
    except ValueError:
        v = 6
    return max(3, min(v, 200))


def record_drop(sport, book, recs, now, root=None):
    """Store a drop (or extend the one this app and sport started within MERGE_S). -> the drop doc."""
    with _LOCK, connect(root) as db:
        r = db.execute("SELECT id, doc FROM drops WHERE sport=? AND book=? AND at>? ORDER BY at DESC LIMIT 1",
                       (sport, book, now - MERGE_S)).fetchone()
        prior = json.loads(r["doc"]) if r else None
        doc = summarize(sport, book, recs, now, prior)
        if prior:
            db.execute("UPDATE drops SET doc=?, updated=? WHERE id=?", (json.dumps(doc, separators=(",", ":")), now, doc["id"]))
        else:
            db.execute("INSERT INTO drops VALUES(?,?,?,?,?,?)", (doc["id"], now, now, sport, book, json.dumps(doc, separators=(",", ":"))))
        db.execute("DELETE FROM drops WHERE at<?", (now - KEEP_S,))
        _GEN["n"] += 1
    _STATUS["drops"] += 1
    return doc


def recent_drops(sports, now=None, root=None, limit=DROPS_MAX):
    now = time.time() if now is None else now
    sports = [s for s in sports if s in DROP_SPORTS]
    if not sports:
        return []
    try:
        with connect(root) as db:
            q = f"SELECT doc FROM drops WHERE at>? AND sport IN ({','.join('?' * len(sports))}) ORDER BY at DESC LIMIT ?"
            rows = db.execute(q, (now - SHOW_S, *sports, limit)).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for r in rows:
        d = json.loads(r["doc"])
        d.pop("stats_all", None)
        out.append(d)
    return out


def fresh_drops(since, root=None):
    """notify-1227: the drops that started after `since` (epoch), for notify.py: id, sport, app, the counts and labels, and both times."""
    out = []
    with connect(root) as db:
        for r in db.execute("SELECT id, at, updated, sport, book, doc FROM drops WHERE at>? ORDER BY at", (since,)):
            d = json.loads(r["doc"])
            out.append({"id": r["id"], "at_s": r["at"], "updated_s": r["updated"], "sport": r["sport"], "book": r["book"],
                        **{k: d.get(k) for k in ("sport_label", "book_label", "n", "graded", "bplus")}})
    return out


def _maker(sport):
    """index entry -> display record: CS2 rows through workspace_api.record_of (the board's own), the other boards keep it
    under "rec" (a dict or its JSON bytes) or are the record themselves (Dota)."""
    if sport == "cs2":
        import workspace_api
        return workspace_api.record_of

    def make(x):
        r = x.get("rec") if isinstance(x, dict) else None
        if r is None:
            return x if isinstance(x, dict) and isinstance(x.get("offer"), dict) else None
        return r if isinstance(r, dict) else json.loads(r)
    return make


def _boards(srv):
    """{(sport, app): (feed ok, Rows)} from the snapshots the boards already keep (potd.board's reads: the same shared keys, so
    this pass adds no board build of its own while members are on). Reads only the resident index keys and feed states: no
    snapshot body is parsed and nothing is kept between passes but the Watcher's key sets."""
    import workspace_api as api
    out = {}
    for sport in DROP_SPORTS:
        try:
            if sport == "lol" and not srv.lol_public():
                continue
            if sport in ("nba", "nfl") and os.environ.get("SPORTS_UI", "0") not in ("1", "true", "on"):
                continue
            if sport in ("soccer", "tennis") and os.environ.get(f"SCOUT_{sport.upper()}_ENABLED") != "1":
                continue
            if sport == "dota" and os.environ.get("SCOUT_DOTA_ENABLED") != "1":
                continue
            snap = api.snapshot(srv) if sport == "cs2" else api._adapter(sport).snapshot(srv, *(() if sport == "lol" else (sport,)))
        except Exception:
            continue
        if not isinstance(snap, dict) or not snap.get("body"):     # never read yet: not observed (an empty board still is)
            continue
        index = snap.get("index") or {}
        feeds, make = snap.get("feeds") or {}, _maker(sport)
        for book in DROP_BOOKS:
            out[(sport, book)] = ((feeds.get(book) or {}).get("state") == "ok", Rows(index, book, make))
    return out


_WATCH = {"w": None}


def pass_once(srv, now=None, root=None, boards=None):
    """One background pass: observe every (sport, app), store the drops, then the optional pushes. -> [drop docs]."""
    now = time.time() if now is None else now
    if _WATCH["w"] is None:
        _WATCH["w"] = Watcher()
    w = _WATCH["w"]
    found = []
    units = boards if boards is not None else _boards(srv)
    for (sport, book), (ok, recs) in sorted(units.items()):
        new = w.observe(sport, book, ok, recs, now)
        if new:
            new = as_shown(sport, new, units)
            doc = record_drop(sport, book, new, now, root)
            found.append((doc, new))
    notify = __import__("notify")
    for doc, new in found:
        if push_on() and not notify.on():       # notify-1227: its own kinds "drops" and "saved" tell these, once
            try:
                push_drop(doc, new, now)
            except Exception:
                pass
        if discord_on():
            try:
                discord_post(doc)
            except Exception:
                pass
    _STATUS.update(state="running", passes=_STATUS["passes"] + 1, last_pass_at=_now_iso(now), error=None)
    return [d for d, _ in found]


def forever(srv):
    while True:
        try:
            if alerts_on():
                pass_once(srv)
            else:
                _STATUS["state"] = "off"
                _WATCH["w"] = None          # a later switch-on starts from a fresh baseline
        except Exception as e:
            _STATUS.update(state="error", error=type(e).__name__)
        time.sleep(PASS_S)


def start(srv):
    """Started once by server.py next to workspace_alerts.start. Idles while SCOUT_WB_ALERTS is off."""
    global _THREAD
    with _LOCK:
        if _THREAD and _THREAD.is_alive():
            return
        _THREAD = threading.Thread(target=forever, args=(srv,), daemon=True, name="board-drops")
        _THREAD.start()


# ------------------------------------------------------------------------------------------- owner-step deliveries (flags OFF)

def drop_text(doc, matched=None, view=None):
    """One plain line naming a drop and its graded numbers (bell, Whop push, Discord). Never a win or money claim."""
    head = f"New {doc['sport_label']} lines on {doc['book_label']}: {doc['n']}"
    if doc.get("bplus"):
        head += f", {doc['bplus']} graded B+ or better"
    elif doc.get("graded"):
        head += f", {doc['graded']} with a letter"
    if matched and view:
        head += f". {matched} match {view}"
    b = (doc.get("best") or [None])[0]
    if b and b.get("p") is not None and b.get("side"):
        head += f". Top: {b['player']} {b['side'].title()} {_fmt(b['line'])} {b['stat']} · {b['grade']} · {b['p'] * 100:.1f}% model estimate"
    return head + "."


def _fmt(x):
    if _num(x):
        return f"{x:g}"
    return str(x or "")


def _rev(r):
    """workspace_alerts' seen-row revision of one record (the same hash _scan writes)."""
    return hashlib.sha256(json.dumps([r["sport"], r["offer"]["platform"], r["offer"]["offer_id"], r["offer"]["revision"]]).encode()).hexdigest()


def push_drop(doc, recs, now, root=None, state_for=None, send=None, access=None):
    """SCOUT_BOARD_DROP_PUSH: one Whop message per subscriber whose saved filters match rows of this drop, through workspace_alerts'
    subscription, cooldown, daily cap and deliveries rows. The rows it names are marked seen for that rule, so the saved-filter job
    never sends them again. -> number queued."""
    import workspace_alerts as wa
    if not wa.configured():
        return 0
    if state_for is None or root is None or access is None:
        import workspace_api as api
        import whop_auth
        root = api.data_dir() if root is None else root
        state_for = api.store().get_state if state_for is None else state_for
        access = whop_auth.has_access if access is None else access
    send = send or wa.deliver
    queued = 0
    with wa.connect(root) as db:
        subs = db.execute("SELECT * FROM subscriptions WHERE expires_at>?", (now,)).fetchall()
        for sub in subs:
            m = sub["member"]
            allowed = set(json.loads(sub["sports"]))
            if doc["sport"] not in allowed or now - sub["last_sent"] < wa.cooldown_s():
                continue
            sent = db.execute("SELECT count(*) FROM deliveries WHERE member=? AND at>?", (m, now - 86400)).fetchone()[0]
            if sent >= wa.daily_cap() or not access(sub["destination"]):
                continue
            prefs = (state_for(m).get("prefs") or {}).get("researchHub") or {}
            best_rule, best_rid, best_rows = None, None, []
            for rule in (prefs.get("alerts") or [])[:12]:
                if not isinstance(rule, dict) or not isinstance(rule.get("filters"), dict):
                    continue
                rid = hashlib.sha256(json.dumps(rule, sort_keys=True).encode()).hexdigest()
                # workspace_alerts._scan's rule: a new or changed rule gets its baseline from the saved-filter job first, never a push
                if not db.execute("SELECT 1 FROM baselines WHERE member=? AND rule=?", (m, rid)).fetchone():
                    continue
                hits = [r for r in recs if wa.match(r, rule["filters"], prefs.get("watch") or [], recs, now)
                        and not db.execute("SELECT 1 FROM seen WHERE member=? AND rule=? AND revision=?", (m, rid, _rev(r))).fetchone()]
                if len(hits) > len(best_rows):
                    best_rule, best_rid, best_rows = rule, rid, hits
            if not best_rows:
                continue
            for r in best_rows:
                db.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?,?)", (m, best_rid, _rev(r), now))
            db.execute("UPDATE subscriptions SET last_sent=?, status=? WHERE member=?", (now, "sending", m))
            db.execute("INSERT INTO deliveries VALUES(?,?)", (m, now))
            db.commit()
            name = str(best_rule.get("name") or "your saved filter")
            stop = wa.unsub_url(m)
            tail = f" Stop these alerts: {stop}" if stop else " Turn alerts off in Prop Grader > Alerts."
            text = drop_text(doc, len(best_rows), f"'{name}'")
            path = wa.prop_path(best_rows[0]) if wa.deeplink_on() else wa.ALERTS_PATH
            try:
                status = send(sub["destination"], "Prop Grader · New lines", text[:max(0, 500 - len(tail))] + tail, rest_path=path)
            except Exception:
                status = "delivery_unknown"
            db.execute("UPDATE subscriptions SET status=? WHERE member=?", (status, m))
            db.commit()
            queued += status == "queued"
    return queued


def discord_post(doc, session=None):
    """SCOUT_BOARD_DROP_DISCORD + DISCORD_BOARD_DROP_WEBHOOK (owner adds the webhook): one summary post, no member data.
    The URL and the answer are never logged."""
    import requests
    url = (os.environ.get("DISCORD_BOARD_DROP_WEBHOOK") or "").strip()
    if not url.startswith("https://discord.com/api/webhooks/"):
        return "not_configured"
    import whatsnew
    link = f"{whatsnew.BRAND}/#/board?sport={doc['sport']}"
    content = (drop_text(doc) + f"\n{link}")[:1900]
    r = (session or requests).post(url, json={"content": content, "allowed_mentions": {"parse": []}}, timeout=10, allow_redirects=False)
    return "posted" if r.status_code in (200, 204) else "refused"


# --------------------------------------------------------------------------------------------------------- member routes

def body(sports, now=None, root=None):
    import whatsnew
    doc = {"v": VERSION, "whatsnew": whatsnew.member_doc(), "drops": recent_drops(sports, now, root) if alerts_on() else [],
           "alerts": alerts_on(), "push": push_on()}
    raw = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    while len(raw) > BODY_MAX and doc["drops"]:        # never past the payload budget: the oldest drop's keys go first, then the drop
        keyed = [d for d in doc["drops"] if d.get("keys")]
        if keyed:
            d = keyed[-1]
            d["more_keys"] = int(d.get("more_keys") or 0) + len(d["keys"])
            d["keys"] = []
        else:
            doc["drops"].pop()
        raw = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return raw


def get_bell(h, srv, q, member, scratch, name):
    """GET /api/upgrade/bell: one shared body per (sports seen, store generation), rebuilt at most once a minute."""
    import workspace_api as api
    acc = api.access(h, srv, q)
    sports = tuple(s for s in DROP_SPORTS if acc.get(s))
    key = ("ws_bell", sports, gen(), alerts_on())
    st, raw = srv.shared(key, lambda: (200, body(sports)), ttl=BODY_TTL)
    return h.send_shared(key, st, raw, keep=60)


def clean_tour(raw):
    """-> (tour, [step ids seen, in TOURS order], done, auto) or None. Only whitelisted ids; nothing else is read or kept."""
    try:
        d = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or d.get("tour") not in TOURS:
        return None
    steps = TOURS[d["tour"]]
    seen = d.get("seen")
    seen = [s for s in steps if isinstance(seen, list) and s in seen]
    return d["tour"], seen, d.get("done") is True, d.get("auto") is True


def count_tour(tour, seen, done, now=None, root=None):
    """Aggregate counts only (no member id, no time finer than the UTC day): one start, one per step seen, one finish."""
    now = time.time() if now is None else now
    day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    kinds = ["start"] + ["step:" + s for s in seen] + (["done"] if done else [])
    with _LOCK, connect(root) as db:
        for k in kinds:
            db.execute("INSERT INTO tour_counts VALUES(?,?,?,1) ON CONFLICT(day, tour, kind) DO UPDATE SET n=n+1", (day, tour, k))
        db.execute("DELETE FROM tour_counts WHERE day<?", (datetime.fromtimestamp(now - 120 * 86400, timezone.utc).strftime("%Y-%m-%d"),))
    return kinds


def post_tour_step(h, srv, q, member, scratch, name, n):
    """POST /api/upgrade/tour-step {"tour", "seen": [step ids], "done"}: sent once when a page tour closes."""
    import smoke_ns
    import workspace_api as api
    raw = h.rfile.read(n) if n > 0 else b""
    if smoke_ns.active():
        return h.send(403, {"error": "not in the test namespace"})
    if n > POST_MAX:
        return h.send(413, {"error": "request too large"})
    api._HITS.setdefault("bell_tour", {})
    if api._limited(h, srv, "bell_tour", member, TOUR_PER_MIN):
        return None
    got = clean_tour(raw)
    if got is None:
        return h.send(400, {"error": "unknown tour"})
    tour, seen, done, _auto = got
    try:
        count_tour(tour, seen, done)
    except sqlite3.Error:
        return h.send(503, {"error": "busy"}, headers={"Retry-After": "5"})
    return h.send(200, {"ok": True})


ROUTES = {("GET", "bell"): get_bell, ("POST", "tour-step"): post_tour_step}


def route(method, name):
    """workspace_api.handle's registration: the handler, or None (flag off / not ours = the unknown-route answer)."""
    return ROUTES.get((method, name)) if polish_on() else None


# ------------------------------------------------------------------------------------------------------------- admin view

def admin_doc(root=None, days=30, now=None):
    """/admin/tour_steps.json: per page tour, starts, each step's views and the share reaching it, finishes; plus board-drop status."""
    now = time.time() if now is None else now
    since = datetime.fromtimestamp(now - days * 86400, timezone.utc).strftime("%Y-%m-%d")
    agg = {}
    try:
        with connect(root) as db:
            for r in db.execute("SELECT tour, kind, SUM(n) AS n FROM tour_counts WHERE day>=? GROUP BY tour, kind", (since,)):
                agg.setdefault(r["tour"], {})[r["kind"]] = r["n"]
            drops = [json.loads(r["doc"]) for r in db.execute("SELECT doc FROM drops ORDER BY at DESC LIMIT 20")]
    except sqlite3.Error:
        drops = []
    tours = []
    for t, steps in TOURS.items():
        a = agg.get(t, {})
        starts = int(a.get("start") or 0)
        tours.append({"tour": t, "steps_total": len(steps), "starts": starts, "finished": int(a.get("done") or 0),
                      "finish_share": round(a.get("done", 0) / starts, 3) if starts else None,
                      "steps": [{"step": s, "views": int(a.get("step:" + s) or 0),
                                 "share": round(a.get("step:" + s, 0) / starts, 3) if starts else None} for s in steps]})
    for d in drops:
        d.pop("stats_all", None)
    return {"v": VERSION, "days": days, "since": since, "flags": {"polish": polish_on(), "alerts": alerts_on(), "push": push_on(),
            "discord": discord_on()}, "tours": tours, "board_drops": {"status": dict(_STATUS), "drop_min": drop_min_env(), "recent": drops}}
