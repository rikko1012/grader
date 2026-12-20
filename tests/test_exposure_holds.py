"""CS2 same-team exposure must track the current eligible pool before ranking."""
import pytest

import letter_containment as lc
import server
import units_all
import workspace_api as api


def slate():
    return [dict(prop="kills" if i < 5 else "hs", player=f"p{i}", team="A", matchup="A vs B",
                 start="2026-12-20T18:00:00Z", grade="B", model_grade="B", side="Under",
                 p=.65 - i * .007, units=.5) for i in range(9)]


def setup_cap(monkeypatch, enabled=True):
    monkeypatch.setenv("CS2_CAP_ELIGIBLE_ONLY", "1" if enabled else "0")
    monkeypatch.setattr(lc, "state", lambda sport: dict(contained=False, stats=["kills"]))


def test_old_cap_reproduction(monkeypatch):
    setup_cap(monkeypatch, False)
    rows = slate()
    server._cap_same_result(rows)
    assert [x["units"] for x in rows[5:]] == [.5, 0, 0, 0]
    assert rows[-1]["cap_n"] == 9


def test_held_kills_never_displace_eligible_headshots(monkeypatch):
    setup_cap(monkeypatch)
    rows = slate()
    saved = [dict(r) for r in rows]
    server._cap_same_result(rows)
    assert [x["units"] for x in rows[5:]] == [.5] * 4
    assert not any("cap_n" in x for x in rows)
    for x, fc in zip(rows, saved):
        assert api._same_stake_and_grade(x, fc)
        assert x["p"] == fc["p"] and x["side"] == fc["side"]
    assert all(x["units"] == 0 for x in rows[:5])
    units_all.cs2_rows(rows)
    for row in rows[:5]:
        scout = api.record_of(dict(row, line=13.5))["scout"]
        assert scout["letter_held"] and scout["grade"] is None
        assert not scout.get("units_model") and not units_all.model_units(row)


@pytest.mark.parametrize("block", [dict(awp_src="Role change this season"), dict(available=False),
                                   dict(hold="pause"), dict(hltv_retry=True), dict(shadow=True)])
def test_other_holds_and_real_cap(monkeypatch, block):
    setup_cap(monkeypatch)
    rows = slate()
    for x in rows:
        x.update(prop="hs")
    rows[0].update(block)
    server._cap_same_result(rows)
    assert rows[0]["units"] == rows[-1]["units"] == 0
    assert sum(x["units"] for x in rows) == server.SAME_RESULT_CAP
    assert rows[-1]["cap_n"] == 8
    assert rows[6]["units"] == .5
    assert "cap_n" not in rows[0]


def test_change_in_containment_refreshes_the_cached_allocation(monkeypatch):
    setup_cap(monkeypatch)
    monkeypatch.setattr(server, "_GB", {})
    monkeypatch.setattr(server, "_closing_observe", lambda *a: None)

    def payload(book):
        rows = slate()
        server._cap_same_result(rows)
        return {"rows": rows}
    monkeypatch.setattr(server, "board_payload", payload)
    fetch = lambda: server.graded_board("prizepicks", max_age=3600)["rows"]
    before = fetch()
    assert before[0]["units"] == 0 and before[-1]["units"] == .5
    monkeypatch.setattr(lc, "state", lambda sport: dict(contained=True, stats=[]))
    assert not any(r["units"] for r in fetch())
    monkeypatch.setattr(lc, "state", lambda sport: dict(contained=False, stats=[]))
    after = fetch()
    assert after[0]["units"] == .5 and after[-1]["units"] == 0
    assert before[0]["units"] == 0


def test_legacy_floor_cannot_enable_new_allocation(monkeypatch):
    setup_cap(monkeypatch)
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1")
    assert not server._eligible_cap_enabled()
