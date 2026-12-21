"""arch-1 NBA / NFL member answer (archive_sports.py) over the sports service's stored history (sports/api_archive.py, faked here):
the chance trail only when it verifies against the chance the row prints, sportsbooks in the first-to-move comparison, a held
row shows no chance, a failed service read is a 503 (never data)."""
import json

import pytest

import archive_sports as S
import workspace_sports as ws


def _rec(p_side=0.47 / 1.0, side="under", hold=None, model="m-1", platform="prizepicks", shown=None):
    sc = {"side": side, "p_side": p_side, "p_over": None, "p_under": None, "grade": "B" if not hold else None, "hold": hold,
          "model_version": model}
    if shown:
        sc["shown"] = shown
    return {"offer": {"platform": platform, "offer_id": "pp:1"}, "player": {"name": "Karl-Anthony Towns", "id": "nba:player:1"},
            "market": {"stat": "points", "stat_label": "Points", "period": "full_game", "period_label": "Full game", "line_type": "standard"},
            "event": {"id": "nba:espn:1", "start_utc": "2026-10-23T23:00:00Z", "lock_utc": "2026-10-23T23:00:00Z"}, "scout": sc}


def _x(rec, line=22.5):
    return {"e": "nba:espn:1", "pid": "nba:player:1", "st": "points", "scope": "full_game", "l": line, "rev": "r1", "read_rev": "rr",
            "rec": json.dumps(rec).encode()}


DOC = {"series": [
    {"platform": "prizepicks", "kind": "app", "variant": "standard", "opened": {"at": "2026-10-23T12:00:00Z", "line": 20.5}, "moves": 2,
     "points": [{"at": "2026-10-23T12:00:00Z", "line": 20.5, "kind": "open"}, {"at": "2026-10-23T12:30:00Z", "line": 21.5, "kind": "move"},
                {"at": "2026-10-23T13:30:00Z", "line": 22.5, "kind": "move"}]},
    {"platform": "fanduel", "kind": "book", "variant": "standard", "opened": {"at": "2026-10-23T11:00:00Z", "line": 20.5}, "moves": 1,
     "points": [{"at": "2026-10-23T11:00:00Z", "line": 20.5, "kind": "open", "over": {"price": 1.91}},
                {"at": "2026-10-23T12:10:00Z", "line": 21.5, "kind": "move", "over": {"price": 1.95}}]}],
    "forecasts": [{"at": "2026-10-23T12:02:00Z", "line": 20.5, "side": "over", "p_over": 0.56, "p_under": 0.44, "p_push": 0.0, "model": "m-1"},
                  {"at": "2026-10-23T12:32:00Z", "line": 21.5, "side": "over", "p_over": 0.51, "p_under": 0.49, "p_push": 0.0, "model": "m-1"},
                  {"at": "2026-10-23T12:40:00Z", "line": 21.5, "side": "over", "p_over": 0.52, "p_under": 0.48, "p_push": 0.0, "model": "old"},
                  {"at": "2026-10-23T13:32:00Z", "line": 22.5, "side": "under", "p_over": 0.53, "p_under": 0.47, "p_push": 0.0, "model": "m-1"}],
    "complete": True}


@pytest.fixture
def svc(monkeypatch):
    calls = []

    def call(srv, path, query=None, **k):
        calls.append((path, query))
        return DOC, None
    monkeypatch.setattr(ws, "call", call)
    return calls


def test_verified_trail_books_and_first_to_move(svc):
    st, doc = S.build(None, "nba", _x(_rec()))
    assert st == 200 and svc[0][0] == "/api/sports/archive" and svc[0][1]["player"] == "nba:player:1"
    assert doc["chance_available"]
    pp = doc["apps"][0]
    assert pp["selected"] and [(c["line"], c["side"], c["p"]) for c in pp["chance"]] == [(20.5, "over", 0.56), (21.5, "over", 0.51), (22.5, "under", 0.47)]
    assert doc["books"]["available"] and doc["books"]["series"][0]["platform"] == "fanduel"
    assert doc["books"]["series"][0]["chance"] == [{"at": "2026-10-23T12:02:00Z", "line": 20.5, "side": "over", "p": 0.56},
                                                   {"at": "2026-10-23T12:32:00Z", "line": 21.5, "side": "over", "p": 0.51}]
    # review #4: no read gap is bounded on the sports service - PrizePicks has no stored reading at 20.5 after FanDuel's 12:10
    # move, so nobody is named
    assert doc["first_to_move"] is None
    assert doc["now"]["p"] == 0.47 and doc["events"][0]["at"] == "2026-10-23T13:30:00Z"
    body = json.dumps(doc).lower()
    assert "sharp" not in body and "hit rate" not in body


def test_no_trail_when_the_printed_chance_does_not_verify(svc):
    st, doc = S.build(None, "nba", _x(_rec(p_side=0.455)))         # a display layer between the forecast and the print
    assert st == 200 and not doc["chance_available"] and all(a["chance"] == [] for a in doc["apps"])
    assert doc["now"]["p"] == 0.455                                 # the row's own print is still the right-most point


def test_held_row_shows_no_chance(svc):
    st, doc = S.build(None, "nba", _x(_rec(p_side=None, side=None, hold={"label": "No grade"})))
    assert st == 200 and doc["now"] is None and not doc["chance_available"]


def test_service_down_is_503(monkeypatch):
    def down(*a, **k):
        raise ws.Down("no answer")
    monkeypatch.setattr(ws, "call", down)
    assert S.build(None, "nba", _x(_rec())) == (503, {"error": "archive_unavailable"})


def test_other_tabs_say_so(monkeypatch):
    sent = []

    class H:
        def send(self, st, body, headers=None):
            sent.append((st, body))
    monkeypatch.setattr(S, "_row", lambda srv, lg, q: _x(_rec()))
    S.handle(H(), None, {"book": "prizepicks", "id": "pp:1"}, "nba", "calls", None, {"line": 60})
    assert sent[0][0] == 200 and sent[0][1]["available"] is False and "hit rate" not in sent[0][1]["reason"].lower()


def test_first_to_move_needs_a_reading_at_the_old_line(monkeypatch):
    """review #4: FanDuel moved at 12:10; PrizePicks was read at its old 20.5 at 12:20 (a payout change) and moved at 12:30 -
    FanDuel moved first, provably."""
    import copy
    doc2 = copy.deepcopy(DOC)
    doc2["series"][0]["points"].insert(1, {"at": "2026-10-23T12:20:00Z", "line": 20.5, "kind": "payout"})
    monkeypatch.setattr(ws, "call", lambda srv, path, query=None, **k: (doc2, None))
    st, doc = S.build(None, "nba", _x(_rec()))
    f = doc["first_to_move"]
    assert f["platform"] == "fanduel" and f["toward"] == "over" and f["followed"][0]["platform"] == "prizepicks"
    assert f["followed"][0]["lag_s"] == 1200
