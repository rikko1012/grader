"""The public pages' recording of the member app and the pictures that go with it: fixed names under /landing/, long public cache, and
byte ranges for the two video files. An iPhone plays a video only from a server that answers "Range: bytes=0-1" with 206 and a
Content-Range; the plain whole-file answer the pictures use would leave it on the still. Used by the home page (home_hero.py);
the ad page serves the same files itself, under its own hashed addresses. No flag, no account, no board read: files from memory (server.web_file)."""
import hashlib
import re

FILES = {                                               # address -> (file under web/, content type)
    # one copy of the recording for both public pages: the ad page's folder (web/start), the same names there
    "/landing/board-first.mp4": ("start/board-first.mp4", "video/mp4"),
    "/landing/board-first.webm": ("start/board-first.webm", "video/webm"),
    "/landing/board-first-poster.webp": ("start/board-first-poster.webp", "image/webp"),
    "/landing/board-first-poster-564.webp": ("start/board-first-poster-564.webp", "image/webp"),        # the same still for two-pixel phones
    # the home page's wide board (home_hero.py): the rows of the same saved board, for one and two pixels per css pixel
    "/landing/home-board-1180.webp": ("landing/home-board-1180.webp", "image/webp"),
    "/landing/home-board-2360.webp": ("landing/home-board-2360.webp", "image/webp"),
}
CACHE = "public, max-age=86400"
_TAGS = {}                                              # path -> (the bytes object, its ETag)


def handles(path):
    return path in FILES


def etag(path, body):
    hit = _TAGS.get(path)
    if not hit or hit[0] is not body:
        hit = _TAGS[path] = (body, '"' + hashlib.sha256(body).hexdigest()[:20] + '"')
    return hit[1]


def span(header, size):
    """(first, last) of one "bytes=" range; None = no usable range, send the whole file; () = a range outside the file (416)."""
    m = re.fullmatch(r"\s*bytes\s*=\s*(\d{0,18})\s*-\s*(\d{0,18})\s*", header or "", re.I)
    if not m or not (m[1] or m[2]):
        return None                                     # absent, malformed or several ranges: the whole file is a correct answer
    if not m[1]:                                        # "-500": the last 500 bytes
        n = int(m[2])
        return (max(0, size - n), size - 1) if n and size else ()
    a, b = int(m[1]), int(m[2]) if m[2] else size - 1
    if m[2] and b < a:
        return None
    return (a, min(b, size - 1)) if a < size else ()


def handle_get(h, srv, path):
    name, ctype = FILES[path]
    body = srv.web_file(name)
    tag = etag(path, body)
    head = {"Cache-Control": CACHE, "ETag": tag, "Accept-Ranges": "bytes"}
    if tag in [x.strip() for x in (h.headers.get("If-None-Match") or "").split(",")]:
        return h.send(304, b"", ctype, head)
    rng = None
    if ctype.startswith("video/") and h.headers.get("If-Range") in (None, tag):
        rng = span(h.headers.get("Range"), len(body))
    if rng is None:
        return h.send(200, body, ctype, head)
    if rng == ():
        return h.send(416, b"", ctype, {**head, "Content-Range": f"bytes */{len(body)}"})
    a, b = rng
    return h.send(206, body[a:b + 1], ctype, {**head, "Content-Range": f"bytes {a}-{b}/{len(body)}"})
