"""Policy refreshes must not retain a formerly positive leg on the same side and letter."""
from datetime import timedelta
import json

import pytest
from gradecore import autotune as at, new_sports_policy as nsp
from sports.new_sports import current_quotes, forecast as fc, member
from sports.tests import test_new_sports_member_1211 as fx


@pytest.fixture
def published(monkeypatch, tmp_path):
    fx.clock()
    now = fx.NOW
    env = fx.on("cbb")
    for key, value in {"AUTO_TUNE_DIR": str(tmp_path), "AUTO_TUNE": "1", "AUTO_TUNE_CBB": "1"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(nsp, "status", lambda *_a, **_kw: dict(policy=nsp.POLICY, letters=True, reasons=[]))
    monkeypatch.setattr(member, "_release_env", lambda *_: {})
    at.reset_cache()
    member._BOARD.clear()
    key = at.ns_key("points", "full_game", fc.VERSION, fc.ARTIFACT_SHA256)
    outcomes = [dict(key=key, side="over", p=(.53, .55, .60)[i % 3], y=0, ev=f"cbb:e{i}",
                     t=(now - timedelta(days=1, hours=i+1)).isoformat(),
                     known=(now - timedelta(days=1, minutes=i+1)).isoformat(), rid=f"r{i}") for i in range(600)]
    at.daily("cbb", outcomes, d=tmp_path, now=now - timedelta(days=1), force=True)
    o = fx.offer(sport="cbb", platform="underdog", seen=now - timedelta(seconds=20))
    r = fx.receipt(o, p_over=.6)
    policy = member._policy("cbb", o, r, env, tmp_path)
    rid = "n-" + "a"*24
    checked = (now - timedelta(seconds=2)).isoformat()
    doc = dict(sport="cbb", built_at=now.isoformat(), rows=[dict(
        offer=o, identity=r["identity"], policy=policy, row_id=rid,
        forecast=dict(id="fixture", forecast_at=checked, version=r["version"], artifact_sha256=r["artifact_sha256"],
                      projection=15.2, p_over=.6, p_under=.4, p_push=0., sample=10),
        join=dict(expires_at=(now+timedelta(seconds=180)).isoformat(), quote_observed_at=o["observed_at"],
                  forecast_confirmed_at=checked, source_checked_at=checked))])
    q = dict(id=rid, side="over", line=o["line"], rev=o["revision"], variant=o["variant"])
    monkeypatch.setattr(current_quotes, "current", lambda *_: doc)

    def change():
        outcomes[0] = dict(outcomes[0], y=1, rid="correction")
        at.daily("cbb", outcomes, d=tmp_path, now=now)
        # Deliberately do not clear the process cache. A worker publishes while the board is still hot.

    def validate():
        return member.validate(tmp_path, "cbb", q, env=env, now=now+timedelta(seconds=2))[1]

    def board():
        st, encoded = member.board(tmp_path, "cbb", env=env, now=now)
        assert st == 200
        return json.loads(encoded)["rows"][0]["policy"]

    try:
        yield policy, doc, change, validate, board
    finally:
        at.reset_cache()
        member._BOARD.clear()


def test_preserves_the_pair_and_version_without_mutating_the_raw_forecast(published):
    policy, doc, _, validate, board = published
    assert validate()["ok"] and board() == policy
    assert policy["chosen_p"] == pytest.approx(.58) and policy["stake_units"] == .5
    assert policy["auto_tune"]["v"] == at.tag(at.live("cbb"))
    assert policy["auto_tune"]["chances"]["over"] == policy["chosen_p"]
    assert policy["chances"]["over"] == doc["rows"][0]["forecast"]["p_over"] == .60


def test_new_fit_with_same_letter_stops_the_old_leg_and_invalidates_cached_board(published):
    policy, doc, change, validate, board = published
    assert validate()["ok"] and board()["stake_units"] == .5
    assert policy["chosen_side"] == "over" and policy["letter"] == "B"
    change()
    answer = validate()
    assert not answer["ok"] and "withheld" in answer["problems"] and not answer["current"]["slip_ok"]
    latest = board()
    assert not latest["letters"] and not latest["slip_ok"] and latest["stake_units"] == 0
    assert member.regate(doc)["rows"][0]["policy"] == latest
    assert doc["rows"][0]["policy"] == policy and policy["stake_units"] == .5


def test_turning_off_a_fit_or_changing_a_snapshot_withdraws_only(published, monkeypatch):
    policy, doc, _, validate, board = published
    assert validate()["ok"] and board()["stake_units"] == .5
    row = doc["rows"][0]
    for field, value in [("stake_units", 1.5), ("chosen_p", .59)]:
        row["policy"] = dict(policy, **{field: value})
        assert not validate()["ok"]
    row["policy"] = policy
    monkeypatch.setenv("AUTO_TUNE_CBB", "0")
    assert not board()["slip_ok"] and not validate()["ok"]
    monkeypatch.setenv("AUTO_TUNE_CBB", "1")
    assert board() == policy and validate()["ok"]
