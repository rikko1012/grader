"""Current verified account evidence must agree with the exact Dota forecast."""
import copy
import time
from datetime import datetime, timedelta, timezone

import pytest

import dota_estimates as estimates
import dota_history as history
import dota_underdog as ud
import workspace_dota as app
from tests.test_workspace_dota_ud import history_rows, one_line


@pytest.fixture
def offer(monkeypatch, tmp_path):
    monkeypatch.setenv("SCOUT_DOTA_CARD_DATA", "1")
    monkeypatch.setenv("SCOUT_DOTA_FORECAST_SHOW", "1")
    monkeypatch.setenv("SCOUT_AUDIT1215_DOTAPLAT", "0")
    monkeypatch.setattr(app._TL, "psrc", {}, raising=False)
    monkeypatch.setattr(app._TL, "pest", {}, raising=False)
    monkeypatch.setattr(app._TL, "portrait_sources", {}, raising=False)
    now = time.time()
    data = one_line(name="DarkLord^", choices=(("higher", "active"), ("lower", "active")))
    player = "b6ce54f4-4ae2-417d-a1fb-813e1a92bf03"
    data["players"][0]["id"] = data["appearances"][0]["player_id"] = player
    row, = app.ud_normalize(ud.parse(data, now), ud.stamp(now))
    o, m = row["offer"], row["market"]
    alias = history.alias_key(history.platform_key(row))
    proof = {alias: {"id": 40098, "role": 1, "rows": history_rows(datetime.now(timezone.utc) - timedelta(days=2))}}
    assert history.attach(row, proof) and row["history"]["l10"]["n"] == 1
    view = dict(identity=dict(event_id=row["event"]["id"], player_id=row["player"]["id"],
                              platform=o["platform"], offer_key=o["offer_id"], revision=o["revision"],
                              dltv_player_id="40098", stat=m["stat"], scope=m["period"], line=o["line"]),
                made_at=datetime.now(timezone.utc).isoformat(), label="test", explanation="",
                chances={"over": .60, "under": .40}, decided={"over": .60, "under": .40},
                projection=17, median=17, range80=[10, 20], p_push=0, p_void=0,
                letter="B", offered_sides=["over", "under"], chosen_side="over", chosen_p=.60,
                forecast_id="example", stake_units=.5, slip_ok=True, model_version="example",
                settle=dict(series_id="429555", dltv_player_id="40098", scope="maps_1_2",
                            graded_by="high_score", stat="kills"))
    index = {(o["platform"], o["offer_id"], o["revision"]): view}
    path = tmp_path/"forecasts.db"
    path.write_bytes(b"known")
    monkeypatch.setattr(estimates, "journal_path", lambda: path)
    monkeypatch.setattr(estimates, "current", lambda: (index, False))
    monkeypatch.setattr(estimates, "forecasts_fresh", lambda *a: True)
    monkeypatch.setattr(estimates, "_S", dict(estimates._S, key=estimates._file_key(path),
                                               index=index, loaded_at=now))
    return row, proof, view, index, path


def snapshot(row, proof):
    key = ("underdog", row["offer"]["offer_id"])
    app._player_src([row], proof)
    app._apply_estimates([row])
    snap = {"at": time.time(), "index": {key: row}, "histories": {}, "player_src": dict(app._psrc()),
            "estimates": dict(app._pest())}
    return key, snap


def check_hidden(key, snap):
    status, doc = app.line_doc(None, "dota", *key, snap=snap)
    assert status == 200 and "dota" not in doc
    assert "dota_estimate" not in doc["record"] and not doc["record"]["slip_ok"]
    assert doc["record"]["scout"].get("projection") is None and not doc["books"][0]["grade"]


@pytest.mark.parametrize("case", ["revoked", "orphan", "wrong_history", "wrong_forecast", "no_id",
                                  "stale", "new_revision", "new_wal", "new_file", "new_index"])
def test_alias_recheck_blocks_cached_estimate_and_slip(offer, case):
    row, proof, view, index, path = offer
    alias, = proof
    if case == "revoked":
        proof[alias] = None
        row["player"].pop("source_id")
    elif case == "orphan":
        proof = {"darklord^": proof[alias]}
    elif case == "wrong_history":
        proof[alias]["id"] = 42
    elif case == "wrong_forecast":
        view["identity"]["dltv_player_id"] = "42"
    elif case == "no_id":
        row["player"].pop("source_id")
    elif case == "stale":
        row["stale"] = True
    elif case == "new_revision":
        row["offer"]["revision"] = "replacement"
    elif case == "new_wal":
        path.with_name(path.name + "-wal").write_bytes(b"withdrawal")
    elif case == "new_file":
        path.write_bytes(b"new content")
    else:
        estimates._S["index"] = dict(index)
    key, snap = snapshot(row, proof)
    assert key not in snap["estimates"] and "dota_estimate" not in row and not row["slip_ok"]
    check_hidden(key, snap)


def test_recheck_restores_only_verified_estimate_and_card_can_defend_itself(offer):
    row, proof, _, _, path = offer
    path.with_name(path.name + "-wal").touch()  # reader-created empty WAL
    key, snap = snapshot(row, proof)
    assert row["slip_ok"] and row["scout"]["projection"] == row["dota_estimate"]["projection"] == 17
    assert app.line_doc(None, "dota", *key, snap=snap)[1]["dota"]["estimate"]["projection"] == 17
    for case in ("orphan", "revoked", "wrong_source", "stale", "moved", "other_match", "changed_read"):
        bad = copy.deepcopy(snap)
        if case == "orphan":
            bad.pop("estimates")
        elif case == "stale":
            bad["index"][key]["stale"] = True
        elif case == "moved":
            bad["index"][key]["offer"]["revision"] = "a different revision"
        elif case == "other_match":
            bad["index"][key]["event"]["id"] = "another fixture"
        elif case == "changed_read":
            bad["estimates"][key]["forecast_id"] = "retired"
        else:
            alias, = proof
            bad["player_src"][key][alias] = None if case == "revoked" else {"id": 7, "rows": []}
        check_hidden(key, bad)
    assert row["slip_ok"] and row["scout"]["projection"] == 17


def test_old_snapshot_cannot_reoffer_a_withdrawn_pick_or_its_grade(offer, monkeypatch):
    row, proof, _, index, path = offer
    key, snap = snapshot(row, proof)
    snap["feeds"] = {"underdog": {"state": "ok"}}
    monkeypatch.setattr(app, "snapshot", lambda *_: snap)
    leg = dict(book=key[0], row_id=key[1], side="over", shown_p=.60,
               read_rev="example", line=row["offer"]["line"], rev=row["offer"]["revision"])
    def check():
        return app.check_leg(None, leg, "dota", datetime.now(timezone.utc))
    assert check()["ok"]
    path.with_name(path.name + "-wal").write_bytes(b"retirement")
    check_hidden(key, snap)
    assert not check()["ok"]
    estimates._S.update(key=estimates._file_key(path), index={})
    check_hidden(key, snap)
    assert not check()["ok"]
    estimates._S["index"] = index
    assert check()["ok"]


@pytest.mark.parametrize("change", ["l10", "projection"])
def test_old_approval_cannot_bypass_a_missing_log_or_projection(offer, monkeypatch, change):
    row, proof, _, _, _ = offer
    key, snap = snapshot(row, proof)
    snap["feeds"] = {"underdog": {"state": "ok"}}
    monkeypatch.setattr(app, "snapshot", lambda *_: snap)
    leg = dict(book=key[0], row_id=key[1], side="over", shown_p=.60,
               read_rev="example", line=row["offer"]["line"], rev=row["offer"]["revision"])
    assert app.check_leg(None, leg, "dota", datetime.now(timezone.utc))["ok"]
    row["history" if change == "l10" else "scout"][change] = None
    before = copy.deepcopy(row)
    result = app.check_leg(None, leg, "dota", datetime.now(timezone.utc))
    assert not result["ok"] and [p["code"] for p in result["problems"]] == ["not_gradable"]
    _, doc = app.line_doc(None, "dota", *key, snap=snap)
    assert not doc["record"]["slip_ok"] and doc["record"]["scout"]["units"] == 0
    assert not doc["dota"]["estimate"]["slip_ok"] and doc["dota"]["estimate"]["stake_units"] == 0
    assert row == before and row["slip_ok"] and row["scout"]["units"] > 0
