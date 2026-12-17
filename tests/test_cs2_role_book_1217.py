"""Role changes apply to the underlying CS2 headshot model at all thresholds."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

import workspace_api as api
import workspace_books as wb
import workspace_market_edge as wme
from tests.test_audit_esports_1105 import _cs2_row


def case(monkeypatch, *, role=True, prop="hs"):
    row = dict(_cs2_row(11.52, 4., 13.5, prop), nick="role-example", scope="12", proj=11.52, grade="A-", units=.5,
               units_model=.5, awp_src="Role change: AWPer to rifle" if role else "HLTV recent", higher=1., lower=1.,
               team_name="Team", opp_name="Opponent", book="underdog", match_id="hltv:1",
               start="2099-11-04T15:00:00+00:00", graded_at="2099-11-03T15:00:00+00:00")
    rec = api.record_of(row)
    srv = SimpleNamespace(BOARD={"L1": row})
    snap = {"index": {("underdog", "L1"): row}}
    monkeypatch.setattr(api, "_history", lambda *a, **k: {"ser": [{"value": 14}, {"value": 15}]})
    return row, rec, srv, snap


def derived(row, rec, srv, snap, line, pid, read=None):
    opt = {"offered": True, "price": 1.95, "payout": 1.95}
    return wb.derive(pid or "dabble", "Book", "pickem", "cs2", [rec], line, opt, opt, 100., 100., "new",
                     read=read or wb.reader(srv, "cs2", snap),
                     dfs=wb._dfs_board_row(srv, "cs2", snap) if pid else None)


@pytest.mark.parametrize("pid", ["dabble", "sleeper", None])
@pytest.mark.parametrize("line", [12.5, 13.5, 14.5])
def test_held_headshot_also_held_on_extra_books(monkeypatch, pid, line):
    x, b, srv, snap = case(monkeypatch)
    saved = deepcopy((x, b))
    r = derived(x, b, srv, snap, line, pid)
    s = r["scout"]
    assert s.get("chance_withheld") is True
    assert s["hold"] == b["scout"]["hold"]
    assert all(s.get(a) is None for a in ("side", "grade", "p_over", "p_under", "p_push", "p_side", "projection"))
    assert not s.get("units_model") and not s.get("units") and not s.get("line_chance")
    assert not r["extra"]["line_chance"] and not r["offer"]["slip"]
    assert r["offer"]["line"] == line and r["history"]["l10"]["over"] == (1 if line == 14.5 else 2)
    if line != 13.5:
        assert s["forecast_at"] is None and s["read_rev"] != b["scout"]["read_rev"]
    assert wme._fact(r) == {"t": r["offer"]["seen_at"], "h": "Role change"}
    assert saved == (x, b)


def test_no_distribution_read_and_no_fallback_reader_bypass(monkeypatch):
    x, b, srv, snap = case(monkeypatch)
    assert wb.chance_of(srv, "cs2", x, 14.5) is None
    def custom(*_):
        return {"side": "under", "p_side": .76, "p_under": .76}, {"avg": 14.5}

    r = derived(x, b, srv, snap, 14.5, "dabble", read=custom)
    assert r["scout"]["hold"] == b["scout"]["hold"] and r["scout"]["p_side"] is None
    assert not r["extra"]["line_chance"] and r["history"]["avg"] == 14.5


@pytest.mark.parametrize("role,prop", [(False, "hs"), (True, "kills")])
def test_unaffected_esports_read_kept(monkeypatch, role, prop):
    x, b, srv, snap = case(monkeypatch, role=role, prop=prop)
    r = derived(x, b, srv, snap, 14.5, "dabble")
    assert r["scout"]["side"] == "under"
    assert r["scout"]["p_side"] == pytest.approx(.772)
    assert r["extra"]["line_chance"]
