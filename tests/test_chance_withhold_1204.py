"""cw-1204 on the member hub: a held NFL quote whose estimate Sports marked unsupported (q.x.wh) shows no chance anywhere a
member reads it - the record, the index entry (tracking / receipts), the os-3 'Model: x%' label and the card ladder - while
the read revision (computed from the forecast) and every unmarked quote stay byte-identical. SCOUT_CHANCE_WITHHOLD=0 rolls
the hub side back. Live case: Shedeur Sanders pass_yds PrizePicks 202.5, Under 86.1%, proj 115.9 (2026-12-03 board)."""
import json
from datetime import datetime, timezone

import pytest

import workspace_sports as ws

UE = {"b": "unsupported", "t": "Held: the model rates this player outside the range it was tested on", "v": "ue-1204"}
ROLE = {"b": "role_low", "t": "Held: the line is more than double the projection", "v": "rg-1203"}


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.delenv("SCOUT_CHANCE_WITHHOLD", raising=False)


def _rec(x, o=(1, 1), lg="nfl"):
    q = {"p": "prizepicks", "r": "offer:prizepicks:1", "l": 202.5, "o": list(o), "f": "f1", "g": 1, "x": dict(x)}
    m = {"k": "ev|pl|pass_yds|full_game", "e": "ev", "pid": "nfl:player:espn:4432762", "n": "Shedeur Sanders",
         "st": "pass_yds", "mk": None}
    doc = {"fc": {"f1": {"m": "sm-1", "po": 0.139206, "pu": 0.860794, "pp": 0.0, "mu": 115.88414}},
           "events": {"ev": {"start_utc": "2099-12-06T18:00:00Z"}}}
    return ws.record_of(lg, doc, m, q, {})


def _pcts(o):
    """Every number in (0, 1) under a chance-like key anywhere in the structure."""
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("p_side", "p_over", "p_under", "p_push", "po", "pu", "pp", "model_p") and isinstance(v, float):
                out.append((k, v))
            out += _pcts(v)
    elif isinstance(o, list):
        for v in o:
            out += _pcts(v)
    return out


def test_marked_hold_carries_no_chance():
    rec, x = _rec(dict(UE, wh="cw-1204"))
    s = rec["scout"]
    assert s["side"] is None and s["grade"] is None and s["units"] is None
    assert s["chance_withheld"] is True and s["hold"]["short"] == "Outside tested range"
    assert s["hold"]["reason"] == UE["t"] and s["projection"] == 115.88414          # the projection stays
    assert _pcts(rec) == [] and x["po"] is None and x["pu"] is None and x["pp"] is None and x["wh"] == 1
    assert "offer_fact" not in s and "shown" not in s


def test_os3_model_label_is_not_built_from_a_withheld_chance():
    """Only Over offered while the model favours Under: unmarked, os-3 prints 'Model: Under 86.1%'; marked, nothing."""
    plain, _ = _rec(ROLE, o=(1, 0))
    assert "86.1%" in plain["scout"]["offer_fact"]["label"]
    rec, _ = _rec(dict(ROLE, wh="cw-1204"), o=(1, 0))
    assert "offer_fact" not in rec["scout"] and _pcts(rec) == []


def test_read_rev_and_unmarked_quotes_are_unchanged():
    a, xa = _rec(ROLE)
    b, xb = _rec(dict(ROLE, wh="cw-1204"))
    assert a["scout"]["read_rev"] == b["scout"]["read_rev"]             # tracked picks see no 'read changed'
    assert a["scout"]["p_under"] == 0.860794 and "chance_withheld" not in a["scout"] and "wh" not in xa


def test_rollback_reads_the_marker_as_absent(monkeypatch):
    monkeypatch.setenv("SCOUT_CHANCE_WITHHOLD", "0")
    a, xa = _rec(ROLE)
    b, xb = _rec(dict(ROLE, wh="cw-1204"))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True) and xa == xb


def test_a_shown_side_is_never_withheld():
    """The marker only acts on a held quote (Sports stamps it on holds only; a stray one on a side is ignored)."""
    rec, x = _rec({"v": "cf-2", "ln": "under", "gr": "Lean", "wh": "cw-1204"})
    assert rec["scout"]["side"] == "under" and rec["scout"]["p_side"] == 0.860794 and x["po"] == 0.139206


def test_tracking_a_withheld_line_is_refused_without_printing_a_chance(monkeypatch):
    rec, x = _rec(dict(UE, wh="cw-1204"))
    x["rec"] = json.dumps(rec)
    now = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)
    snap = {"index": {("prizepicks", x["rid"]): x}, "feeds": {"prizepicks": {"state": "ok"}}, "at": now.timestamp()}
    monkeypatch.setattr(ws, "snapshot", lambda srv, lg: snap)
    leg = {"book": "prizepicks", "row_id": x["rid"], "side": "under", "line": 202.5, "rev": x["rev"],
           "read_rev": x["read_rev"], "shown_p": 0.860794}
    res = ws.check_leg(None, leg, "nfl", now)
    assert res["ok"] is False
    texts = " ".join(p.get("text") or p.get("message") or json.dumps(p) for p in res["problems"])
    assert "cannot be tracked" in texts and "%" not in texts
    assert res["current"]["p_side"] is None and res["_ev"]["p"] is None
