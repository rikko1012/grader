"""A stand-in for Google on 127.0.0.1 (tests of genie_ai.py). `reply` is what it does with a request; no test reaches the internet."""
import http.client
import json
import socket
import threading
import time

import genie_ai

KEY = "test-only-not-a-key-0123456789"


def said(text, finish="STOP", **part):
    """Google's answer around the model's own text."""
    return json.dumps({"candidates": [{"content": {"role": "model", "parts": [dict(part, text=text)]}, "finishReason": finish}]}).encode()


def topics(*names, side=None):
    return said(json.dumps({"topics": list(names), "side": side}))


def http_bytes(body, status=200, head=()):
    lines = [f"HTTP/1.1 {status} X", "Content-Type: application/json", f"Content-Length: {len(body)}", *head]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


class Stub:
    def __init__(self):
        self.requests, self.now, self.most, self.lock = [], 0, 0, threading.Lock()
        self.reply = lambda c, req: c.sendall(http_bytes(topics("projection")))
        self.s = socket.create_server(("127.0.0.1", 0), backlog=256)
        self.port, self.open = self.s.getsockname()[1], True
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while self.open:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            threading.Thread(target=self.one, args=(c,), daemon=True).start()

    def one(self, c):
        with self.lock:
            self.now += 1
            self.most = max(self.most, self.now)
        try:
            c.settimeout(20)
            got = b""
            while b"\r\n\r\n" not in got:
                part = c.recv(65536)
                if not part:
                    return
                got += part
            head, _, body = got.partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            headers = {k.lower(): v for k, v in (x.split(": ", 1) for x in lines[1:])}
            while len(body) < int(headers.get("content-length", 0)):
                body += c.recv(65536)
            req = {"line": lines[0], "headers": headers, "body": json.loads(body)}
            with self.lock:
                self.requests.append(req)
            self.reply(c, req)
        except OSError:
            pass
        finally:
            with self.lock:                       # before the close, so the next caller is never counted beside this one
                self.now -= 1
            c.close()

    def close(self):
        self.open = False
        self.s.close()

    def install(self, monkeypatch):
        genie_ai.reset()
        monkeypatch.setenv("SCOUT_GENIE", "1")
        monkeypatch.setenv("GEMINI_API_KEY", KEY)
        for k in ("SCOUT_GENIE_AI", "GEMINI_MODEL", "SCOUT_GENIE_AI_TIMEOUT", "SCOUT_GENIE_AI_DAY", "SCOUT_GENIE_AI_MEMBER_DAY"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setattr(genie_ai, "_connect", lambda timeout: http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout))
        return self


def wait_free(seconds=8):
    """Every slot given back: a cut call keeps its slot until its thread has ended."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if genie_ai._SLOTS._value == genie_ai.AT_ONCE:
            return True
        time.sleep(0.02)
    return False
