"""Published market sheets expire on current board identity and individual terms."""
import json
import time
from types import SimpleNamespace

import pytest

import server
import workspace_books as wb
import workspace_live_prices as live
import workspace_markets as wm
import workspace_sports as ws
from gradecore import market_tools as mt


@pytest.fixture
def run(monkeypatch):
    state = SimpleNamespace(at=int(time.time()), builds=0, sports={})
    state.snap = dict(gen=1, index={("fanduel", "p"): {}}, body=b"published", feeds={},
                      etags=dict(primary='"P"', view='"V"', more='"M"'))
    monkeypatch.setattr(ws, "_SNAP", {"nba": state.snap})
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0])
    monkeypatch.setattr(wm, "_log", lambda doc: None)
    monkeypatch.setattr(live, "suffix", lambda *a: ())
    monkeypatch.setattr(time, "time", lambda: state.at)
    monkeypatch.setenv("SCOUT_EDGE_OPEN", "1")

    def build(_srv):
        state.builds += 1
        return {"number": state.builds, "sports": state.sports}
    monkeypatch.setattr(wm, "build", build)

    def read(view=True):
        code, data = wm.shared(server, view=view)
        assert code == 200
        return json.loads(data)["number"]
    state.read = read
    return state


@pytest.mark.parametrize("part", ["primary", "view", "more"])
def test_only_a_new_tag_costs_a_new_build_even_on_an_open(run, part):
    assert run.read() == 1
    run.snap.update(gen=2, body=b"rebuilt wrapper")
    assert run.read() == run.read(False) == 1
    run.snap["etags"][part] = '"replacement"'
    assert run.read() == run.read(False) == 2
    run.snap["etags"][part] = None       # a retained part loses its source tag
    assert run.read(False) == 3


@pytest.mark.parametrize("event", ["empty", "offline", "withdrawal"])
def test_empty_or_superseded_publications_win_while_the_old_sheet_is_warm(run, event):
    assert run.read() == 1
    if event == "empty":
        run.snap["index"] = {}
    elif event == "offline":
        run.snap["feeds"] = {"fanduel": {"state": "unavailable"}}
    else:
        run.snap["body"] = None
    assert run.read() == run.read(False) == 2


def test_untagged_board_falls_back_to_its_actual_revision(run):
    run.snap["etags"] = {}
    assert run.read() == run.read() == 1
    run.snap.update(gen=2, body=b"replacement")
    assert run.read() == 2


@pytest.mark.parametrize("kind", ["consensus", "quote", "pair", "lock", "kickoff"])
def test_positive_rows_expire_at_the_first_limit_for_page_and_slip(run, kind):
    row = dict(start_utc=wb._iso(run.at + 700), seen_at=wb._iso(run.at - 5))
    section = "ev"
    if kind == "pair":
        section = "arbitrage"
        row["legs"] = [dict(seen_at=wb._iso(run.at - age)) for age in (10, mt.ARB_MAX_AGE_S - 9)]
    elif kind == "quote":
        row["seen_at"] = wb._iso(run.at - mt.EV_STALE_S + 9)
    else:
        field = {"kickoff":"start_utc", "consensus":"consensus_until", "lock":"lock_utc"}[kind]
        row[field] = wb._iso(run.at + 9)
    run.sports = {"nba": {section: [row]}}
    assert run.read() == 1
    run.at += 8
    assert run.read(False) == 1
    run.at += 1
    run.sports = {}
    assert run.read() == run.read(False) == 2


def test_sports_service_tags_are_per_payload_with_identity_and_gzip_revalidation():
    from sports import service

    def send(payload, **headers):
        req = SimpleNamespace(command="GET", _member_ok=True, headers=headers, path="/api/sports/board",
                              _send_raw=lambda code, body, kind, h, cache: (code, h.get("ETag")))
        return service.Handler._send(req, 200, payload)
    payload = b"board" * 220
    code, identity = send(payload)
    assert code == 200 and identity
    code, compressed = send(payload, **{"Accept-Encoding": "gzip"})
    assert code == 200 and compressed != identity and compressed.endswith('-gz"')
    assert send(payload, **{"If-None-Match": compressed}) == (304, identity)
    assert send(payload + b"new")[1] != identity
    assert send(b"{}") == (200, None)
