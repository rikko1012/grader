"""hardrock-1210: Hard Rock Bet is default OFF again on the esports server (SCOUT_BOOK_HARDROCK left server.DEFAULT_ON).

books-on-1209 turned it on by default, but the sports service never collected one Hard Rock line: its own provider state
(/api/sports/admin/ops, read 2026-12-10) says last_ok_at null, failures 2, last_error "HTTP 403 from
api.hardrocksportsbook.com", blocked true - while the identical request answered 200 from the owner's machine on
2026-12-09 22:28Z. A refusal by the requester's address is never routed around, so no member page lists the book:
not /me extra_books (the board's book toggle and the Sportsbooks page both read it), not the book-board route, not a
card's book lines. Render SCOUT_BOOK_HARDROCK=1 (with SPORTS_HARDROCK=1 on scout-sports-api) restores books-on-1209
exactly. The sports side's own flag tests are sports/tests/test_hardrock_1209.py."""
import json
from pathlib import Path

import pytest

import book_providers as bp
import server

ROOT = Path(__file__).resolve().parents[1]
BOOKS_ON_1209 = tuple(server.DEFAULT_ON) + ("SCOUT_BOOK_HARDROCK",)      # the default list as shipped in rel-1209e


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    import os
    for k in list(os.environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k)
    bp.reset()
    yield
    bp.reset()


def _running(monkeypatch, **over):
    """The running server's flag state (server.apply_default_flags) plus Render overrides."""
    env = dict(over)
    server.apply_default_flags(env)
    for k, v in env.items():
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.setenv(k, v)
    bp.reset()


def _books_on_1209(monkeypatch):
    env = {}
    for k in BOOKS_ON_1209:
        env.setdefault(k, "1")
    for k, v in env.items():
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.setenv(k, v)
    bp.reset()


def test_hardrock_is_no_longer_default_on_and_its_config_says_why():
    assert "SCOUT_BOOK_HARDROCK" not in server.DEFAULT_ON
    for k in ("SCOUT_BOOK_DRAFTKINGS", "SCOUT_BOOK_UNIBET_AU", "SCOUT_BOOK_BOVADA", "SCOUT_BOOK_FANDUEL",
              "SCOUT_BOOK_BETRIVERS"):
        assert k in server.DEFAULT_ON, k                                      # the other sportsbooks are untouched
    p = bp.providers()["hardrockbet"]
    assert p["flag"] == "SCOUT_BOOK_HARDROCK" and "default_flag" not in p     # nothing else can switch it on
    why = p["default_off"]
    assert "403" in why and "api.hardrocksportsbook.com" in why and "last_ok_at null" in why and "never worked around" in why
    assert "SPORTS_HARDROCK=1" in why and "SCOUT_BOOK_HARDROCK=1" in why
    assert "token" not in why.lower() and "dsn" not in why.lower()


def test_default_running_server_lists_no_hard_rock_anywhere_a_member_looks(monkeypatch):
    import workspace_api
    _running(monkeypatch)
    assert "hardrockbet" not in bp.enabled_ids() and not bp.enabled("hardrockbet")
    feats = bp.features() or []
    assert "hardrockbet" not in [f["id"] for f in feats]
    me = json.dumps(workspace_api._extra_books())                            # /me: the book toggle + the Sportsbooks page
    assert "hardrockbet" not in me and "Hard Rock" not in me
    assert {"fanduel", "betrivers", "draftkings", "unibet_au", "bovada"} <= set(bp.enabled_ids())


def test_book_board_route_is_the_unknown_route_answer_when_off(monkeypatch):
    import workspace_api
    _running(monkeypatch)
    monkeypatch.setattr(workspace_api, "_sport_q", lambda h, srv, q: "nfl")   # a member who sees NFL
    sent = {}

    class H:
        def send(self, st, body, *a):
            sent["st"], sent["body"] = st, body
    workspace_api.get_book_board(H(), None, {"book": "hardrockbet", "sport": "nfl"}, None, None, "x")
    assert sent == {"st": 404, "body": {"error": "not found"}}


def test_render_one_restores_books_on_1209_byte_for_byte(monkeypatch):
    _books_on_1209(monkeypatch)
    ids, feats = bp.enabled_ids(), json.dumps(bp.features(), sort_keys=True)
    for k in list(__import__("os").environ):
        if k.startswith(("SCOUT_BOOK_", "SCOUT_DFS_")):
            monkeypatch.delenv(k)
    _running(monkeypatch, SCOUT_BOOK_HARDROCK="1")
    assert "hardrockbet" in bp.enabled_ids()
    assert bp.enabled_ids() == ids and json.dumps(bp.features(), sort_keys=True) == feats
    hr = [f for f in bp.features() if f["id"] == "hardrockbet"][0]
    assert hr["label"] == "Hard Rock Bet" and hr["kind"] == "sportsbook" and hr["sports"] == ["nfl"]
    assert "default_off" not in json.dumps(bp.features())                    # the evidence note never reaches a member page


def test_flag_off_and_unset_are_the_same_server(monkeypatch):
    _running(monkeypatch)
    unset = (bp.enabled_ids(), json.dumps(bp.features(), sort_keys=True))
    _running(monkeypatch, SCOUT_BOOK_HARDROCK="0")
    assert (bp.enabled_ids(), json.dumps(bp.features(), sort_keys=True)) == unset


def test_landing_and_seo_copy_never_name_hard_rock():
    files = sorted(ROOT.glob("web/landing*.*")) + sorted(ROOT.glob("web/v3/landing*.*")) + [ROOT / "seo.py"]
    files = [p for p in files if p.is_file()]
    assert ROOT / "seo.py" in files and any(p.name == "landing.html" for p in files)     # the glob still finds the pages
    for p in files:
        assert "hard rock" not in p.read_text(encoding="utf-8", errors="replace").lower(), str(p.relative_to(ROOT))
