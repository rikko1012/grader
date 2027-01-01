"""speed-1222 (SCOUT_ASSET_VERSIONS, default on; "0" = the pages and headers as before): a member page names its own scripts and styles by
content (?v=<hash of the bytes>), so a returning open reads them from the browser's cache instead of asking about each one again.

  - Only a request whose v is the hash of the bytes being sent is marked long-lived. Any other v, or none (an old page, a browser
    without import maps, a script asking by the plain name), gets exactly the answer of before with its ETag.
  - The page itself stays no-cache: a deploy, a rollback or a switch changes a file's hash, so the next open asks for the new name.
  - The hub's modules import each other by their plain names. One import map gives each a single versioned address, so a module is
    never loaded twice under two names.
  - Fonts and pictures keep their plain names (the style sheets name them); server._v3_route gives those a week.
Nothing is written into the files on disk, and the hash is made once per file object."""
import hashlib
import json
import os
import threading
import time

LONG = {"Cache-Control": "private, max-age=31536000, immutable"}
MODULES = ("/upgrade/hub.js", "/upgrade/cards.js", "/upgrade/lines.js", "/upgrade/ev.js")
SHEETS = ("/upgrade/upgrade.css", "/upgrade/hub.css", "/upgrade/hub-plus.css")      # the head script adds these by name
# Loaded by tools-new.js only on opening Market Desk. Announce the three
# exact bundle hashes on member.js without preloading the desk or its worker.
_DESK = (("js", "market-desk.js"), ("css", "market-desk.css"), ("worker", "dfs-solver.js"))
_HASH, _PAGES = {}, {}
_SEEN = {"until": 0.0, "vs": None}      # the page's names, looked up again at most once a second (an old name is only not long-lived)
_LOCK = threading.Lock()
_PRELOAD = b'<link rel="modulepreload" href="/upgrade/hub.js">'
_LINK = b"link.rel='stylesheet';link.href=href;"


def on():
    return os.environ.get("SCOUT_ASSET_VERSIONS", "1").strip().lower() not in ("0", "false", "off", "no")


def version(name, body):
    hit = _HASH.get(name)
    if hit is None or hit[0] is not body:
        hit = _HASH[name] = (body, hashlib.blake2b(body, digest_size=8).hexdigest())
    return hit[1]


def headers(path, body, v):
    """The extra headers of one file's answer (None = as before)."""
    return LONG if v and on() and v == version(path, body) else None


def _files(srv):
    """path -> bytes of what the member page loads (the same objects their routes send)."""
    import ui_v3
    out = {p: srv.web_file(srv.UPGRADE_ROUTES[p][0]) for p in (*MODULES[:3], *SHEETS, "/upgrade/upgrade.js")}
    out["/upgrade/ev.js"] = srv.web_file("upgrade-ev.js")
    out["/upgrade/potd.js"] = srv.web_file("upgrade-potd.js")
    out["/upgrade/review-ask.js"] = srv.web_file("upgrade-review-ask.js")
    out["/scout-ui.css"] = srv.web_file("scout-ui.css")
    out["/v3/member.js"], out["/v3/member.css"] = ui_v3.bundle("member.js"), ui_v3.bundle("member.css")
    if ui_v3.tools_new_on():
        for _, name in _DESK:
            out["/v3/" + name] = ui_v3.bundle(name)
    return out


def page(srv, key, body):
    """(key, body) of a finished member page with its versioned names, under its own cache key. A page without the workspace script, or
    with the switch off, goes out as given. Made once per page object and set of files."""
    if not on() or not isinstance(body, bytes) or b'<script src="/upgrade/upgrade.js"' not in body or _PRELOAD not in body or _LINK not in body:
        return key, body
    vs = _SEEN["vs"]
    if vs is None or time.monotonic() >= _SEEN["until"]:
        vs = {p: version(p, b) for p, b in _files(srv).items()}
        _SEEN.update(until=time.monotonic() + 1.0, vs=vs)
    mark = tuple(vs.values())
    hit = _PAGES.get(key)
    if hit is None or hit[0] is not body or hit[1] != mark:
        with _LOCK:
            hit = _PAGES.get(key)
            if hit is None or hit[0] is not body or hit[1] != mark:
                if len(_PAGES) > 24:
                    _PAGES.clear()
                hit = _PAGES[key] = (body, mark, _build(body, vs))
    return tuple(key) + ("av",), hit[2]


def _build(body, vs):
    def url(p):
        return (p + "?v=" + vs[p]).encode()
    maps = json.dumps({"imports": {p: url(p).decode() for p in MODULES}}, separators=(",", ":")).encode()
    out = body.replace(_PRELOAD, b'<script type="importmap">' + maps + b'</script><link rel="modulepreload" href="' + url(MODULES[0]) + b'">', 1)
    names = json.dumps({p: url(p).decode() for p in SHEETS}, separators=(",", ":")).encode()
    out = out.replace(_LINK, b"link.rel='stylesheet';link.href=(" + names + b")[href]||href;", 1)
    for a, p in ((b'<script src="/upgrade/upgrade.js"', "/upgrade/upgrade.js"), (b'<script src="/upgrade/potd.js"', "/upgrade/potd.js"),
                 (b'<script src="/upgrade/review-ask.js"', "/upgrade/review-ask.js"), (b'<script src="/v3/member.js"', "/v3/member.js"),
                 (b'<link rel="stylesheet" href="/v3/member.css"', "/v3/member.css")):
        tag = a.replace(p.encode(), url(p))
        if p == "/v3/member.js" and b'data-tools-new="1"' in body:
            for attr, file in _DESK:
                stamp = vs.get("/v3/" + file)
                if stamp:
                    tag += f' data-desk-{attr}="{stamp}"'.encode()
        out = out.replace(a, tag, 1)
    out = out.replace(b'<link rel="stylesheet" href="/scout-ui.css?v=3"', b'<link rel="stylesheet" href="' + url("/scout-ui.css") + b'"', 1)
    # the iPhone app's copy (ui_v3._app_copy) also fetches each sheet ahead by name: the same name, or it would be fetched twice
    for a, p in (("/scout-ui.css?v=3", "/scout-ui.css"), ("/v3/member.css", "/v3/member.css"), *((p, p) for p in SHEETS)):
        out = out.replace(b'<link rel="preload" href="' + a.encode() + b'" as="style">', b'<link rel="preload" href="' + url(p) + b'" as="style">', 1)
    return out
