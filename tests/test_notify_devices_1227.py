"""notify-1227: the devices notifications go to (notify_devices.py). Web Push against the example of RFC 8291, Apple against an HTTP/2 server
of our own on this machine, the member's requests over real HTTP with server.Handler. No network, no real key, no real message."""
import base64
import http.client
import json
import os
import socket
import sqlite3
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import notify_devices as nd
import scout_flags
import server
import smoke_ns
import ui_v3
import whop_auth
import workspace_api
from tests.test_changelog_bell_1220 import srv  # noqa: F401

A, B = "member-a", "member-b"
FCM = "https://fcm.googleapis.com/fcm/send/abc:"
NOTE = {"title": "Pick settled", "body": "LeBron James over 24.5 points hit.", "path": "/?#/picks", "tag": "results-1", "kind": "results"}
TOKEN = "a1" * 32
# RFC 8291, section 5 and appendix A
RFC = {"text": b"When I grow up, I want to be a watermelon", "auth": "BTBZMqHH6r4Tts7J_aSIgg",
       "theirs": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
       "ours": "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw", "salt": "DGv6ra1nlYgDCS1FRnbzlw",
       "body": "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
               "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"}


def unb(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def web(n=1, host=FCM):
    return {"endpoint": host + str(n), "keys": {"p256dh": RFC["theirs"], "auth": RFC["auth"]}}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in ("KEY", "KEY_ID", "TEAM_ID"):
        monkeypatch.delenv("SCOUT_APNS_" + k, raising=False)
    monkeypatch.delenv("SCOUT_NOTIFY", raising=False)
    monkeypatch.setattr(nd, "_ST", {"apns": None, "apns_jwt": {}, "jwt": {}, "vapid": {}, "web": None, "said": {}})


def new_key():
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    return key, key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode()


@pytest.fixture
def apple(monkeypatch):
    key, pem = new_key()
    monkeypatch.setenv("SCOUT_APNS_KEY", pem.replace("\n", "\\n"))              # as it arrives when it was pasted on one line
    monkeypatch.setenv("SCOUT_APNS_KEY_ID", "KEYID12345")
    monkeypatch.setenv("SCOUT_APNS_TEAM_ID", "TEAMID1234")
    return key


def signed(token, key):
    """The claims of an ES256 token whose signature fits this public key, as any other reader of the standard sees it."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    head, claims, sig = token.split(".")
    raw = unb(sig)
    assert len(raw) == 64
    key.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    return json.loads(unb(head)), json.loads(unb(claims))


# ------------------------------------------------------------------------------------------------------------ whose device
def test_one_device_has_one_member(tmp_path):
    assert not nd.has(tmp_path, A) and nd.remove(tmp_path, member=A) == 0 and not (tmp_path / "notify_devices.db").exists()
    one = nd.register(tmp_path, A, "web", web(1))
    assert nd.register(tmp_path, A, "web", web(1)) == one and nd.has(tmp_path, A) and not nd.has(tmp_path, B)
    two = nd.register(tmp_path, B, "web", web(1))                                  # somebody else signs in on the same browser
    assert two != one and nd.has(tmp_path, B) and not nd.has(tmp_path, A)
    assert nd.made_for(one, A) and nd.made_for(two, B) and not nd.made_for(one, B) and not nd.made_for("x", A) and not nd.made_for(None, A)
    assert nd.remove(tmp_path, member=A, device=two) == 0 and nd.remove(tmp_path, device=two) == 1 and not nd.has(tmp_path, B)


def test_ten_devices_at_most_the_longest_unseen_goes(tmp_path):
    ids = [nd.register(tmp_path, A, "web", web(i), now=1000 + i) for i in range(12)]
    with sqlite3.connect(tmp_path / "notify_devices.db") as db:
        left = {r[0] for r in db.execute("SELECT id FROM devices")}
    assert left == set(ids[2:])
    nd.register(tmp_path, B, "web", web(50))
    assert nd.members_with(tmp_path) == {A, B} and nd.members_with(tmp_path, [A, "x"]) == {A}
    assert nd.remove(tmp_path, member=A) == 10 and nd.members_with(tmp_path) == {B}      # account_delete.py: all of one, none of another


def test_a_new_address_takes_the_old_ones_place(tmp_path):
    one = nd.register(tmp_path, A, "web", web(1))
    assert nd.register(tmp_path, A, "web", web(2), device=one) == one
    with sqlite3.connect(tmp_path / "notify_devices.db") as db:
        assert [json.loads(r[0])["endpoint"] for r in db.execute("SELECT address FROM devices")] == [FCM + "2"]


@pytest.mark.parametrize("url", ["http://fcm.googleapis.com/x/1", "https://fcm.googleapis.com.evil.example/x/1", "https://evil.example/fcm.googleapis.com",
                                 "https://evilpush.apple.com/abcdefgh", "https://push.apple.com/abcdefgh", "https://user@fcm.googleapis.com/abcd",
                                 "https://fcm.googleapis.com:8443/abcd", "https://fcm.googleapis.com\\@evil.example/a", "https://127.0.0.1/abcdefgh",
                                 "https://fcm.googleapis.com/", "https://web.push.apple.com/a#b", "https://web.push.apple.com/a b", "", None, 7,
                                 "https://web.push.apple.com/" + "a" * 1300])
def test_no_other_address_is_ever_called(tmp_path, url):
    assert not nd.endpoint_ok(url)
    with pytest.raises(ValueError):
        nd.register(tmp_path, A, "web", {"endpoint": url, "keys": web()["keys"]})


@pytest.mark.parametrize("url", ["https://fcm.googleapis.com/fcm/send/a:b", "https://updates.push.services.mozilla.com/wpush/v2/a",
                                 "https://web.push.apple.com/QAbc", "https://wns2-par02p.notify.windows.com/w/?token=BQY"])
def test_the_four_push_services(url):
    assert nd.endpoint_ok(url)


@pytest.mark.parametrize("kind, address, env", [("apns", "xyz", None), ("apns", "ab" * 16, None), ("apns", TOKEN, "test"), ("sms", TOKEN, None), ("web", TOKEN, None),
                                                ("web", {"endpoint": FCM + "1"}, None), ("web", {"endpoint": FCM + "1", "keys": {"p256dh": "AAAA", "auth": "AAAA"}}, None)])
def test_nonsense_is_no_device(tmp_path, kind, address, env):
    with pytest.raises(ValueError):
        nd.register(tmp_path, A, kind, address, env)


# ------------------------------------------------------------------------------------------------------------ the message
@pytest.mark.parametrize("path, to", [("/?#/alerts", "/#/alerts"), ("/?#scout/board?sport=nba&open=nba%7Cprizepicks%7C1", "/#scout/board?sport=nba&open=nba%7Cprizepicks%7C1"),
                                      ("/#/picks", "/#/picks"), ("//evil.example", "/"), ("/\\evil.example", "/"), ("https://evil.example", "/"), ("/a\nb", "/"),
                                      ("/?token=1", "/"), (None, "/"), ("/" + "a" * 700, "/"), ("/", "/")])
def test_only_pages_of_ours(path, to):
    assert nd.path_of(path) == to


def test_the_message_has_five_words_and_no_more():
    m = nd.message(dict(NOTE, member="u_1", email="a@b.c", body="x" * 900))
    assert set(m) == {"title", "body", "path", "tag", "kind"} and len(m["body"]) == 400 and m["body"].endswith("…")


# ------------------------------------------------------------------------------------------------------------ Web Push
def test_the_example_of_rfc_8291():
    from cryptography.hazmat.primitives.asymmetric import ec
    sender = ec.derive_private_key(int.from_bytes(unb(RFC["ours"]), "big"), ec.SECP256R1())
    assert nd._b64(nd.encrypt(RFC["text"], RFC["theirs"], RFC["auth"], unb(RFC["salt"]), sender)) == RFC["body"]
    a, b = (nd.encrypt(b"x", RFC["theirs"], RFC["auth"]) for _ in range(2))
    assert a[:16] != b[:16] and a[21:86] != b[21:86]                               # a new salt and a new key every time


def test_the_servers_own_key_is_made_once(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        keys = set(ex.map(lambda _: nd.public_key(tmp_path), range(16)))
    [key] = keys
    assert len(unb(key)) == 65 and unb(key)[0] == 4
    nd._ST["vapid"].clear()                                                        # the next start reads the same one
    assert nd.public_key(tmp_path) == key and [p.name for p in tmp_path.iterdir()] == ["notify_vapid.pem"]
    if os.name != "nt":
        assert (tmp_path / "notify_vapid.pem").stat().st_mode & 0o777 == 0o600


def test_what_goes_to_a_browser(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import ec
    sent = []
    monkeypatch.setattr(nd, "_web_post", lambda url, data, headers: sent.append((url, data, headers)) or 201)
    monkeypatch.setattr(nd, "encrypt", lambda data, *a: data)
    nd.register(tmp_path, A, "web", web(1, "https://web.push.apple.com/Q"))
    assert nd.send(tmp_path, A, NOTE) == {"sent": 1, "gone": 0, "failed": 0} == dict(nd.send(tmp_path, B, NOTE), sent=1)
    [(url, data, h)] = sent
    assert url == "https://web.push.apple.com/Q1" and h["Content-Encoding"] == "aes128gcm" and h["TTL"] == "86400" and len(h["Topic"]) == 32
    assert json.loads(data) == {"title": "Pick settled", "body": NOTE["body"], "path": "/#/picks", "tag": "results-1", "kind": "results"}
    t, k = h["Authorization"].removeprefix("vapid t=").split(", k=")
    head, claims = signed(t, ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb(k)))
    assert k == nd.public_key(tmp_path) and head["alg"] == "ES256" and claims["aud"] == "https://web.push.apple.com"
    assert 3600 < claims["exp"] - time.time() <= 86400 and claims["sub"] == "https://propsgrader.com"
    assert A not in json.dumps([url, h]) + data.decode()


@pytest.mark.parametrize("code, what, still", [(201, "sent", True), (404, "gone", False), (410, "gone", False), (429, "failed", True), (503, "failed", True),
                                               (401, "failed", True), (403, "failed", True), (302, "failed", True)])
def test_what_the_push_service_answers(tmp_path, monkeypatch, code, what, still):
    calls = []
    monkeypatch.setattr(nd, "_web_post", lambda *a: calls.append(1) or code)
    nd.register(tmp_path, A, "web", web(1))
    got = nd.send(tmp_path, A, NOTE)
    assert got[what] == 1 and nd.has(tmp_path, A) is still and len(calls) == 1      # never tried again by itself
    assert got.get("busy", 0) == (code in (429, 503, 401, 403))                     # certainly not delivered: a result may be told later


@pytest.mark.parametrize("code", [500, 502, 504])
def test_an_answer_from_somewhere_on_the_way_says_nothing_about_the_message(tmp_path, monkeypatch, code):
    monkeypatch.setattr(nd, "_web_post", lambda *a: code)
    nd.register(tmp_path, A, "web", web(1))
    assert nd.send(tmp_path, A, NOTE) == {"sent": 0, "gone": 0, "failed": 1}


def test_a_device_that_keeps_refusing_is_no_way_to_the_member_until_it_registers_again(tmp_path, monkeypatch):
    monkeypatch.setattr(nd, "_web_post", lambda *a: 403)                           # made for another key of ours
    nd.register(tmp_path, A, "web", web(1))
    for i in range(nd.BROKEN):
        assert nd.has(tmp_path, A)
        nd.send(tmp_path, A, NOTE)
    assert not nd.has(tmp_path, A)                                                 # notify.py goes the other way (Whop) from now on
    nd.register(tmp_path, A, "web", web(1))
    assert nd.has(tmp_path, A)

    def away(*a):
        raise OSError("no way out")
    monkeypatch.setattr(nd, "_web_post", away)
    for i in range(9):
        assert nd.send(tmp_path, A, NOTE)["failed"] == 1
    assert nd.has(tmp_path, A)                                                     # our own trouble says nothing about the phone


def test_a_push_service_cannot_send_us_somewhere_else():
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302)
            self.send_header("Location", "/inside")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    assert nd._web_post(f"http://127.0.0.1:{s.server_address[1]}/a", b"x", {"TTL": "1"}) == 302 and seen == ["/a"]
    s.shutdown()
    s.server_close()


# ------------------------------------------------------------------------------------------------------------ Apple, over real HTTP/2
class Phones:
    """An HTTP/2 server on this machine that answers as Apple's does. answer(path, headers, body) -> (status, reason)."""

    def __init__(self, folder):
        import ipaddress
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        key, pem = new_key()
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, folder.name)])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
                .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
        from cryptography.hazmat.primitives.serialization import Encoding
        (folder / "k.pem").write_text(pem)
        (folder / "c.pem").write_bytes(cert.public_bytes(Encoding.PEM))
        self.trust = ssl.create_default_context(cafile=str(folder / "c.pem"))
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(folder / "c.pem", folder / "k.pem")
        self.ctx.set_alpn_protocols(["h2"])
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.connections, self.asked, self.live, self.answer = 0, [], [], lambda path, headers, body: (200, "")
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                raw, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.talk, args=(raw,), daemon=True).start()

    def talk(self, raw):
        import h2.config
        import h2.connection
        import h2.events
        try:
            c = self.ctx.wrap_socket(raw, server_side=True)
            assert c.selected_alpn_protocol() == "h2"
            self.connections += 1
            self.live.append(c)
            h = h2.connection.H2Connection(h2.config.H2Configuration(client_side=False, header_encoding="utf-8"))
            h.initiate_connection()
            c.sendall(h.data_to_send())
            open_ = {}
            while data := c.recv(65535):
                for e in h.receive_data(data):
                    if isinstance(e, h2.events.RequestReceived):
                        open_[e.stream_id] = [dict(e.headers), b""]
                    elif isinstance(e, h2.events.DataReceived):
                        open_[e.stream_id][1] += e.data
                        h.acknowledge_received_data(e.flow_controlled_length, e.stream_id)
                    elif isinstance(e, h2.events.StreamEnded):
                        headers, body = open_.pop(e.stream_id)
                        self.asked.append((headers[":path"], headers, json.loads(body)))
                        code, reason = self.answer(headers[":path"], headers, body)
                        h.send_headers(e.stream_id, [(":status", str(code))], end_stream=not reason)
                        if reason:
                            h.send_data(e.stream_id, json.dumps({"reason": reason}).encode(), end_stream=True)
                c.sendall(h.data_to_send())
        except OSError:
            pass

    def hang_up(self):
        for c in self.live:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.live.clear()


@pytest.fixture
def phones(tmp_path_factory, monkeypatch, apple):
    import httpx
    real, sandbox = Phones(tmp_path_factory.mktemp("a")), Phones(tmp_path_factory.mktemp("b"))
    trust = ssl.create_default_context(cafile=None)
    for p in (real, sandbox):
        trust.load_verify_locations(cadata=(p.trust.get_ca_certs(binary_form=True)[-1]))
    make = httpx.HTTPTransport
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **k: make(verify=trust, **k))
    monkeypatch.setattr(nd, "APNS", {"production": f"https://127.0.0.1:{real.port}", "sandbox": f"https://127.0.0.1:{sandbox.port}"})
    yield real, sandbox
    if nd._ST["apns"] is not None:
        nd._ST["apns"].close()
    real.sock.close()
    sandbox.sock.close()


def test_what_goes_to_apple(tmp_path, phones, apple):
    real, sandbox = phones
    nd.register(tmp_path, A, "apns", TOKEN.upper())
    for i in range(3):
        assert nd.send(tmp_path, A, NOTE) == {"sent": 1, "gone": 0, "failed": 0}
    path, h, body = real.asked[0]
    assert path == "/3/device/" + TOKEN and h["apns-topic"] == "com.propsgrader.ios" and h["apns-push-type"] == "alert" and h["apns-priority"] == "10"
    assert 86000 < int(h["apns-expiration"]) - time.time() <= 86400 and len(h["apns-collapse-id"]) <= 64
    assert body == {"aps": {"alert": {"title": "Pick settled", "body": NOTE["body"]}, "sound": "default", "thread-id": "results"},
                    "path": "/#/picks", "tag": "results-1", "kind": "results"}
    head, claims = signed(h["authorization"].removeprefix("bearer "), apple.public_key())
    assert head == {"alg": "ES256", "kid": "KEYID12345"} and claims["iss"] == "TEAMID1234" and abs(claims["iat"] - time.time()) < 60
    assert real.connections == 1 and len({x[1]["authorization"] for x in real.asked}) == 1 and not sandbox.asked      # one connection, one token
    assert A not in json.dumps([h, body])


def test_the_token_is_renewed_after_50_minutes_not_before(phones, apple):
    now = time.time()
    first = nd._apns_token(now)
    assert nd._apns_token(now + 49 * 60) == first != nd._apns_token(now + 51 * 60)


@pytest.mark.parametrize("answer, what, still", [((410, "Unregistered"), "gone", False), ((410, "ExpiredToken"), "gone", False), ((400, "DeviceTokenNotForTopic"), "gone", False),
                                                 ((429, "TooManyRequests"), "failed", True), ((500, "InternalServerError"), "failed", True),
                                                 ((503, "ServiceUnavailable"), "failed", True), ((403, "InvalidProviderToken"), "failed", True)])
def test_what_apple_answers(tmp_path, phones, answer, what, still):
    phones[0].answer = lambda *a: answer
    nd.register(tmp_path, A, "apns", TOKEN)
    assert nd.send(tmp_path, A, NOTE)[what] == 1 and nd.has(tmp_path, A) is still
    assert len(phones[0].asked) == 1 and not phones[1].asked                       # neither again nor elsewhere


def test_a_phone_of_the_other_address_book_is_found_once_and_kept_there(tmp_path, phones):
    real, sandbox = phones
    real.answer = lambda *a: (400, "BadDeviceToken")
    nd.register(tmp_path, A, "apns", TOKEN, "production")
    assert nd.send(tmp_path, A, NOTE)["sent"] == 1 == len(sandbox.asked)
    assert nd.send(tmp_path, A, NOTE)["sent"] == 1 and len(real.asked) == 1 and len(sandbox.asked) == 2
    sandbox.answer = real.answer                                                   # neither knows it: gone
    assert nd.send(tmp_path, A, NOTE)["gone"] == 1 and not nd.has(tmp_path, A)


def test_a_bad_token_goes_unless_the_other_book_was_only_away(tmp_path, phones):
    phones[0].answer, phones[1].answer = lambda *a: (400, "BadDeviceToken"), lambda *a: (503, "ServiceUnavailable")
    nd.register(tmp_path, A, "apns", TOKEN)
    assert nd.send(tmp_path, A, NOTE)["failed"] == 1 and nd.has(tmp_path, A)
    phones[1].answer = lambda *a: (403, "BadEnvironmentKeyInToken")                # our key is for production only: no more to learn there
    assert nd.send(tmp_path, A, NOTE) == {"sent": 0, "gone": 1, "failed": 0} and not nd.has(tmp_path, A)


def test_a_connection_apple_closed_is_opened_again(tmp_path, phones):
    real, _ = phones
    nd.register(tmp_path, A, "apns", TOKEN)
    assert nd.send(tmp_path, A, NOTE)["sent"] == 1
    real.hang_up()
    time.sleep(0.2)
    assert nd.send(tmp_path, A, NOTE)["sent"] == 1 and real.connections == 2 and len(real.asked) == 2


def test_many_members_share_the_one_connection(tmp_path, phones):
    from concurrent.futures import ThreadPoolExecutor
    for i in range(24):
        nd.register(tmp_path, f"m{i}", "apns", f"{i:064x}")
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda i: nd.send(tmp_path, f"m{i}", NOTE)["sent"], range(24)))
    assert got == [1] * 24 and phones[0].connections <= 2 and len({p for p, _, _ in phones[0].asked}) == 24


def test_without_its_three_values_apple_is_no_way(tmp_path, monkeypatch, apple):
    nd.register(tmp_path, A, "apns", TOKEN)
    assert nd.configured()["apns"] and nd.has(tmp_path, A)
    monkeypatch.delenv("SCOUT_APNS_KEY_ID")
    assert nd.configured() == {"apns": False, "web": True} and not nd.has(tmp_path, A)
    assert nd.send(tmp_path, A, NOTE) == {"sent": 0, "gone": 0, "failed": 0} and nd._ST["apns"] is None


def test_an_unreadable_key_is_a_failure_that_loses_no_device(tmp_path, monkeypatch, apple, capsys):
    monkeypatch.setenv("SCOUT_APNS_KEY", "bm90IGEga2V5")
    nd.register(tmp_path, A, "apns", TOKEN)
    assert nd.send(tmp_path, A, NOTE)["failed"] == 1 and nd.has(tmp_path, A)
    said = capsys.readouterr().err
    assert "bm90" not in said and TOKEN not in said and A not in said


def test_nothing_is_loaded_at_the_start():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-c", "import sys, notify_devices; print([m for m in ('cryptography', 'httpx', 'h2', 'requests') if m in sys.modules])"],
                         capture_output=True, text=True, cwd=server.ROOT if hasattr(server, "ROOT") else os.path.dirname(server.__file__))
    assert out.stdout.strip() == "[]", out.stderr


# ------------------------------------------------------------------------------------------------------------ the member's requests
class Browser:
    def __init__(self, srv, user="u1"):
        self.srv, self.user, self.jar = srv, user, {}

    def ask(self, method, path, body=None, headers=None, origin=True):
        c = http.client.HTTPConnection("127.0.0.1", self.srv["port"], timeout=20)
        h = {"Origin": self.srv["base"]} if origin is True else {"Origin": origin} if origin else {}
        jar = dict(self.jar, **({whop_auth.COOKIE: "good-" + self.user} if self.user else {}))
        h["Cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
        c.request(method, path, body=None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode(), headers={**h, **(headers or {})})
        r = c.getresponse()
        raw = r.read()
        self.sent = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
        for line in self.sent:
            k, _, v = line.split(";")[0].partition("=")
            if k == nd.COOKIE:
                self.jar.pop(k, None)
                if v:
                    self.jar[k] = v
        self.headers = dict(r.getheaders())
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, raw

    def post(self, **body):
        return self.ask("POST", "/api/upgrade/notify-device", body)


def key_of(user):
    return workspace_api.member_key("whop:" + user)


def test_a_browser_registers_and_signs_out(srv):  # noqa: F811
    b, root = Browser(srv), srv["dir"]
    st, doc = b.ask("GET", "/api/upgrade/notify-device")
    assert st == 200 and doc == {"key": nd.public_key(root), "apns": False}
    assert b.post(kind="web", address=web(1)) == (200, {"ok": True, "key": doc["key"]}) and nd.has(root, key_of("u1"))
    [line] = b.sent
    assert {"HttpOnly", "Secure", "SameSite=Lax", "Path=/"} <= set(line.split("; ")) and "Domain" not in line
    held = b.jar[nd.COOKIE]
    assert b.post(kind="web", address=web(2), auto=True)[0] == 200 and b.jar[nd.COOKIE] == held      # the address changed: the same device
    b.user = None                                                                  # the sign-in has long ended: the device still goes
    assert b.ask("GET", "/auth/logout")[0] == 302 and not nd.has(root, key_of("u1")) and nd.COOKIE not in b.jar


def test_after_a_sign_out_only_a_tap_switches_on_again(srv):  # noqa: F811
    b, root = Browser(srv), srv["dir"]
    assert b.post(kind="web", address=web(1), auto=True) == (409, {"error": "ask_again"})
    b.post(kind="web", address=web(1))
    b.user = "u2"                                                                  # another member without a sign-out in between
    assert b.post(kind="web", address=web(1), auto=True) == (409, {"error": "ask_again"})
    assert nd.has(root, key_of("u1")) and not nd.has(root, key_of("u2"))
    assert b.post(kind="web", address=web(1))[0] == 200 and nd.members_with(root) == {key_of("u2")}
    nd.remove(root, member=key_of("u2"))                                           # the push service called it gone; the page comes with a new address
    assert b.post(kind="web", address=web(3), auto=True)[0] == 200 and nd.has(root, key_of("u2"))


def test_switching_off(srv):  # noqa: F811
    b, root = Browser(srv), srv["dir"]
    b.post(kind="web", address=web(1))
    other = Browser(srv, "u2")
    other.jar = dict(b.jar)                                                        # nobody takes away what is not theirs
    assert other.post(remove=True, address=web(1)) == (200, {"ok": True, "removed": False}) and nd.has(root, key_of("u1"))
    assert b.post(remove=True) == (200, {"ok": True, "removed": True}) and not nd.has(root, key_of("u1")) and nd.COOKIE not in b.jar
    b.post(kind="web", address=web(1))
    b.jar.clear()
    assert b.post(remove=True, address=web(1))[1]["removed"] and not nd.has(root, key_of("u1"))


def test_who_may_not(srv, monkeypatch):  # noqa: F811
    b, root = Browser(srv), srv["dir"]
    good = {"kind": "web", "address": web(1)}
    path = "/api/upgrade/notify-device"
    for origin in ("https://evil.example", None):
        assert b.ask("POST", path, good, origin=origin)[0] == 403
    assert b.ask("POST", path, good, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    monkeypatch.setattr(server, "ADMIN_TOKEN", "test-admin-token")
    load = {"X-Load-Test": "test-admin-token"}
    b.user = None
    assert b.ask("POST", path, good, load)[0] == 403 and b.ask("POST", path, good, {**load, "X-Test-Member": "smoke1"})[0] == 403
    assert b.ask("GET", path, headers=load)[0] == 403 and not smoke_ns.active()
    assert b.ask("POST", path, good)[0] in (401, 403)
    b.user = "u1"
    assert b.post(kind="apns", address=TOKEN) == (503, {"error": "not_ready"})     # Apple's three values are missing: the page says off, not on
    assert b.post(kind="web", address={"endpoint": "https://evil.example/aaaaaaaa", "keys": web()["keys"]})[0] == 400
    assert b.post(kind="sms", address="1")[0] == 400 and b.ask("POST", path, b"[]")[0] == 400 and b.ask("POST", path, b"{")[0] == 400
    assert b.ask("POST", path, b"x" * 5000)[0] == 413
    assert not (root / "notify_devices.db").exists()
    codes = [b.post(kind="web", address=web(1))[0] for _ in range(nd.POST_PER_MIN + 2)]
    assert codes[0] == 200 and codes[-1] == 429


def test_a_request_under_way_at_the_sign_out_leaves_nothing(srv, monkeypatch):  # noqa: F811
    monkeypatch.setattr(whop_auth, "session_ended", lambda v: True)
    b = Browser(srv)
    assert b.post(kind="web", address=web(1))[0] == 401 and not nd.has(srv["dir"], key_of("u1"))


def test_the_phone_app(srv, apple):  # noqa: F811
    b = Browser(srv)
    assert b.post(kind="apns", address=TOKEN, env="production") == (200, {"ok": True, "key": None}) and nd.has(srv["dir"], key_of("u1"))
    assert b.ask("GET", "/api/upgrade/notify-device")[1]["apns"] is True


def test_the_switch_and_the_worker(srv, monkeypatch):  # noqa: F811
    b = Browser(srv, None)
    st, body = b.ask("GET", "/sw.js")
    text = body.decode()
    assert st == 200 and b.headers["Cache-Control"] == "no-cache" and b.headers["Content-Type"].startswith("text/javascript")
    events = [x.split("'")[1] for x in text.split("addEventListener(")[1:]]
    assert events == ["push", "notificationclick"] and "caches" not in text and "fetch(" not in text       # it can never serve a page
    assert b"/* ---- web/v3/notify-device.js */" in ui_v3.bundle("member.js") and b"notify-device" not in ui_v3.bundle("member.css")
    monkeypatch.setenv("PUBLIC_URL", "https://member.example")
    assert b.ask("GET", "/sw.js")[:2] == b.ask("GET", "/no-such-page.js")[:2]       # the public address has none
    monkeypatch.delenv("PUBLIC_URL")
    monkeypatch.setenv("SCOUT_NOTIFY", "0")
    assert not nd.on() and not scout_flags.unless_off("SCOUT_NOTIFY")
    assert b.ask("GET", "/sw.js")[:2] == b.ask("GET", "/no-such-page.js")[:2]
    assert b"notify-device.js" not in ui_v3.bundle("member.js")
    b.user = "u1"
    unknown = b.ask("POST", "/api/upgrade/no-such-route", {})
    assert b.post(kind="web", address=web(1)) == unknown
    assert b.ask("GET", "/api/upgrade/notify-device") == b.ask("GET", "/api/upgrade/no-such-route")
