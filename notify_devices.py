"""notify-1227: the phones and browsers a member switched notifications on for, and the way a message gets to them.

Two ways out, both behind SCOUT_NOTIFY (notify.py decides what is sent to whom and when; nothing here is ever called by a page view):
  web   Web Push (RFC 8030, 8291, 8292) for Chrome, Edge, Firefox and Safari: the key pair is made here once and stays in the data
        folder; only the known push services are ever called, so nobody can make this server ask another address.
  apns  Apple's push service for the iPhone app (com.propsgrader.ios): SCOUT_APNS_KEY, SCOUT_APNS_KEY_ID and SCOUT_APNS_TEAM_ID.

One device belongs to one member. Its id is in the cookie cs2s_dev of that browser or app, so /auth/logout takes exactly this device
away, also when the sign-in itself has ended. The id says for which member it was made: a page that registers again by itself (auto)
is only heard while the same member is signed in, so the next person on a shared phone starts with notifications off.

A message carries title, body, path, tag and kind: never a member id, a name or an address. cryptography and httpx are imported with
the first message, not at start.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

import scout_flags

COOKIE = "cs2s_dev"
COOKIE_S = 400 * 86400              # the longest a browser keeps one
PER_MEMBER = 10
POST_MAX = 4096
POST_PER_MIN = 20
BROKEN = 5                          # so many messages in a row refused for this one device: it no longer counts as a way to the member
TOPIC = "com.propsgrader.ios"
APNS = {"production": "https://api.push.apple.com", "sandbox": "https://api.sandbox.push.apple.com"}
TOKEN_S = 50 * 60                   # Apple refuses a token older than an hour, and one renewed more often than every 20 minutes
KEEP_S = {"results": 86400}         # how long a push service may hold a message for a phone that is off
KEEP_DEFAULT_S = 4 * 3600
CONTACT = "https://propsgrader.com"  # who runs this server, for the push services (RFC 8292 "sub")
_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com")
_UNDER = (".push.apple.com", ".notify.windows.com")
_LOCK = threading.Lock()
_ST = {"apns": None, "apns_jwt": {}, "jwt": {}, "vapid": {}, "web": None, "said": {}}


def on():
    return scout_flags.unless_off("SCOUT_NOTIFY")


def _have(*names):
    return all(find_spec(n) is not None for n in names)


def _apns_env():
    return [os.getenv("SCOUT_APNS_" + k, "").strip() for k in ("KEY", "KEY_ID", "TEAM_ID")]


def configured():
    return {"apns": all(_apns_env()) and _have("cryptography", "httpx", "h2"), "web": _have("cryptography")}


# ---------------------------------------------------------------------------------------------------------------- the devices

@contextmanager
def _db(root):
    path = Path(root) / "notify_devices.db"
    con = sqlite3.connect(path, timeout=3)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")            # a power cut may lose the last registration; the next start of that phone brings it back
        con.execute("CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, member TEXT NOT NULL, kind TEXT NOT NULL, address TEXT NOT NULL, "
                    "env TEXT NOT NULL, at REAL NOT NULL, seen REAL NOT NULL, fails INTEGER NOT NULL DEFAULT 0, mark TEXT NOT NULL UNIQUE)")
        con.execute("CREATE INDEX IF NOT EXISTS devices_member ON devices(member)")
        if os.name != "nt":
            path.chmod(0o600)
        with con:
            yield con
    finally:
        con.close()


def _there(root):
    return (Path(root) / "notify_devices.db").exists()


def _tag(rand, member):
    return hashlib.sha256(f"notify-device|{rand}|{member}".encode()).hexdigest()[:16]


def _new_id(member):
    rand = secrets.token_hex(12)
    return rand + _tag(rand, member)


def made_for(device, member):
    """This id was given to a device of this member (also when the device itself is gone by now)."""
    return (isinstance(device, str) and re.fullmatch(r"[0-9a-f]{40}", device) is not None
            and secrets.compare_digest(device[24:], _tag(device[:24], member)))


def endpoint_ok(url):
    """An address of one of the browsers' own push services. Asked when a browser registers and again before every message."""
    if not isinstance(url, str) or not 20 <= len(url) <= 1200 or not re.fullmatch(r"[\x21-\x7e]+", url) or "\\" in url:
        return False
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return (u.scheme == "https" and port in (None, 443) and "@" not in u.netloc and not u.fragment and len(u.path) > 1
            and (host in _HOSTS or host.endswith(_UNDER)))


def _unb64(text, size):
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}={0,2}", text):
        raise ValueError("key")
    raw = base64.urlsafe_b64decode(text.rstrip("=") + "=" * (-len(text.rstrip("=")) % 4))
    if len(raw) != size:
        raise ValueError("key")
    return raw


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _clean(kind, address, env):
    """(address as it is kept, env, mark). ValueError for anything that is not a device."""
    if kind == "apns":
        if not isinstance(address, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){32,100}", address):
            raise ValueError("token")
        env = env or "production"
        if env not in APNS:
            raise ValueError("env")
        address = address.lower()
        return address, env, "apns|" + address
    if kind != "web" or not isinstance(address, dict):
        raise ValueError("kind")
    keys = address.get("keys") if isinstance(address.get("keys"), dict) else address       # PushSubscription.toJSON(), or flat
    if not endpoint_ok(address.get("endpoint")):
        raise ValueError("endpoint")
    point, auth = _unb64(keys.get("p256dh"), 65), _unb64(keys.get("auth"), 16)
    if point[0] != 4:
        raise ValueError("key")
    return (json.dumps({"endpoint": address["endpoint"], "p256dh": _b64(point), "auth": _b64(auth)}), "",
            "web|" + hashlib.sha256(address["endpoint"].encode()).hexdigest())


def register(root, member, kind, address, env=None, now=None, device=None):
    """The device's id. The same phone or browser again only counts as seen; under another member it moves there under a new id.
    device: the id this browser had, whose address may have changed since."""
    now = time.time() if now is None else now
    address, env, mark = _clean(kind, address, env)
    def known(r):
        return r is not None and r["member"] == member and r["address"] == address and r["env"] == env and not r["fails"] and now - r["seen"] <= 3600
    with _db(root) as con:
        r = con.execute("SELECT * FROM devices WHERE mark=?", (mark,)).fetchone()
        if known(r) and device in (None, r["id"]):      # an ordinary page view: nothing is written, nobody waits for a lock
            return r["id"]
        con.execute("BEGIN IMMEDIATE")
        r = con.execute("SELECT * FROM devices WHERE mark=?", (mark,)).fetchone()
        if r is not None and r["member"] == member:
            if not known(r):
                con.execute("UPDATE devices SET address=?, env=?, seen=?, fails=0 WHERE id=?", (address, env, now, r["id"]))
            if device and device != r["id"]:
                con.execute("DELETE FROM devices WHERE id=? AND member=? AND kind=?", (device, member, kind))
            return r["id"]
        if r is not None:
            con.execute("DELETE FROM devices WHERE id=?", (r["id"],))
        if device and con.execute("UPDATE devices SET address=?, env=?, mark=?, seen=?, fails=0 WHERE id=? AND member=? AND kind=?",
                                  (address, env, mark, now, device, member, kind)).rowcount:
            return device
        new = _new_id(member)
        con.execute("INSERT INTO devices(id, member, kind, address, env, at, seen, fails, mark) VALUES(?,?,?,?,?,?,?,0,?)",
                    (new, member, kind, address, env, now, now, mark))
        con.execute("DELETE FROM devices WHERE member=?1 AND id<>?2 AND id NOT IN "
                    "(SELECT id FROM devices WHERE member=?1 AND id<>?2 ORDER BY seen DESC LIMIT ?3)", (member, new, PER_MEMBER - 1))
        return new


def remove(root, member=None, device=None):
    """All devices of a member (account_delete.py), one device, or one device only if it is this member's. How many went."""
    if (not member and not device) or not _there(root):
        return 0
    where = [("member=?", member)] if member else []
    where += [("id=?", device)] if device else []
    with _db(root) as con:
        con.execute("PRAGMA synchronous=FULL")              # a sign-out is not lost, whatever happens to the machine
        con.execute("PRAGMA secure_delete=ON")
        return con.execute("DELETE FROM devices WHERE " + " AND ".join(w for w, _ in where), [v for _, v in where]).rowcount


def _kinds():
    return [k for k, ready in configured().items() if ready]


def has(root, member):
    """A device that can be reached now: of a kind this server can send to, and not one that keeps refusing."""
    return bool(members_with(root, [member]))


def members_with(root, members=None):
    """The members (of these, or of all) with a device that can be reached: one read for a whole pass."""
    kinds = _kinds()
    if not kinds or not _there(root):
        return set()
    with _db(root) as con:
        sql = "SELECT DISTINCT member FROM devices WHERE fails<? AND kind IN (%s)" % ",".join("?" * len(kinds))
        if members is not None and len(members) == 1:
            return {r[0] for r in con.execute(sql + " AND member=?", (BROKEN, *kinds, *members))}
        got = {r[0] for r in con.execute(sql, (BROKEN, *kinds))}
    return got if members is None else got & set(members)


def forget_page(root, address, member):
    """A browser that switched off without its cookie: the device behind this address, if it is this member's."""
    try:
        mark = _clean("web" if isinstance(address, dict) else "apns", address, None)[2]
    except ValueError:
        return 0
    if not _there(root):
        return 0
    with _db(root) as con:
        return con.execute("DELETE FROM devices WHERE mark=? AND member=?", (mark, member)).rowcount


# ---------------------------------------------------------------------------------------------------------------- keys and signatures

def _es256(key, header, claims):
    """A signed token: ES256 wants the two numbers side by side, not the DER form cryptography answers with."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    head = ".".join(_b64(json.dumps(x, separators=(",", ":")).encode()) for x in (header, claims))
    r, s = decode_dss_signature(key.sign(head.encode(), ec.ECDSA(hashes.SHA256())))
    return head + "." + _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def _root(root):
    if root is None:
        import workspace_api
        root = workspace_api.data_dir()
    return Path(root)


def _vapid(root=None):
    """(private key, public key as the browsers want it), made once per data folder. A second process never overwrites the first one's."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    path = _root(root) / "notify_vapid.pem"
    hit = _ST["vapid"].get(str(path))
    if hit:
        return hit
    with _LOCK:
        if not path.exists():
            pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_name(f"{path.name}.{secrets.token_hex(6)}")
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(pem)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(part, path)                 # refuses when the file is there by now
            except FileExistsError:
                pass
            except OSError:                         # a disk without links
                if not path.exists():
                    os.replace(part, path)
            finally:
                part.unlink(missing_ok=True)
        key = ser.load_pem_private_key(path.read_bytes(), None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError("notify_vapid.pem is not a P-256 key")
        out = key, _b64(key.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint))
        _ST["vapid"][str(path)] = out
        return out


def public_key(root=None):
    """For the page's pushManager.subscribe. None when this server cannot send Web Push."""
    return _vapid(root)[1] if configured()["web"] else None


def encrypt(data, p256dh, auth, salt=None, sender=None):
    """One message as aes128gcm (RFC 8291, RFC 8188), one record. salt and sender are only given by the test with the RFC's example."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def derive(secret, salt, info, size):
        return HKDF(algorithm=hashes.SHA256(), length=size, salt=salt, info=info).derive(secret)
    theirs, secret = _unb64(p256dh, 65), _unb64(auth, 16)
    if len(data) > 3900:
        raise ValueError("too long")
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    salt = salt or secrets.token_bytes(16)
    ours = sender.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))    # refuses a point off the curve
    ikm = derive(shared, secret, b"WebPush: info\0" + theirs + ours, 32)
    cek = derive(ikm, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(ikm, salt, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4, "big") + bytes([len(ours)]) + ours + AESGCM(cek).encrypt(nonce, data + b"\x02", None)


# ---------------------------------------------------------------------------------------------------------------- the message

_PATH = re.compile(r"/(?![/\\])[A-Za-z0-9\-._~!$&'()*+,;=:@/?#%|]*")


def path_of(path):
    """A page of ours, else the board. "/?#..." (the form Whop's own links need) is written without the empty question mark."""
    if not isinstance(path, str) or len(path) > 600 or not _PATH.fullmatch(path) or "token" in path.lower():
        return "/"
    return "/" + path[2:] if path.startswith("/?#") else path


def _text(value, limit):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def message(note):
    return {"title": _text(note.get("title"), 120) or "Prop Grader", "body": _text(note.get("body"), 400), "path": path_of(note.get("path")),
            "tag": _text(note.get("tag"), 100), "kind": re.sub(r"[^a-z0-9_-]", "", str(note.get("kind") or "").lower())[:20]}


def _said(what, why):
    """One line an hour for the log when a service refuses us: never an address, a member or a key."""
    key, now = (what, why), time.time()
    if now - _ST["said"].get(key, 0) > 3600:
        _ST["said"][key] = now
        sys.stderr.write(f"  notifications: {what}: {why}\n")


# ---------------------------------------------------------------------------------------------------------------- Web Push

def _vapid_header(endpoint, root, now):
    key, public = _vapid(root)
    u = urlsplit(endpoint)
    where = (public, f"https://{u.hostname}")
    hit = _ST["jwt"].get(where)
    if not hit or hit[1] < now + 3600:
        hit = _ST["jwt"][where] = (_es256(key, {"typ": "JWT", "alg": "ES256"}, {"aud": where[1], "exp": int(now) + 12 * 3600, "sub": CONTACT}),
                                   now + 12 * 3600)
        if len(_ST["jwt"]) > 200:                   # wns2-xx.notify.windows.com has many
            _ST["jwt"] = {where: hit}
    return f"vapid t={hit[0]}, k={public}"


def _web_post(url, data, headers):
    import requests
    with _LOCK:
        if _ST["web"] is None:
            s = requests.Session()
            s.trust_env = False                     # no proxy or .netrc of the machine
            s.mount("https://", requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=0))
            _ST["web"] = s
    r = _ST["web"].post(url, data=data, headers=headers, timeout=(4, 10), allow_redirects=False, stream=True)
    try:
        return r.status_code
    finally:
        r.close()


def _send_web(root, row, msg, now):
    """'sent', 'gone', 'refused' (this device), 'busy' (the service said "not now": nothing went out) or 'failed' (the way there: nothing is known)."""
    to = json.loads(row["address"])
    if not endpoint_ok(to["endpoint"]):
        return "gone"
    try:
        body = encrypt(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode(), to["p256dh"], to["auth"])
    except ValueError:                              # keys no browser would give
        return "gone"
    headers = {"TTL": str(KEEP_S.get(msg["kind"], KEEP_DEFAULT_S)), "Urgency": "normal", "Content-Encoding": "aes128gcm",
               "Content-Type": "application/octet-stream", "Authorization": _vapid_header(to["endpoint"], root, now)}
    if msg["tag"]:                                  # a newer message of the same tag takes the place of one that waits for a phone that is off
        headers["Topic"] = _b64(hashlib.sha256(msg["tag"].encode()).digest())[:32]
    try:
        code = _web_post(to["endpoint"], body, headers)
    except Exception as e:                          # noqa: BLE001 - no answer: nothing is known about the device
        _said("web push", type(e).__name__)
        return "failed"
    if code in (200, 201, 202, 204):
        return "sent"
    if code in (404, 410):
        return "gone"
    _said("web push", f"{urlsplit(to['endpoint']).hostname.split('.', 1)[-1]} answered {code}")
    return "busy" if code in (429, 503) else "refused" if 400 <= code < 500 else "failed"             # another 5xx: it may have got through


# ---------------------------------------------------------------------------------------------------------------- Apple

def _apns_key():
    from cryptography.hazmat.primitives import serialization as ser
    text, kid, team = _apns_env()
    text = text.replace("\\n", "\n").strip()
    if "BEGIN" not in text:                         # only the middle of the file was pasted
        text = "-----BEGIN PRIVATE KEY-----\n" + text + "\n-----END PRIVATE KEY-----"
    return ser.load_pem_private_key(text.encode(), None), kid, team


def _apns_token(now, again=False):
    who = hashlib.sha256("|".join(_apns_env()).encode()).hexdigest()
    with _LOCK:
        hit = _ST["apns_jwt"].get(who)
        if hit and now - hit[1] < (20 * 60 if again else TOKEN_S):
            return hit[0]
        key, kid, team = _apns_key()
        hit = _ST["apns_jwt"][who] = (_es256(key, {"alg": "ES256", "kid": kid}, {"iss": team, "iat": int(now)}), now)
        return hit[0]


def _apns_client():
    """One connection for all messages: Apple takes a new one for every message as an attack."""
    with _LOCK:
        if _ST["apns"] is None:
            import httpx
            _ST["apns"] = httpx.Client(transport=httpx.HTTPTransport(http2=True, http1=False, trust_env=False, retries=1, limits=httpx.Limits(
                max_connections=2, max_keepalive_connections=2, keepalive_expiry=600)), timeout=httpx.Timeout(10, connect=5), trust_env=False)
        return _ST["apns"]


def _apns_drop(client):
    with _LOCK:
        if _ST["apns"] is client:
            _ST["apns"] = None
    try:
        client.close()
    except Exception:                               # noqa: BLE001
        pass


def _apns_post(url, data, headers):
    """(status, reason). A connection Apple closed meanwhile is opened once more; nothing else is tried again."""
    import httpx
    for last in (False, True):
        client = _apns_client()
        try:
            r = client.post(url, content=data, headers=headers)
            break
        except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError, RuntimeError):
            _apns_drop(client)
            if last:
                raise
    if r.http_version != "HTTP/2":
        return 0, "not HTTP/2"
    try:
        reason = r.json().get("reason") if r.status_code != 200 else ""
    except (ValueError, AttributeError):
        reason = ""
    return r.status_code, re.sub(r"[^A-Za-z0-9]", "", str(reason or ""))[:60]


def _send_apns(row, msg, now):
    """As _send_web, and the address book that knows this phone ('production' or 'sandbox') when it is the other one."""
    data = json.dumps({"aps": {"alert": {"title": msg["title"], "body": msg["body"]}, "sound": "default", "thread-id": msg["kind"] or "grader"},
                       "path": msg["path"], "tag": msg["tag"], "kind": msg["kind"]}, ensure_ascii=False, separators=(",", ":")).encode()
    headers = {"apns-topic": TOPIC, "apns-push-type": "alert", "apns-priority": "10", "content-type": "application/json",
               "apns-expiration": str(int(now) + KEEP_S.get(msg["kind"], KEEP_DEFAULT_S))}
    if msg["tag"]:
        headers["apns-collapse-id"] = hashlib.sha256(msg["tag"].encode()).hexdigest()[:40]

    def post(env):
        code = reason = None
        for again in (False, True):
            code, reason = _apns_post(f"{APNS[env]}/3/device/{row['address']}", data, dict(headers, authorization="bearer " + _apns_token(now, again)))
            if (code, reason) != (403, "ExpiredProviderToken"):
                break
        return code, reason
    env = row["env"] if row["env"] in APNS else "production"
    try:
        code, reason = post(env)
        if reason == "BadDeviceToken":              # a build that named the wrong address book: the other one is asked once
            other = "sandbox" if env == "production" else "production"
            second = post(other)
            if second[0] == 200:
                return "sent", other
            if second[0] == 429 or second[0] >= 500 or not second[0]:
                return "failed", None                  # it could not say: the next message asks again
    except Exception as e:                          # noqa: BLE001 - no answer, or a key that cannot be read
        _said("Apple", type(e).__name__)
        return "failed", None
    if code == 200:
        return "sent", None
    if code == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic", "ExpiredToken"):
        return "gone", None
    _said("Apple", f"{code} {reason}")
    return ("refused" if code in (400, 413) and "Topic" not in reason else "failed"), None


def send(root, member, note, now=None):
    """The message to every device of this member. 429, 5xx and no answer are failures and are not tried again here: the planner knows
    what may still be said later. Safe from several threads."""
    now = time.time() if now is None else now
    out = {"sent": 0, "gone": 0, "failed": 0}
    kinds = _kinds()
    if not on() or not kinds or not _there(root):
        return out
    with _db(root) as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM devices WHERE member=? AND kind IN (%s) ORDER BY seen DESC LIMIT ?"
                                             % ",".join("?" * len(kinds)), (member, *kinds, PER_MEMBER))]
    msg = message(note)
    said = []
    for r in rows:
        what, env = _send_apns(r, msg, now) if r["kind"] == "apns" else (_send_web(root, r, msg, now), None)
        out["failed" if what in ("refused", "busy") else what] += 1
        if what in ("refused", "busy"):             # certainly not delivered: the planner may tell it later
            out["busy"] = out.get("busy", 0) + 1
        said.append((r, what, env))
    if any(what == "gone" or what == "refused" or env or (what == "sent" and r["fails"]) for r, what, env in said):
        with _db(root) as con:
            for r, what, env in said:
                same = (r["id"], r["mark"], r["seen"])          # a device that registered again meanwhile is a new one
                if what == "gone":
                    con.execute("DELETE FROM devices WHERE id=? AND mark=? AND seen=?", same)
                elif what == "refused":
                    con.execute("UPDATE devices SET fails=fails+1 WHERE id=? AND mark=? AND seen=?", same)
                elif what == "sent" and (env or r["fails"]):
                    con.execute("UPDATE devices SET fails=0, env=COALESCE(?, env) WHERE id=? AND mark=? AND seen=?", (env, *same))
    return out


# ---------------------------------------------------------------------------------------------------------------- the member's own requests

def cookie_line(device):
    return (f"{COOKIE}={device}; Max-Age={COOKIE_S}; Path=/; HttpOnly; Secure; SameSite=Lax" if device
            else f"{COOKIE}=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax")


def signed_out(h):
    """/auth/logout: this phone gets nothing any more. By the cookie alone: the sign-in may have ended long ago. Never stops a sign-out."""
    held = h.cookie(COOKIE)
    if not held:
        return []
    try:
        if re.fullmatch(r"[0-9a-f]{40}", held):
            remove(_root(None), device=held)
    except Exception as e:                          # noqa: BLE001
        sys.stderr.write(f"  notifications: a signed-out device stays for now: {type(e).__name__}\n")
        return []                                   # the cookie stays, so the next sign-out takes it away
    return [cookie_line(None)]


def route(method, name):
    """workspace_api.handle's registration: the handler, or None (switched off / not ours = the unknown-route answer)."""
    return {("GET", "notify-device"): get_device, ("POST", "notify-device"): post_device}.get((method, name)) if on() else None


def _test_member(h, scratch):
    import smoke_ns
    return scratch or smoke_ns.active() or h.load_test()


def get_device(h, srv, q, member, scratch, name):
    """What the page needs before it can ask: the key for pushManager.subscribe, and whether the app's phones can be reached."""
    import workspace_api as api
    if _test_member(h, scratch):
        return h.send(403, {"error": "not for test members"})
    return h.send(200, {"key": public_key(api.data_dir()), "apns": configured()["apns"]}, headers={"Cache-Control": "private, no-store"})


def post_device(h, srv, q, member, scratch, name, n):
    """{kind, address, env} registers this phone or browser, with auto: true when the page does it by itself at a start; {remove: true}
    takes it away. The answer's cookie names the device for the sign-out."""
    import reviews
    import whop_auth
    import workspace_api as api
    raw = h.rfile.read(n) if n > 0 else b""         # always read: a kept-alive connection stays in step
    if _test_member(h, scratch):
        return h.send(403, {"error": "not for test members"})
    if not reviews.same_origin(h) or (h.headers.get("Sec-Fetch-Site") or "same-origin").lower() != "same-origin":
        return h.send(403, {"error": "cross-origin request refused"})
    if n > POST_MAX:
        return h.send(413, {"error": "request too large"})
    api._HITS.setdefault("notify_device", {})
    if api._limited(h, srv, "notify_device", member, POST_PER_MIN):
        return None
    try:
        d = json.loads(raw)
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return h.send(400, {"error": "JSON body required"})
    root, held = api.data_dir(), h.cookie(COOKIE)
    held = held if made_for(held, member) else None
    try:
        if d.get("remove") is True:
            gone = (remove(root, member=member, device=held) if held else 0) + (forget_page(root, d["address"], member) if d.get("address") else 0)
            return h.send(200, {"ok": True, "removed": bool(gone)}, headers={"Set-Cookie": cookie_line(None)})
        if d.get("auto") is True and not held:      # somebody else was signed in here, or this phone was signed out: only a tap switches on
            return h.send(409, {"error": "ask_again"})
        if d.get("kind") not in ("web", "apns") or not configured()[d["kind"]]:
            return h.send(503 if d.get("kind") in ("web", "apns") else 400, {"error": "not_ready" if d.get("kind") in ("web", "apns") else "unknown device"})
        try:
            made = register(root, member, d["kind"], d.get("address"), d.get("env"), device=held)
        except ValueError:
            return h.send(400, {"error": "unknown device"})
        if whop_auth.session_ended(h.cookie(whop_auth.COOKIE)):     # signed out while this request was under way
            remove(root, device=made)
            return h.send(401, {"error": "members_only"})
        import notify
        if notify.apple_on():                       # a plan bought through Apple: kept only while notifications are on
            notify.remember(h, root, member, (h.member() or {}).get("user"))
    except sqlite3.Error:
        return h.send(503, {"error": "busy"}, headers={"Retry-After": "5"})
    return h.send(200, {"ok": True, "key": public_key(root) if d["kind"] == "web" else None}, headers={"Set-Cookie": cookie_line(made)})


def worker_script(h):
    """/sw.js, the browser's own part: only on the member address, where the notifications belong. None = the unknown-route answer."""
    import whop_auth
    if not on() or whop_auth.member_origin(h.headers.get("Host")):
        return None
    return (Path(__file__).parent / "web" / "sw.js").read_bytes()
