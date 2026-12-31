"""Cold startup on both services. All requests end at this test's in-memory opener."""
import io
import threading
from types import SimpleNamespace
import urllib.error

import pytest

import workspace_sports as ws


PRIVATE = "http://sports.invalid:10000"
PUBLIC = "https://ingress.invalid"
BOARD = "/api/sports/board"
QUERY = {"league": "nba", "part": "primary"}


class Routes:
    now = 1000.
    private = "refused"
    public = 502
    headers = None

    def __init__(self):
        self.seen = []

    def open(self, req, timeout):
        assert req.get_method() == "GET" and req.data is None
        assert req.get_header("Authorization") == "Bearer test"
        assert timeout == 4
        private = req.full_url.startswith(PRIVATE + "/")
        assert private or req.full_url.startswith(PUBLIC + "/")
        self.seen.append((private, req.selector, req.get_header("If-none-match")))
        code = self.private if private else self.public
        if callable(code):
            code = code()
        if code == "refused":
            raise urllib.error.URLError(ConnectionRefusedError())
        if code == "slow":
            raise TimeoutError()
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "failed", self.headers or {}, io.BytesIO(b"{}"))
        body = io.BytesIO(b'{"ok":true}')
        body.headers = self.headers or {"ETag":'"current"', "Content-Type":"application/json; charset=utf-8"}
        body.status = code
        return body

    def read(self, path=BOARD, query=QUERY, tag=None):
        return ws._service(None, path, query, tag, 4)[0]

    def outage(self):
        assert self.read() == 502
        assert [private for private, *_ in self.seen] == [True, False]
        assert ws.transport_status()["mode"] == "public"
        self.seen.clear()


@pytest.fixture
def routes(monkeypatch):
    ws.reset()
    r = Routes()
    monkeypatch.setattr(ws, "time", SimpleNamespace(time=lambda: r.now))
    monkeypatch.setattr(ws, "internal_base", lambda: PRIVATE)
    monkeypatch.setattr(ws, "_token", lambda srv: ("test", PUBLIC))
    monkeypatch.setattr(ws.urllib.request, "urlopen", r.open)
    yield r
    ws.reset()


@pytest.mark.parametrize("path,query", [(BOARD, QUERY), ("/api/sports/newsports/board", {"sport":"nhl"}),
                                         ("/api/sports/expansion/board", {"sport":"soccer"})])
def test_next_real_board_read_can_recover_after_gateway_502(routes, path, query):
    routes.outage()
    routes.private = 200
    routes.now += 9
    assert routes.read(path, query) == 502
    routes.now += 1
    assert routes.read(path, query, '"prior"') == 200
    assert [x[0] for x in routes.seen] == [False, True]
    assert routes.seen[0][1] == routes.seen[1][1] and routes.seen[1][2] == '"prior"'
    assert ws.transport_status()["mode"] == "private" and ws.transport_status()["internal_ok"] == 1


@pytest.mark.parametrize("code,headers", [(200, {}), (401, {}), (403, {}), (429, {}), (500, {}),
                                            (502, {"Content-Type":"application/problem+json"}),
                                            (502, {"Retry-After":"120"}), (503, {}), (504, {})])
def test_public_answers_do_not_shorten_the_private_hold(routes, code, headers):
    routes.public, routes.headers = code, headers
    assert routes.read() == code
    routes.private = 200
    routes.now += 299
    assert routes.read() == code
    assert [x[0] for x in routes.seen] == [True, False, False]
    routes.now += 1
    assert routes.read() == 200 and routes.seen[-1][0]


def test_later_public_reply_cancels_early_try(routes):
    routes.outage()
    routes.now += 4
    routes.public = 429
    assert routes.read() == 429
    routes.now += 11
    routes.private = 200
    assert routes.read() == 429 and not any(x[0] for x in routes.seen)


@pytest.mark.parametrize("answer", [401, 403, 429, 500, 502, 503, "refused", "slow"])
def test_early_try_is_one_request_and_cannot_switch_on_error(routes, answer):
    routes.outage()
    routes.now += 12
    routes.private = answer
    if isinstance(answer, int):
        assert routes.read() == answer
    else:
        with pytest.raises(ws.Down):
            routes.read()
    assert len(routes.seen) == 1 and routes.seen[0][0]
    assert ws.transport_status()["mode"] == "public"
    routes.now += 4
    assert routes.read() == 502 and not routes.seen[-1][0]


def test_concurrent_readers_get_one_private_turn_no_extra_call(routes):
    routes.outage()
    routes.now += 12
    entered, release = threading.Event(), threading.Event()
    result = []

    def wait():
        entered.set()
        assert release.wait(3)
        return 200

    routes.private = wait
    leader = threading.Thread(target=lambda: result.append(routes.read()))
    leader.start()
    try:
        assert entered.wait(1)
        for _ in range(5):
            assert routes.read() == 502
    finally:
        release.set()
        leader.join(3)
    assert result == [200] and [x[0] for x in routes.seen] == [True] + [False] * 5
    assert ws.transport_status()["mode"] == "private"


def test_validation_admin_post_and_access_refusal_cannot_use_the_turn(routes, monkeypatch):
    import server
    routes.outage()
    routes.private = 200
    routes.now += 12
    for path in ("/api/sports/picks/check", "/api/sports/admin/ops", "/api/sports/board-extra"):
        assert routes.read(path, {}) == 502
    assert [x[0] for x in routes.seen] == [False] * 3
    routes.seen.clear()
    posted = []
    h = SimpleNamespace(path="/api/slip_studio/submit", headers={"Content-Length":"2"}, cookie=lambda name: None,
                        studio_post=lambda p, n: posted.append((p, n)))
    server.Handler._do_post(h)
    assert posted == [(h.path, 2)] and not routes.seen
    monkeypatch.setattr(ws, "_hook", lambda *a: (403, {}, None, {}))
    with pytest.raises(ws.Down, match="403"):
        ws.call(None, BOARD, QUERY)
    assert not routes.seen
    assert routes.read() == 200 and routes.seen[-1][0]


def test_conditional_304_is_only_a_route_success_with_a_real_etag(routes):
    routes.outage()
    routes.now += 15
    routes.private = 304
    assert ws._service(None, BOARD, QUERY, '"prior"', 4) == (304, None, '"prior"')
    assert ws.transport_status()["mode"] == "private"
    assert len(routes.seen) == 1 and routes.seen[0][2] == '"prior"'


def test_early_200_from_a_non_api_page_is_not_a_recovery(routes):
    routes.outage()
    routes.now += 15
    routes.private, routes.headers = 200, {"Content-Type":"text/html"}
    routes.read()
    assert ws.transport_status()["mode"] == "public"


def test_two_refused_connections_can_recover_at_the_next_due_read(routes):
    routes.public = "refused"
    with pytest.raises(ws.Down):
        routes.read()
    routes.now += 11
    routes.private = 200
    assert routes.read() == 200 and [x[0] for x in routes.seen] == [True, False, True]


def test_public_rate_limit_during_early_try_wins_over_late_success(routes):
    routes.outage()
    routes.now += 12
    entered, release = threading.Event(), threading.Event()

    def wait():
        entered.set()
        assert release.wait(3)
        return 200

    routes.private = wait
    leader = threading.Thread(target=routes.read)
    leader.start()
    try:
        assert entered.wait(1)
        routes.public = 429
        assert routes.read() == 429
    finally:
        release.set()
        leader.join(3)
    assert ws.transport_status()["mode"] == "public"
    routes.now += 20
    assert routes.read() == 429 and [x[0] for x in routes.seen] == [True, False, False]


def test_disabling_internal_transport_always_wins(routes, monkeypatch):
    routes.outage()
    routes.now += 12
    routes.private = routes.public = 200
    monkeypatch.setattr(ws, "internal_base", lambda: "")
    assert routes.read() == 200 and not routes.seen[0][0]
    assert ws.transport_status()["state"] == "off"


@pytest.mark.parametrize("denial", [401, 403, 429, 451])
@pytest.mark.parametrize("private", [True, False])
def test_denials_rule_out_early_switch_for_this_outage(routes, denial, private):
    routes.outage()
    if private:
        routes.now += 11
        routes.private = denial
    else:
        routes.public = denial
    assert routes.read() == denial
    routes.private, routes.public = 200, 502
    routes.now += 15
    assert routes.read() == 502
    routes.now += 15
    assert routes.read() == 502
    assert ws.transport_status()["mode"] == "public"
