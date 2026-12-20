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


def lineup(side="Less"):
    return [dict(slate()[0], team="A" if i < 5 else "B", nick=f"p{i}", player_id=i+1, side=side,
                 book="prizepicks", match_id="hltv:123", scope="12", line=29.5,
                 over_available=True, under_available=True) for i in range(10)]


@pytest.mark.parametrize("side,word", [("Less", "Under"), ("More", "Over")])
@pytest.mark.parametrize("contained", [True, False])
def test_full_match_same_way_blocks_only_shared_exposure(monkeypatch, side, word, contained):
    monkeypatch.delenv("CS2_CAP_ELIGIBLE_ONLY", raising=False)
    monkeypatch.setattr(lc, "state", lambda sport: dict(contained=False, stats=["kills"] if contained else []))
    rows = lineup(side)
    hs = dict(rows[0], prop="hs", line=14.5)
    saved = dict(hs)
    separate = [dict(hs, side="Less" if side == "More" else "More"), dict(hs, book="underdog"),
                dict(hs, scope="1"), dict(hs, match_id="hltv:456")]
    server._cap_same_result(rows + [hs] + separate)
    assert all(r["units"] == 0 and r["units_full"] == .5 for r in rows + [hs])
    assert all(r["units"] == .5 for r in separate)
    assert api._same_stake_and_grade(hs, saved)
    sc = api.record_of(hs)["scout"]
    assert sc["units"] == 0 and word in sc["stake_reason"] and sc["p_side"] == saved["p"]
    assert not units_all.approved(sc)


@pytest.mark.parametrize("change", [dict(team="A"), dict(player_id=3), dict(match_id=None),
                                     dict(odds_type="demon"), dict(unavailable=True),
                                     dict(scope="1"), dict(side="More"), dict(book="underdog")])
def test_partial_mixed_or_duplicate_lineup_cannot_trigger_hold(monkeypatch, change):
    setup_cap(monkeypatch)
    rows = lineup()
    rows[-1].update(change)
    hs = dict(rows[0], prop="hs")
    server._cap_same_result(rows + [hs])
    assert hs["units"] == .5 and not hs.get("stake_reason")


@pytest.mark.parametrize("flag,expected", [(server.SIDE_NOT_OFFERED, 0), (server.SIDE_GONE, .5)])
def test_current_unoffered_lean_is_evidence_only_and_stale_side_is_not(monkeypatch, flag, expected):
    setup_cap(monkeypatch)
    rows = [dict(r, book="underdog") for r in lineup()]
    rows[-1].update(under_available=False, available=False, unavailable=flag, units=0)
    hs = dict(rows[0], prop="hs")
    server._cap_same_result(rows + [hs])
    assert hs["units"] == expected and rows[-1]["units"] == 0


@pytest.mark.parametrize("prop", ["kills", "hs"])
def test_card_obeys_exact_exposure_hold_without_rewriting_receipt(monkeypatch, prop):
    setup_cap(monkeypatch)
    rows = lineup()
    rows.append(dict(rows[0], prop="hs", line=14.5))
    server._cap_same_result(rows)
    monkeypatch.setattr(server, "_bs_rows", lambda: rows)
    v = dict(side="Less", units=1, units_model=1, grade="A")
    res = dict(player_block=dict(player=dict(nick="p0")), next_match=dict(start=rows[0]["start"]), verdict=v)
    line = 14.5 if prop == "hs" else 29.5
    shown = server.board_stake(res, prop, "12", line, book="prizepicks")
    assert shown["units"] == shown["units_model"] == 0 and not units_all.approved(shown)
    assert shown["stake_reason"] and v["units"] == v["units_model"] == 1
    assert server.board_stake(res, prop, "12", line, book="underdog") is v
    assert server.board_stake(res, prop, "12", line + 1, book="prizepicks") is v


def test_match_price_text_follows_actual_saved_projection_effect():
    res = dict(odds=dict(found=True, book="thunderpick"),
               grade=dict(p_more=.57, projection_source="perf-cm2", market_quality="SOFT",
                          detail=dict(market_effect=dict(projection=True))))
    info = server.card_odds_info(res)
    assert "adjusts" in info["use"] and info["tile_note"] == "Thunderpick · in the projection"
    res["grade"]["detail"]["market_effect"]["projection"] = False
    info = server.card_odds_info(res)
    assert "does not use odds" in info["use"] and "not in the projection" in info["tile_note"]
