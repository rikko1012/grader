"""reviews.py - member reviews (/reviews): one review per paid Whop member, optional photos, every rating published.

Rules (FTC consumer-review rule; owner 2026-11-15): every review is posted straight away, 1-3 stars included. A review is
hidden only for spam, slurs/abuse or personal info - the reason is recorded (mod_log) and the same rule applies to every
rating. The average and the star breakdown are computed from every published review. One review per member, editable, the
edit date shown. No incentives. user_id is stored only to tie a review to its author and is never returned by any API.
Signed-in readers can report a public review, including its photos. Only a moderator may hide a review or suspend publication:
no number of reports takes a review's text or rating off the page. A reported PHOTO does come off the page, for everybody, at the first
report by a paying member (HOLDS_PER_DAY photos a day each) and until the owner has looked at it (photo_checks; "Show photo again" in the owner's list, after which reports no longer hide it).
Somebody who is signed in without a plan, or came in with a purchase of Apple's test store, can report too: it is recorded and hides
nothing for others.
A former member can still remove their own review. What a member writes passes post_filter first (SCOUT_POST_FILTER): slurs, sexual
insults, threats, links and phone numbers are refused before anything is stored.

Storage: reviews.db (its own SQLite file, WAL) and review_photos/ in workspace_api.data_dir(). Reads never create the
database: with no review written yet every read answers an empty page. Photos are re-encoded server-side (libvips, imported
on the first upload only): EXIF/GPS and every other metadata dropped, <= 1600 px full + <= 480 px thumbnail, one decode
at a time. File names are a hash of (member, bytes), so two members' identical photos never share a file.

Switches, read per request: REVIEWS_PAGE=0 -> every public reviews route 404 (owner tools still work);
REVIEWS_WRITE=0 -> page readable, every member write refused; REVIEWS_PHOTOS=0 -> photo upload refused, upload UI hidden.

Nothing here grades, reads a forecast or touches the model.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse, urlsplit

import post_filter

# ---------------------------------------------------------------- limits
STARS = (1, 2, 3, 4, 5)
BODY_MIN, BODY_MAX, TITLE_MAX, REPLY_MAX, NOTE_MAX = 10, 1500, 80, 1500, 300
MAX_PHOTOS = 3
PAGE_SIZE = 20
MAX_PAGE = 500
JSON_MAX = 8 * 1024                     # every reviews JSON body (a 1,500-char review in UTF-8 is far below this)
PHOTO_MAX = 8 * 1024 * 1024             # raw upload cap (the page sends a <= 1600 px JPEG, normally < 1 MB)
FULL_PX, THUMB_PX, QUALITY = 1600, 480, 82
MAX_PIXELS = 24_000_000                 # JPEG: refused above this before decoding (libjpeg then decodes at a reduced scale)
MAX_PIXELS_OTHER = 10_000_000           # PNG / WEBP decode at full size (RGBA 4 bytes/px): a tighter cap keeps one decode < ~40 MB
FORMATS = ("JPEG", "PNG", "WEBP")
UPLOAD_TYPES = ("image/jpeg", "image/png", "image/webp", "application/octet-stream")
PHOTOS_CAP_BYTES = 300 * 1024 * 1024    # review_photos/ total
MIN_FREE_BYTES = 800 * 1024 * 1024      # the /data disk keeps this much free
ORPHAN_S = 24 * 3600                    # an uploaded photo never attached to a review is removed after this
UPLOADS_PER_HOUR = 10
WRITES_PER_HOUR = 30
REPORTS_PER_HOUR = 10
HOLDS_PER_DAY = 6                       # photos one member's reports can take off the page in a day; later reports are recorded only
MAX_PENDING_PER_REVIEW = 250
UPLOAD_SLOTS = 2                        # uploads whose body may be in memory at once
HIDE_REASONS = {"spam": "Spam", "abuse": "Slurs or abuse", "personal_info": "Personal info"}
SORTS = {"new": "created_at DESC, id DESC", "high": "stars DESC, created_at DESC, id DESC",
         "low": "stars ASC, created_at DESC, id DESC"}
OWNER_NAME = "1Time (owner)"
NO_NAME = "Prop Grader member"
PHOTO_RE = re.compile(r"^/reviews/p/([0-9a-f]{32})(_t)?\.jpg$")
ID_RE = re.compile(r"^[0-9a-f]{32}$")
NEXT_PAGES = {"reviews": "/reviews"}    # /auth/login?next=<key>: a fixed allow-list, never a raw URL
NEXT_COOKIE = "cs2s_next"
# Journey 2026-11-30 (share links that survive sign-in): besides a NEXT_PAGES key, ?next= may name one of the app's own pages, with
# a query and a fragment from a strict character set (a member's deep link: /?sport=nba&player=..&stat=..&period=.. or a hub hash
# route like /#/board?sport=nba). Never a scheme, a host, '//', a backslash, a control character, an /admin, /api or /auth path, an
# admin token or a sign-in error code. Checked at /auth/login, on the canonical-host hop and again when the callback reads the cookie.
NEXT_PATHS = ("/", "/lol", "/sports", "/sports/", "/reviews", "/record")
NEXT_MAX = 600
NEXT_PREFIX = "b."                      # cookie value of a page target: "b." + base64url(target); a NEXT_PAGES key is stored as it is
_NEXT_QUERY = re.compile(r"[A-Za-z0-9._~%=&+:|,!*-]*")       # no '/', '?', '#', '\', quote, space, '<', '>' or ';'
_NEXT_FRAG = re.compile(r"[A-Za-z0-9._~%=&+:|,!*/?-]*")      # a hub route: #/board?sport=nba&open=..
_NEXT_DROP = ("signin_error",)                                # stripped from the query (the page shows the error itself)


def safe_next(raw):
    """-> the same-origin address a sign-in may return to (a NEXT_PAGES key's page, or one of NEXT_PATHS with an optional query and
    fragment), or None. The value is the once-decoded ?next= text (or the path+query of a same-host Referer)."""
    if not isinstance(raw, str) or not raw or len(raw) > NEXT_MAX:
        return None
    if raw in NEXT_PAGES:
        return NEXT_PAGES[raw]
    rest, hash_, frag = raw.partition("#")
    path, _, query = rest.partition("?")
    if path not in NEXT_PATHS or not _NEXT_QUERY.fullmatch(query) or not _NEXT_FRAG.fullmatch(frag):
        return None
    try:
        plain = unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return None
    if any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in plain):
        return None
    for part in (query + "&" + frag.partition("?")[2]).split("&"):
        if "token" in unquote(part.partition("=")[0]).lower():   # an owner link's ?token= never rides through a sign-in
            return None
    kept = [p for p in query.split("&") if p and unquote(p.partition("=")[0]) not in _NEXT_DROP]
    out = path + ("?" + "&".join(kept) if kept else "") + (hash_ + frag if frag else "")
    return out if len(out) <= NEXT_MAX else None


def next_cookie_value(target):
    """The cs2s_next cookie value for a target safe_next() returned (cookie-safe characters only)."""
    for k, v in NEXT_PAGES.items():
        if v == target:
            return k
    return NEXT_PREFIX + base64.urlsafe_b64encode(target.encode("utf-8")).decode("ascii").rstrip("=")


def next_from_cookie(value):
    """-> the validated address a cs2s_next cookie names, or None (checked again: a cookie is never trusted as stored)."""
    if not value:
        return None
    if value in NEXT_PAGES:
        return NEXT_PAGES[value]
    if not value.startswith(NEXT_PREFIX) or len(value) > 2 * NEXT_MAX:
        return None
    b = value[len(NEXT_PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    return safe_next(raw)


def next_from_referer(referer, host):
    """A bare /auth/login link (the landing's and the gate's Sign in) returns to the page it was pressed on: the Referer's path and
    query when it comes from this same host. Referrer-Policy is same-origin, so another site sends none; a fragment never arrives,
    which is why the member share link carries the prop in its query."""
    if not referer or not host:
        return None
    try:
        u = urlsplit(referer)
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or u.netloc.lower() != host.strip().lower() or u.username or u.password:
        return None
    target = safe_next(u.path + ("?" + u.query if u.query else ""))
    return target if target and target != "/" else None

GEN = [0]                               # bumped on every write: part of every cache key, so a write is seen at once
_WRITE = threading.Lock()
_DECODE = threading.Lock()
_SLOTS = threading.BoundedSemaphore(UPLOAD_SLOTS)
_RATE, _RATE_LOCK = {}, threading.Lock()
_BLOCKED = [(None, frozenset())]         # one (write generation, ids), replaced as a whole
_SWEEP = {"at": 0.0}
_INIT = set()
_INIT_LOCK = threading.Lock()


class Refused(Exception):
    """A request the rules refuse: (HTTP status, plain message for the member)."""
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status, self.msg = status, msg


def _off(flag):
    return os.environ.get(flag, "").strip().lower() in ("0", "false", "no", "off")


def _pixel(body):
    """The public /reviews page with the Whop Pixel (flag SCOUT_WHOP_PIXEL; off = the same bytes)."""
    try:
        import landing_v3
        return landing_v3.pixel_page(body)
    except Exception:
        return body


def page_on():
    return not _off("REVIEWS_PAGE")


def _seo_on():
    try:
        import seo
        return seo.on()
    except Exception:
        return False


def write_on():
    return page_on() and not _off("REVIEWS_WRITE")


def photos_on():
    return write_on() and not _off("REVIEWS_PHOTOS")


# ---------------------------------------------------------------- storage
def data_dir():
    import workspace_api
    return Path(workspace_api.data_dir())


def db_path():
    return data_dir() / "reviews.db"


def photo_dir():
    return data_dir() / "review_photos"


SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL,
  name_style TEXT NOT NULL DEFAULT 'short',
  stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  photos TEXT NOT NULL DEFAULT '[]',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  hidden INTEGER NOT NULL DEFAULT 0,
  hidden_reason TEXT,
  hidden_note TEXT,
  hidden_at INTEGER,
  owner_reply TEXT,
  owner_reply_at INTEGER);
CREATE INDEX IF NOT EXISTS reviews_pub ON reviews(hidden, created_at);
CREATE TABLE IF NOT EXISTS photos(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  bytes INTEGER NOT NULL,
  created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS photos_user ON photos(user_id);
CREATE TABLE IF NOT EXISTS mod_log(
  ts INTEGER NOT NULL, review_id INTEGER NOT NULL, action TEXT NOT NULL, reason TEXT, note TEXT, stars INTEGER);
-- Additive migration. Existing reviews keep their ids, timestamps, ratings, moderation state and photos.
CREATE TABLE IF NOT EXISTS review_keys(
  review_id INTEGER PRIMARY KEY, report_id TEXT NOT NULL UNIQUE DEFAULT (lower(hex(randomblob(16)))),
  revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS review_reports(
  review_id INTEGER NOT NULL, reporter BLOB NOT NULL, reason TEXT NOT NULL, reported_at INTEGER NOT NULL,
  revision INTEGER NOT NULL, resolved_at INTEGER, PRIMARY KEY(review_id, reporter));
CREATE INDEX IF NOT EXISTS review_reports_pending ON review_reports(review_id, reason) WHERE resolved_at IS NULL;
CREATE TABLE IF NOT EXISTS review_blocks(
  review_id INTEGER PRIMARY KEY, author BLOB NOT NULL UNIQUE, reason TEXT NOT NULL, blocked_at INTEGER NOT NULL);
-- A photo somebody reported: 'held' = off the page until the owner has looked, 'ok' = the owner put it back. By photo id, which is made of
-- the member and the picture, so the same picture sent again is still held.
CREATE TABLE IF NOT EXISTS photo_checks(
  photo TEXT PRIMARY KEY, state TEXT NOT NULL, at INTEGER NOT NULL, author BLOB);
CREATE TRIGGER IF NOT EXISTS review_key_insert AFTER INSERT ON reviews BEGIN
  INSERT INTO review_keys(review_id) VALUES(NEW.id);
END;
CREATE TRIGGER IF NOT EXISTS review_key_edit AFTER UPDATE ON reviews
WHEN OLD.title <> NEW.title OR OLD.body <> NEW.body OR OLD.photos <> NEW.photos
     OR OLD.display_name <> NEW.display_name OR OLD.stars <> NEW.stars BEGIN
  UPDATE review_keys SET revision=revision+1 WHERE review_id=NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS review_key_delete AFTER DELETE ON reviews BEGIN
  DELETE FROM review_keys WHERE review_id=OLD.id;
  DELETE FROM review_reports WHERE review_id=OLD.id;
END;
INSERT INTO review_keys(review_id)
  SELECT id FROM reviews WHERE NOT EXISTS (SELECT 1 FROM review_keys WHERE review_id=reviews.id);
"""


def _add_columns(con):
    """review_reports.tester: 1 = sent with a purchase of Apple's test store. photo_checks.author: a private tag of the photo's member, so
    that Delete account finds the row after the photo is gone. An older database gets the column once."""
    for table, column, kind in (("review_reports", "tester", "INTEGER NOT NULL DEFAULT 0"), ("photo_checks", "author", "BLOB")):
        if column not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
            try:
                with con:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            except sqlite3.OperationalError as e:
                if "duplicate column" not in str(e):        # another process was first
                    raise


def _connect(create=False):
    """A connection per operation (closed by the caller). create=False and no database yet -> None (reads never create it)."""
    p = db_path()
    if not create and not p.exists():
        return None
    if create:
        p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=10000")
    key = str(p)
    if key not in _INIT:
        with _INIT_LOCK:
            if key not in _INIT:
                try:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.executescript(SCHEMA)
                    _add_columns(con)
                    _INIT.add(key)
                except Exception:
                    con.close()
                    raise
    return con


def _bump():
    GEN[0] += 1


def _now():
    return int(time.time())


def _iso(ts):
    return datetime.fromtimestamp(int(ts), timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if ts else None


# ---------------------------------------------------------------- text
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")


def clean_line(s, cap):
    s = _CTRL.sub(" ", str(s or "").replace("\n", " ").replace("\r", " ").replace("\t", " "))
    return re.sub(r"\s+", " ", s).strip()[:cap]


def clean_body(s):
    s = str(s or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    s = _CTRL.sub("", s)
    s = re.sub(r"[ ]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return "\n".join(line.strip() for line in s.split("\n")).strip()


def names(whop_name):
    """-> {'short', 'full'} from the Whop session name. short = first name + last initial ("Sam K."); a one-word handle stays
    as it is; empty, email-like or refused by post_filter -> "Prop Grader member"."""
    n = clean_line(whop_name, 60)
    if not n or "@" in n:
        return {"short": NO_NAME, "full": NO_NAME}
    parts = n.split(" ")
    short = f"{parts[0][:30]} {parts[-1][0].upper()}." if len(parts) >= 2 else parts[0][:30]
    out = {"short": short, "full": n}
    # A name is not typed here, so there is nothing to correct in the form: one that cannot be posted is left out.
    if post_filter.on() and post_filter.poses(n):           # "Prop Grader Support", "Admin": nobody else speaks for us or for Apple
        return {"short": NO_NAME, "full": NO_NAME}
    return {k: NO_NAME if post_filter.find(v) else v for k, v in out.items()} if post_filter.on() else out


# ---------------------------------------------------------------- photos
def _photo_files(pid):
    d = photo_dir()
    return d / f"{pid}.jpg", d / f"{pid}_t.jpg"


def photo_urls(pid):
    return {"id": pid, "thumb": f"/reviews/p/{pid}_t.jpg", "full": f"/reviews/p/{pid}.jpg"}


def process_image(data):
    """Raw upload bytes -> (full JPEG bytes, thumbnail JPEG bytes). Refuses anything that is not a JPEG / PNG / WEBP (by
    content, never the name), or larger than the pixel cap (checked from the header, before decoding). The output carries no
    metadata at all (no EXIF, no GPS, no ICC). One decode at a time."""
    import image_codec as codec

    if not _DECODE.acquire(timeout=20):
        raise Refused(503, "Photo uploads are busy - try again in a moment.")
    try:
        fmt = codec.identify(data)
        if fmt not in FORMATS:
            raise Refused(415, "That file isn't a photo we can use - send a JPG, PNG or WEBP.")
        if fmt == "PNG":
            from img_cache import MAX_PNG_TEXT_BYTES, _png_text_bytes
            if _png_text_bytes(data) > MAX_PNG_TEXT_BYTES:
                raise Refused(413, "This photo contains too much metadata. Try a smaller copy.")
            # Reject an oversized IHDR even if the rest of the file is incomplete.
            if (data[12:16] == b"IHDR" and
                    int.from_bytes(data[16:20], "big") * int.from_bytes(data[20:24], "big") > MAX_PIXELS_OTHER):
                raise Refused(413, "That photo is too large - pick a smaller one.")
        img = codec.header(data, fmt)
        w, h = img.width, img.height
        if w < 1 or h < 1 or w * h > (MAX_PIXELS if fmt == "JPEG" else MAX_PIXELS_OTHER):
            raise Refused(413, "That photo is too large - pick a smaller one.")
        if fmt == "JPEG":
            img = codec.jpeg_draft(data, img, FULL_PX)
        out = img.colourspace("srgb")
        if out.hasalpha():
            out = out.flatten(background=[12, 16, 22])
        # Scaling is sequential. Rotations need random access, so keep a
        # single reduced copy before orienting, never a full-size upload.
        out = codec.fit(out, FULL_PX).copy_memory().autorot()
        options = {"Q": QUALITY, "optimize_coding": True, "keep": "none"}
        full = out.jpegsave_buffer(interlace=True, **options)
        thumb = codec.fit(out, THUMB_PX).jpegsave_buffer(**options)
        return full, thumb
    except (codec.vips.Error, TypeError, ValueError, OverflowError) as e:
        raise Refused(415, "That photo couldn't be read - try another one.") from e
    finally:
        _DECODE.release()


def storage_ok():
    """False when review photos already use PHOTOS_CAP_BYTES or the data disk has under MIN_FREE_BYTES free."""
    used = 0
    con = _connect()
    if con is not None:
        try:
            used = con.execute("SELECT COALESCE(SUM(bytes),0) FROM photos").fetchone()[0]
        finally:
            con.close()
    return used < PHOTOS_CAP_BYTES and _disk_room()


def _disk_room():
    """Reports respect the same free-space reserve as uploads, independently of the photo-only quota."""
    try:
        d = data_dir()
        d.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(str(d)).free >= MIN_FREE_BYTES
    except OSError:
        return False


def _write_file(path, data):
    tmp = path.with_suffix(f".tmp{threading.get_ident()}")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _unlink_photo(pid):
    for f in _photo_files(pid):
        try:
            f.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def save_photo(user_id, data):
    """Re-encode + store one upload for this member -> photo dict (id + urls)."""
    full, thumb = process_image(data)
    pid = hashlib.sha256(user_id.encode("utf-8") + b"\0" + full).hexdigest()[:32]
    d = photo_dir()
    d.mkdir(parents=True, exist_ok=True)
    f_full, f_thumb = _photo_files(pid)
    with _WRITE:
        con = _connect(create=True)
        try:
            with con:
                con.execute("BEGIN IMMEDIATE")
                _require_publisher(con, user_id)
                _write_file(f_full, full)
                _write_file(f_thumb, thumb)
                con.execute("INSERT OR IGNORE INTO photos(id,user_id,bytes,created_at) VALUES(?,?,?,?)",
                            (pid, user_id, len(full) + len(thumb), _now()))
        finally:
            con.close()
        _bump()
    return photo_urls(pid)


def sweep_orphans(force=False):
    """Photos uploaded but never attached to the uploader's review within ORPHAN_S are removed (at most once an hour)."""
    if not force and time.time() - _SWEEP["at"] < 3600:
        return 0
    _SWEEP["at"] = time.time()
    con = _connect()
    if con is None:
        return 0
    gone = []
    with _WRITE:
        try:
            attached = set()
            for r in con.execute("SELECT photos FROM reviews"):
                attached.update(_photo_list(r["photos"]))
            for r in con.execute("SELECT id FROM photos WHERE created_at < ?", (_now() - ORPHAN_S,)):
                if r["id"] not in attached:
                    gone.append(r["id"])
            with con:
                con.executemany("DELETE FROM photos WHERE id=?", [(g,) for g in gone])
        finally:
            con.close()
        for g in gone:
            _unlink_photo(g)
        if gone:
            _bump()
    return len(gone)


def _photo_list(raw):
    try:
        v = json.loads(raw or "[]")
        return [p for p in v if isinstance(p, str) and ID_RE.match(p)] if isinstance(v, list) else []
    except ValueError:
        return []


def _held(con):
    """Ids of the reported photos that wait for the owner."""
    return {r["photo"] for r in con.execute("SELECT photo FROM photo_checks WHERE state='held'")}


def blocked_photos():
    """Photo ids of hidden reviews and of reported photos the owner has not looked at (never served). Recomputed once per write generation."""
    now = (GEN[0], str(db_path()))                          # taken before the read: a report that lands during it makes this copy old at once
    gen, ids = _BLOCKED[0]
    if gen == now:
        return ids
    ids = set()
    con = _connect()
    if con is not None:
        try:
            for r in con.execute("SELECT photos FROM reviews WHERE hidden=1"):
                ids.update(_photo_list(r["photos"]))
            ids |= _held(con)
        finally:
            con.close()
    _BLOCKED[0] = (now, frozenset(ids))
    return _BLOCKED[0][1] if _BLOCKED[0][0] == now else frozenset(ids)


def photo_bytes(pid, thumb, owner=False):
    """The stored JPEG for a photo id, or None (unknown, removed, on a hidden review, or reported and waiting). owner: that one sees them all."""
    if not ID_RE.match(pid or "") or not owner and pid in blocked_photos():
        return None
    f = _photo_files(pid)[1 if thumb else 0]
    try:
        return f.read_bytes()
    except OSError:
        return None


# ---------------------------------------------------------------- reviews
_WITH_KEY = "SELECT reviews.*, k.report_id FROM reviews JOIN review_keys k ON k.review_id=reviews.id"


def _public(r, held=frozenset(), mark=False):
    """held: _held(). Such a photo is left out, or (mark: the author and the owner) kept in the list and marked."""
    edited = r["updated_at"] if r["updated_at"] and r["updated_at"] > r["created_at"] else None
    out = {"id": r["id"], "report_id": r["report_id"], "name": r["display_name"], "stars": r["stars"],
           "title": r["title"] or "", "body": r["body"],
           "photos": [{**photo_urls(p), "held": True} if p in held else photo_urls(p) for p in _photo_list(r["photos"]) if mark or p not in held],
           "created": _iso(r["created_at"]),
           "edited": _iso(edited), "verified": True,
           "reply": {"name": OWNER_NAME, "text": r["owner_reply"], "at": _iso(r["owner_reply_at"])} if r["owner_reply"] else None}
    return out


def summary(con=None):
    """{count, average, breakdown {'5'..'1'}} over EVERY published review."""
    own = con is None
    con = con or _connect()
    br = {str(s): 0 for s in (5, 4, 3, 2, 1)}
    if con is None:
        return {"count": 0, "average": None, "breakdown": br}
    try:
        for r in con.execute("SELECT stars, COUNT(*) n FROM reviews WHERE hidden=0 GROUP BY stars"):
            br[str(r["stars"])] = r["n"]
    finally:
        if own:
            con.close()
    n = sum(br.values())
    avg = round(sum(int(k) * v for k, v in br.items()) / n, 1) if n else None
    return {"count": n, "average": avg, "breakdown": br}


def public_page(sort="new", page=0):
    con = _connect()
    if con is None:
        return {"summary": summary(None), "reviews": [], "sort": sort, "page": page, "more": False}
    try:
        s = summary(con)
        rows = con.execute(f"{_WITH_KEY} WHERE hidden=0 ORDER BY {SORTS[sort]} LIMIT ? OFFSET ?",
                           (PAGE_SIZE + 1, page * PAGE_SIZE)).fetchall()
        held = _held(con)
    finally:
        con.close()
    return {"summary": s, "reviews": [_public(r, held) for r in rows[:PAGE_SIZE]], "sort": sort, "page": page,
            "more": len(rows) > PAGE_SIZE}


def public_by_ids(ids):
    """The published reviews with these ids, each as public_page gives it (a hidden or removed one is simply not there); None when
    there is no store to read. For the ad landing page's fixed quotes (start_v2.QUOTES), which may be older than the newest page."""
    ids = sorted({int(i) for i in ids})[:PAGE_SIZE]
    con = _connect()
    if con is None:
        return None
    try:
        rows = con.execute(f"{_WITH_KEY} WHERE hidden=0 AND reviews.id IN ({','.join('?' * len(ids))}) ORDER BY reviews.id", ids).fetchall()
        held = _held(con)
    finally:
        con.close()
    return [_public(r, held) for r in rows]


def own_review(user_id):
    con = _connect()
    if con is None:
        return None
    try:
        r = con.execute(_WITH_KEY + " WHERE user_id=?", (user_id,)).fetchone()
        held = _held(con) if r else ()
    finally:
        con.close()
    if not r:
        return None
    out = _public(r, held, mark=True)                       # a held photo stays in their form: what is not sent back is deleted (upsert)
    out["name_style"] = r["name_style"]
    out["hidden"] = bool(r["hidden"])
    if r["hidden"]:
        out["hidden_reason"] = HIDE_REASONS.get(r["hidden_reason"], "")
    return out


def own_photo_ids(con, user_id):
    return {r["id"] for r in con.execute("SELECT id FROM photos WHERE user_id=?", (user_id,))}


def validate(d):
    """The member's JSON -> cleaned fields, or Refused(400)."""
    if not isinstance(d, dict):
        raise Refused(400, "Bad request.")
    stars = d.get("stars")
    if isinstance(stars, bool) or not isinstance(stars, int) or stars not in STARS:
        raise Refused(400, "Pick 1 to 5 stars.")
    title = d.get("title") or ""
    body = d.get("body")
    if not isinstance(title, str) or not isinstance(body, str):
        raise Refused(400, "Bad request.")
    title = clean_line(title, 10_000)
    if len(title) > TITLE_MAX:
        raise Refused(400, f"Keep the title to {TITLE_MAX} characters.")
    body = clean_body(body)
    if len(body) < BODY_MIN:
        raise Refused(400, f"Write at least {BODY_MIN} characters.")
    if len(body) > BODY_MAX:
        raise Refused(400, f"Keep the review to {BODY_MAX} characters.")
    style = d.get("name_style") or "short"
    if style not in ("short", "full"):
        raise Refused(400, "Bad request.")
    photos = d.get("photos") or []
    if not isinstance(photos, list) or len(photos) > MAX_PHOTOS or not all(isinstance(p, str) and ID_RE.match(p) for p in photos):
        raise Refused(400, f"Up to {MAX_PHOTOS} photos.")
    if len(set(photos)) != len(photos):
        raise Refused(400, "The same photo is attached twice.")
    if post_filter.on():                                    # nothing is stored yet, and the page keeps what was typed
        for where, text in (("title", title), ("review", body)):
            kind = post_filter.find(text)
            if kind:
                raise Refused(400, post_filter.refusal(kind, where))
    return {"stars": stars, "title": title, "body": body, "name_style": style, "photos": photos}


def upsert(user_id, whop_name, d):
    """Create or update the member's one review. -> (own review dict, created: bool)."""
    f = validate(d)
    display = names(whop_name)[f["name_style"]]
    now = _now()
    with _WRITE:
        con = _connect(create=True)
        try:
            con.execute("BEGIN IMMEDIATE")
            _require_publisher(con, user_id)
            mine = own_photo_ids(con, user_id)
            if any(p not in mine or not _photo_files(p)[0].exists() for p in f["photos"]):
                raise Refused(400, "A photo is missing - add it again.")
            old = con.execute("SELECT id, photos, stars, title, body, name_style FROM reviews WHERE user_id=?", (user_id,)).fetchone()
            with con:
                if old is None:
                    con.execute("INSERT INTO reviews(user_id,display_name,name_style,stars,title,body,photos,created_at,updated_at)"
                                " VALUES(?,?,?,?,?,?,?,?,?)", (user_id, display, f["name_style"], f["stars"], f["title"], f["body"],
                                                                json.dumps(f["photos"]), now, now))
                else:
                    same = (old["stars"], old["title"], old["body"], old["name_style"], _photo_list(old["photos"])) == \
                           (f["stars"], f["title"], f["body"], f["name_style"], f["photos"])
                    con.execute("UPDATE reviews SET display_name=?, name_style=?, stars=?, title=?, body=?, photos=?,"
                                " updated_at=CASE WHEN ? THEN updated_at ELSE ? END WHERE user_id=?",
                                (display, f["name_style"], f["stars"], f["title"], f["body"], json.dumps(f["photos"]),
                                 1 if same else 0, now, user_id))
                    dropped = [p for p in _photo_list(old["photos"]) if p not in f["photos"]]
                    con.executemany("DELETE FROM photos WHERE id=? AND user_id=?", [(p, user_id) for p in dropped])
                    for p in dropped:
                        _unlink_photo(p)
        finally:
            con.close()
        _bump()
    return own_review(user_id), old is None


def delete_own(user_id):
    """The member deletes their review (and its photos). -> True if there was one."""
    with _WRITE:
        con = _connect()
        if con is None:
            return False
        try:
            r = con.execute("SELECT photos FROM reviews WHERE user_id=?", (user_id,)).fetchone()
            if not r:
                return False
            pics = _photo_list(r["photos"])
            with con:
                con.execute("DELETE FROM reviews WHERE user_id=?", (user_id,))
                con.executemany("DELETE FROM photos WHERE id=? AND user_id=?", [(p, user_id) for p in pics])
        finally:
            con.close()
        for p in pics:
            _unlink_photo(p)
        _bump()
    return True


def delete_own_photo(user_id, pid):
    """The member removes one of their own photos (attached or not). -> True if it was theirs."""
    if not ID_RE.match(pid or ""):
        return False
    with _WRITE:
        con = _connect()
        if con is None:
            return False
        try:
            if not con.execute("SELECT 1 FROM photos WHERE id=? AND user_id=?", (pid, user_id)).fetchone():
                return False
            r = con.execute("SELECT photos FROM reviews WHERE user_id=?", (user_id,)).fetchone()
            with con:
                con.execute("DELETE FROM photos WHERE id=? AND user_id=?", (pid, user_id))
                if r and pid in _photo_list(r["photos"]):
                    con.execute("UPDATE reviews SET photos=? WHERE user_id=?",
                                (json.dumps([p for p in _photo_list(r["photos"]) if p != pid]), user_id))
        finally:
            con.close()
        _unlink_photo(pid)
        _bump()
    return True


# ---------------------------------------------------------------- reporting and publishing limits
def _member_tag(scope, user_id):
    """A private deduplication key. A reporter has a different key on every review."""
    return hashlib.sha256((scope + "\0" + user_id).encode("utf-8")).digest()


def _is_blocked(con, user_id):
    return con.execute("SELECT 1 FROM review_blocks WHERE author=?", (_member_tag("publisher", user_id),)).fetchone() is not None


def publishing_blocked(user_id):
    con = _connect()
    if con is None:
        return False
    try:
        return _is_blocked(con, user_id)
    finally:
        con.close()


def _require_publisher(con, user_id):
    # Check again under the write transaction. The moderator can act while an upload is being decoded.
    if _is_blocked(con, user_id):
        raise Refused(403, "Publishing is suspended for this account.")


def report_review(user_id, d, tester=False, paying=True):
    """Accept a reason, and the photo when one was reported. No free text or reporter details. The text and the rating stay on the page. The
    photo named (or every photo of the review, when none was named: the button there says "review or photo") is held for the owner, unless
    the owner has looked at it before. tester: a purchase of Apple's test store. Recorded and marked, holds nothing. paying False (signed in
    without a plan): recorded, holds nothing, or one free account could empty the page of its photos.
    "held" in the answer: the photos of this report that are off the page now."""
    if not isinstance(d, dict) or not {"report_id", "reason"} <= set(d) <= {"report_id", "reason", "photo"}:
        raise Refused(400, "Choose a review and a reason.")
    key, reason, photo = d["report_id"], d["reason"], d.get("photo")
    if (not isinstance(key, str) or not ID_RE.fullmatch(key)
            or not isinstance(reason, str) or reason not in HIDE_REASONS
            or "photo" in d and not (isinstance(photo, str) and ID_RE.fullmatch(photo))):
        raise Refused(400, "Choose a review and a reason.")
    reporter, fresh = _member_tag(key, user_id), []
    with _WRITE:
        con = _connect()
        if con is None:
            raise Refused(404, "Review unavailable.")
        try:
            with con:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute("SELECT r.id, r.user_id, r.photos, r.stars, k.revision FROM review_keys k JOIN reviews r ON r.id=k.review_id"
                                  " WHERE k.report_id=? AND r.hidden=0", (key,)).fetchone()
                if not row:
                    raise Refused(404, "Review unavailable.")
                if row["user_id"] == user_id:
                    raise Refused(400, "You can remove your own review instead.")
                rid, pics = row["id"], _photo_list(row["photos"])
                if photo and photo not in pics:
                    raise Refused(404, "Review unavailable.")
                pics = [photo] if photo else pics
                fresh = []
                for p in pics if paying and not tester else ():
                    if con.execute("SELECT 1 FROM photo_checks WHERE photo=?", (p,)).fetchone() or not rate_ok("hold", user_id, HOLDS_PER_DAY, 86400):
                        continue
                    if con.execute("INSERT OR IGNORE INTO photo_checks(photo,state,at,author) VALUES(?,'held',?,?)",
                                   (p, _now(), _member_tag("photo", row["user_id"]))).rowcount:
                        fresh.append(p)
                        con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (_now(), rid, "photo_held", reason, p[:8], row["stars"]))
                held = _held(con) if pics else ()
                out = {"ok": True, "duplicate": False}
                if any(p in held for p in pics):
                    out["held"] = [p for p in pics if p in held]
                previous = con.execute("SELECT revision, resolved_at FROM review_reports WHERE review_id=? AND reporter=?",
                                       (rid, reporter)).fetchone()
                # Repeated taps cannot raise the count or reopen a resolved report on unchanged content.
                if previous and (previous["resolved_at"] is None or previous["revision"] == row["revision"]):
                    return {**out, "duplicate": not fresh}
                count = con.execute("SELECT COUNT(*) FROM review_reports WHERE review_id=? AND tester=? AND resolved_at IS NULL",
                                    (rid, int(tester))).fetchone()[0]
                if count >= MAX_PENDING_PER_REVIEW:
                    if fresh:                               # enough reports to read, and the photo comes off all the same
                        return out
                    raise Refused(429, "This review is already awaiting moderation.")
                con.execute("INSERT INTO review_reports(review_id,reporter,reason,reported_at,revision,tester) VALUES(?,?,?,?,?,?)"
                            " ON CONFLICT(review_id,reporter) DO UPDATE SET reason=excluded.reason,"
                            " reported_at=excluded.reported_at, revision=excluded.revision, resolved_at=NULL",
                            (rid, reporter, reason, _now(), row["revision"], int(tester)))
                return out
        finally:
            con.close()
            if fresh:                                       # the page without the photo, at once. Any other report leaves every public copy as it is
                _bump()


# ---------------------------------------------------------------- owner tools
def waiting_reports():
    """(reviews on the page with a report the owner has not looked at, when the oldest of those reports came or None), for the site's own
    watch. Two numbers: no text, no name, no reason. Read only: it neither makes nor changes a database. A hidden review was looked at."""
    p = db_path()
    if not p.exists():
        return 0, None
    con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        n, oldest = con.execute("SELECT COUNT(DISTINCT w.review_id), MIN(w.reported_at) FROM review_reports w JOIN reviews r ON r.id=w.review_id"
                                " WHERE w.resolved_at IS NULL AND r.hidden=0").fetchone()
        return n, oldest
    finally:
        con.close()


def admin_list():
    con = _connect()
    if con is None:
        return {"summary": summary(None), "reviews": [], "log": [], "blocked": [], "reasons": HIDE_REASONS}
    try:
        con.execute("BEGIN")
        rows = con.execute(_WITH_KEY + " ORDER BY created_at DESC, id DESC").fetchall()
        log = con.execute("SELECT * FROM mod_log ORDER BY ts DESC, rowid DESC LIMIT 200").fetchall()
        blocked = {b["review_id"]: {"id": b["review_id"], "reason": b["reason"], "at": _iso(b["blocked_at"])}
                   for b in con.execute("SELECT review_id,reason,blocked_at FROM review_blocks ORDER BY blocked_at DESC")}
        reports = {}
        held = _held(con)
        for item in con.execute("SELECT review_id, reason, COUNT(*) n, SUM(tester) testers, MAX(reported_at) latest FROM review_reports"
                                " WHERE resolved_at IS NULL GROUP BY review_id, reason ORDER BY latest DESC, reason"):
            reports.setdefault(item["review_id"], []).append(
                {"reason": item["reason"], "count": item["n"], "last_at": _iso(item["latest"]),
                 **({"testers": item["testers"]} if item["testers"] else {})})
        s = summary(con)
    finally:
        con.close()
    out = []
    for r in rows:
        x = _public(r, held, mark=True)
        # What the word check would refuse today, also in reviews from before it. Only shown here: nothing stored is touched.
        found = [f"{where}: {kind}" for where, text in (("name", r["display_name"]), ("title", r["title"]), ("review", r["body"]))
                 for kind in (post_filter.find(text),) if kind]
        if found:
            x["filter"] = found
        x.update(blocked=r["id"] in blocked, reports=reports.get(r["id"], []),
                 hidden=bool(r["hidden"]), hidden_reason=r["hidden_reason"], hidden_note=r["hidden_note"],
                 hidden_at=_iso(r["hidden_at"]), name_style=r["name_style"])
        out.append(x)
    return {"summary": s, "reviews": out, "reasons": HIDE_REASONS, "blocked": list(blocked.values()),
            "log": [{"at": _iso(l["ts"]), "review": l["review_id"], "action": l["action"], "reason": l["reason"],
                     "note": l["note"], "stars": l["stars"]} for l in log]}


def admin_action(d):
    """Owner moderation. Blocking publication and changing the visibility of an existing review are separate actions."""
    if not isinstance(d, dict):
        raise Refused(400, "Bad request.")
    action, rid = d.get("action"), d.get("id")
    if isinstance(rid, bool) or not isinstance(rid, int) or not 0 < rid < 2**63:
        raise Refused(400, "Bad review id.")
    now = _now()
    with _WRITE:
        con = _connect()
        if con is None:
            raise Refused(404, "No such review.")
        try:
            con.execute("BEGIN IMMEDIATE")
            r = con.execute("SELECT * FROM reviews WHERE id=?", (rid,)).fetchone()
            if not r and action != "unblock":
                raise Refused(404, "No such review.")
            gone = []
            with con:
                if action == "unblock":
                    # A block survives deletion of the original review, and can still be reversed from the owner's list.
                    if not con.execute("DELETE FROM review_blocks WHERE review_id=?", (rid,)).rowcount:
                        raise Refused(404, "No active suspension.")
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, action, None, None, r["stars"] if r else None))
                elif action == "block":
                    reason = d.get("reason")
                    if not isinstance(reason, str) or reason not in HIDE_REASONS:
                        raise Refused(400, "Choose a reason: spam, slurs/abuse or personal info.")
                    author = _member_tag("publisher", r["user_id"])
                    if not con.execute("INSERT OR IGNORE INTO review_blocks VALUES(?,?,?,?)", (rid, author, reason, now)).rowcount:
                        raise Refused(409, "Publishing is already suspended.")
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, action, reason, None, r["stars"]))
                elif action == "resolve_reports":
                    n = con.execute("UPDATE review_reports SET resolved_at=? WHERE review_id=? AND resolved_at IS NULL",
                                    (now, rid)).rowcount
                    if n:
                        con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, action, None, str(n), r["stars"]))
                elif action == "reply":
                    text = clean_body(d.get("text") if isinstance(d.get("text"), str) else "")
                    if len(text) > REPLY_MAX:
                        raise Refused(400, f"Keep the reply to {REPLY_MAX} characters.")
                    con.execute("UPDATE reviews SET owner_reply=?, owner_reply_at=? WHERE id=?",
                                (text or None, now if text else None, rid))
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, "reply" if text else "reply_removed", None, None, r["stars"]))
                elif action == "hide":
                    reason = d.get("reason")
                    if reason not in HIDE_REASONS:
                        raise Refused(400, "Choose a reason: spam, slurs/abuse or personal info.")
                    note = clean_line(d.get("note") if isinstance(d.get("note"), str) else "", NOTE_MAX)
                    con.execute("UPDATE reviews SET hidden=1, hidden_reason=?, hidden_note=?, hidden_at=? WHERE id=?",
                                (reason, note, now, rid))
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, "hide", reason, note, r["stars"]))
                elif action == "unhide":
                    con.execute("UPDATE reviews SET hidden=0, hidden_reason=NULL, hidden_note=NULL, hidden_at=NULL WHERE id=?", (rid,))
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, "unhide", None, None, r["stars"]))
                elif action == "show_photo":                # looked at: back on the page, and later reports no longer hide it
                    pid = d.get("photo")
                    if not isinstance(pid, str) or pid not in _photo_list(r["photos"]) or not con.execute(
                            "UPDATE photo_checks SET state='ok', at=? WHERE photo=? AND state='held'", (now, pid)).rowcount:
                        raise Refused(404, "No such photo waiting on this review.")
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, "show_photo", None, pid[:8], r["stars"]))
                elif action == "remove_photo":
                    pid = d.get("photo")
                    pics = _photo_list(r["photos"])
                    if not isinstance(pid, str) or pid not in pics:
                        raise Refused(404, "No such photo on this review.")
                    reason = d.get("reason") if d.get("reason") in HIDE_REASONS else None
                    con.execute("UPDATE reviews SET photos=? WHERE id=?", (json.dumps([p for p in pics if p != pid]), rid))
                    con.execute("DELETE FROM photos WHERE id=?", (pid,))
                    con.execute("INSERT INTO mod_log VALUES(?,?,?,?,?,?)", (now, rid, "remove_photo", reason, pid[:8], r["stars"]))
                    gone.append(pid)
                else:
                    raise Refused(400, "Unknown action.")
        finally:
            con.close()
        for p in gone:
            _unlink_photo(p)
        if action not in ("block", "unblock", "resolve_reports"):
            _bump()
    return {"ok": True}


# ---------------------------------------------------------------- rate limits
def rate_ok(kind, user_id, limit, window=3600):
    now = time.time()
    k = (kind, user_id)
    with _RATE_LOCK:
        if len(_RATE) > 50000:
            _RATE.clear()
        hits = [t for t in _RATE.get(k, []) if now - t < window]
        if len(hits) >= limit:
            _RATE[k] = hits
            return False
        hits.append(now)
        _RATE[k] = hits
        return True


# ---------------------------------------------------------------- HTTP (called from server.Handler)
def same_origin(h):
    """CSRF defence for member writes (the session cookie is SameSite=Lax): Origin, else Referer, must name this host.
    Neither header -> refused."""
    hosts = {x.strip().lower() for x in (h.headers.get("Host"), h.headers.get("X-Forwarded-Host")) if x}
    try:
        import whop_auth
        pub = urlparse(whop_auth.public_url()).netloc.lower()
        if pub:
            hosts.add(pub)
    except Exception:
        pass
    for hdr in ("Origin", "Referer"):
        v = h.headers.get(hdr)
        if v:
            return urlparse(v).netloc.lower() in hosts
    return False


def _writer(h):
    """(user_id, whop name) of a signed-in PAID member, else None. allowed() alone is not enough: the load-test header and a
    local run with sign-in off pass it with no member to write as."""
    if not h.allowed():
        return None
    sess = h.member() or {}
    return (sess["user"], sess.get("name") or "") if sess.get("user") and sess.get("ok") and not sess.get("reviewer") else None


def _test_purchase(h):
    """Somebody who came in with a purchase in Apple's test store (apple_purchase, SCOUT_APPLE_TESTERS) reads, reports and hides reviews like
    everybody, and writes none: what is posted here says "Paying member"."""
    return bool((h.member() or {}).get("tester"))


def _refuse(h, status, body):
    """Answer without reading the request body: the connection is closed so the unread bytes never reach the next request."""
    h.close_connection = True
    return h.send(status, body, headers={"Connection": "close"})


def _members_only(h):
    import plans
    import whop_auth
    return _refuse(h, 401, {"error": "members_only", "signed_in": bool(h.member()), "upgrade": whop_auth.upgrade_url(),
                            "join": plans.join_url(), "join_pay": plans.pay_url(plans.FEATURED)})


def cached_summary(srv):
    """(key, status, body) of the shared summary answer (/api/reviews/summary): built at most once per 5 min per write
    generation (single flight), so the landing page can read it on every visit without touching SQLite."""
    key = ("reviews_summary", GEN[0], str(db_path()))
    st, body = srv.shared(key, lambda: (200, json.dumps({"summary": summary()}).encode()), ttl=300)
    return key, st, body


def handles_get(path):
    return path in ("/reviews", "/reviews.js", "/api/reviews", "/api/reviews/me", "/api/reviews/summary",
                    "/admin/reviews", "/admin/reviews.json", "/admin/reviews/photo") or path.startswith("/reviews/p/")


def handle_get(h, srv, path, q):
    if path in ("/admin/reviews", "/admin/reviews.json", "/admin/reviews/photo"):
        if path == "/admin/reviews":
            if not h.authed(q.get("token")):                 # the owner's link (?token=) or the header
                return h.send(403, b"Forbidden", "text/plain")
            return h.send(200, srv.web_file("reviews-admin.html"), "text/html; charset=utf-8")
        if not h.authed(None):                              # scripts: the X-Admin-Token header only, never a URL token
            return h.send(403, {"error": "forbidden"})
        if path == "/admin/reviews/photo":                  # the owner looks at a photo nobody else is served
            data = photo_bytes(q.get("id") or "", q.get("size") != "full", owner=True)
            return h.send(200, data, "image/jpeg", {"Cache-Control": "no-store"}) if data else h.send(404, {"error": "not found"})
        return h.send(200, admin_list())
    if not page_on():
        return h.send(404, {"error": "not found"})
    if path in ("/reviews", "/reviews.js"):
        name, ctype = ("reviews.html", "text/html; charset=utf-8") if path == "/reviews" else ("reviews.js", "text/javascript; charset=utf-8")
        if path == "/reviews" and _seo_on():            # seo-1210 (SCOUT_SEO): the page names its canonical address; off = main's bytes
            import seo
            body = _pixel(seo.reviews_page(srv.web_file(name)))
            return h.send_shared(("reviews_asset", name, "seo", seo.base(), len(body)), 200, body, ctype, keep=600)
        body = _pixel(srv.web_file(name)) if path == "/reviews" else srv.web_file(name)
        return h.send_shared(("reviews_asset", name, len(body)), 200, body, ctype, keep=600)
    if path.startswith("/reviews/p/"):
        m = PHOTO_RE.match(path)
        data = photo_bytes(m.group(1), bool(m.group(2))) if m else None
        if data is None:
            return h.send(404, {"error": "not found"})
        # Check moderation above even on a conditional request. A hidden photo
        # must never get a 304 that makes a stored copy reusable.
        etag = '"' + hashlib.sha256(data).hexdigest() + '"'
        headers = {"Cache-Control": "private, no-cache, must-revalidate", "ETag": etag}
        if h.headers.get("If-None-Match") == etag:
            return h.send(304, b"", "image/jpeg", headers)
        return h.send(200, data, "image/jpeg", headers)
    if path == "/api/reviews/me":
        return h.send(200, me(h))
    if path == "/api/reviews/summary":
        key, st, body = cached_summary(srv)
        return h.send_shared(key, st, body, keep=300)
    sort = q.get("sort") or "new"
    try:
        page = int(q.get("page") or 0)
    except ValueError:
        page = -1
    if sort not in SORTS or not 0 <= page <= MAX_PAGE:
        return h.send(400, {"error": "bad sort or page"})
    key = ("reviews_page", GEN[0], str(db_path()), sort, page)
    st, body = srv.shared(key, lambda: (200, json.dumps(public_page(sort, page)).encode()), ttl=300)
    return h.send_shared(key, st, body, keep=300)


def demo_page(h, srv, path):
    """Verified demo only. Never touch a review, name, membership plan, pixel or shared page cache."""
    headers = {"Cache-Control": "private, no-store", "Vary": "Cookie"}
    if not page_on():
        return h.send(404, {"error": "not found"}, headers=headers)
    if path == "/api/reviews/me":
        return h.send(200, {"private_preview": True, "signed_in": True, "member": True,
                            "write_on": False, "can_write": False, "can_delete": False, "report_on": False,
                            "photos_on": False, "body_min": BODY_MIN, "body_max": BODY_MAX,
                            "title_max": TITLE_MAX, "review": None}, headers=headers)
    page = srv.web_file("reviews.html").replace(b"<body>", b"<body data-private-review>", 1)
    return h.send(200, page, "text/html; charset=utf-8", headers)


def me(h):
    """The signed-in visitor's own state (never cached across visitors)."""
    import plans
    import whop_auth
    sess = h.member() if whop_auth.enabled() else None
    w = _writer(h)
    user = (sess or {}).get("user")
    mine = own_review(user) if user else None
    blocked = bool(user) and publishing_blocked(user)
    writable = write_on() and not _test_purchase(h)
    out = {"signed_in": bool(user), "member": bool(w), "write_on": writable, "report_on": write_on(), "photos_on": photos_on(),
           "can_write": bool(w) and writable and not blocked, "can_delete": writable and mine is not None,
           "publishing_blocked": blocked, "max_photos": MAX_PHOTOS, "body_min": BODY_MIN, "body_max": BODY_MAX,
           "title_max": TITLE_MAX, "sign_in": "/auth/login?next=reviews", "join": plans.join_url(), "join_pay": plans.pay_url(plans.FEATURED), "review": mine}
    if whop_auth.delete_on():          # delacct-1224: the page then leads to "Delete account" instead of support
        out["delete_account"] = True
    if sess and not w:                 # a signed-in visitor without access: the plan options under Join (plans.py, no Whop call)
        out["plans"] = plans.public_list()
    if w:
        out["names"] = names(w[1])
    return out


def handles_post(path):
    return path in ("/api/reviews", "/api/reviews/delete", "/api/reviews/photo", "/api/reviews/photo/delete",
                    "/api/reviews/report", "/admin/reviews/action")


def _read_json(h, n):
    if n > JSON_MAX:
        return None, _refuse(h, 413, {"error": f"body over {JSON_MAX} bytes"})
    if not (h.headers.get("Content-Type") or "").lower().startswith("application/json"):
        return None, _refuse(h, 415, {"error": "send JSON"})
    raw = h.rfile.read(n) if n > 0 else b""
    try:
        return json.loads(raw.decode("utf-8") or "{}", parse_constant=_no_constant), None
    except (ValueError, UnicodeDecodeError):
        return None, h.send(400, {"error": "bad JSON"})


def _no_constant(_):
    raise ValueError("NaN / Infinity")


def handle_post(h, srv, path, n):
    """Every refusal here answers before reading the body (and closes the connection)."""
    if path == "/admin/reviews/action":
        if not h.authed(None):                              # header token only
            return _refuse(h, 403, {"error": "forbidden"})
        d, sent = _read_json(h, n)
        if sent is not None:
            return sent
        try:
            return h.send(200, admin_action(d))
        except Refused as e:
            return h.send(e.status, {"error": e.msg})
    if not page_on():
        return _refuse(h, 404, {"error": "not found"})
    if (h.member() or {}).get("reviewer"):
        return _refuse(h, 403, {"error": "demo_restricted"})
    tester = _test_purchase(h)
    if not write_on() or tester and path != "/api/reviews/report":
        return _refuse(h, 403, {"error": "reviews_closed", "message": "Reviews are closed for new posts right now."})
    w = _writer(h)
    user = (h.member() or {}).get("user")
    # A session identifies the reporter or the author removing their own review. Other changes still require a paid member.
    if not user or (not w and path not in ("/api/reviews/report", "/api/reviews/delete")):
        return _members_only(h)
    if not same_origin(h):
        return _refuse(h, 403, {"error": "cross_origin"})
    if path == "/api/reviews/report":
        if not rate_ok("report", user, REPORTS_PER_HOUR):
            return _refuse(h, 429, {"error": "rate_limited", "message": "Too many reports. Please try again later."})
        if not _disk_room():
            return _refuse(h, 507, {"error": "storage_full", "message": "Reports are paused. Please try again later."})
        d, sent = _read_json(h, n)
        if sent is not None:
            return sent
        try:
            return h.send(200, report_review(user, d, tester, paying=w is not None))
        except Refused as e:
            return h.send(e.status, {"error": e.msg})
    if path == "/api/reviews/delete":
        if not w and not own_review(user):
            return _members_only(h)
    elif publishing_blocked(user):
        return _refuse(h, 403, {"error": "publishing_blocked", "message": "Publishing is suspended for this account."})
    if path == "/api/reviews/photo":
        return _upload(h, user, n)
    if not rate_ok("write", user, WRITES_PER_HOUR):
        return _refuse(h, 429, {"error": "rate_limited", "message": "Too many changes - try again later."})
    d, sent = _read_json(h, n)
    if sent is not None:
        return sent
    try:
        if path == "/api/reviews":
            review, created = upsert(user, w[1], d)
            sweep_orphans()
            return h.send(201 if created else 200, {"ok": True, "review": review})
        if path == "/api/reviews/delete":
            if d != {}:
                raise Refused(400, "Only your own review can be removed.")
            return h.send(200, {"ok": True, "deleted": delete_own(user)})
        if path == "/api/reviews/photo/delete":
            pid = d.get("id") if isinstance(d, dict) else None
            ok = delete_own_photo(user, pid if isinstance(pid, str) else "")
            return h.send(200 if ok else 404, {"ok": ok})
    except Refused as e:
        return h.send(e.status, {"error": e.msg})
    return h.send(404, {"error": "not found"})


def _upload(h, user, n):
    if not photos_on():
        return _refuse(h, 403, {"error": "photos_closed", "message": "Photo uploads are off right now."})
    if n <= 0:
        return _refuse(h, 400, {"error": "empty upload"})
    if n > PHOTO_MAX:
        return _refuse(h, 413, {"error": "too_large", "message": "That photo is too large - pick a smaller one."})
    ctype = (h.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype not in UPLOAD_TYPES:
        return _refuse(h, 415, {"error": "bad_type", "message": "Send a JPG, PNG or WEBP photo."})
    if not storage_ok():
        return _refuse(h, 507, {"error": "storage_full", "message": "Photo uploads are paused right now - post without a photo."})
    if not rate_ok("upload", user, UPLOADS_PER_HOUR):
        return _refuse(h, 429, {"error": "rate_limited", "message": f"Up to {UPLOADS_PER_HOUR} photo uploads an hour - try again later."})
    if not _SLOTS.acquire(blocking=False):
        return _refuse(h, 503, {"error": "busy", "message": "Photo uploads are busy - try again in a moment."})
    try:
        data = h.rfile.read(n)
        if len(data) != n:
            h.close_connection = True
            return h.send(400, {"error": "incomplete upload"})
        try:
            photo = save_photo(user, data)
        except Refused as e:
            return h.send(e.status, {"error": "refused", "message": e.msg})
        finally:
            data = None
        sweep_orphans()
        return h.send(201, {"ok": True, "photo": photo})
    finally:
        _SLOTS.release()
