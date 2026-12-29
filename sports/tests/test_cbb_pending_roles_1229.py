"""CBB mixed position labels on the same athlete, game and live quote.

Synthetic boxes and clocks. The four markets and lines reproduce the pending
shape, without importing anyone's past grades or predicting their performance.
"""
from copy import deepcopy
from datetime import timedelta

import pytest

from sports.new_sports import forecast, identity, member
from sports.tests.test_cbb_pending_1228 import fixture
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401


PENDING = {"points": 8.5, "ra": 6.5, "pra": 14.5, "threes": 1.5}


def slate(root, *, change=None, role="F"):
    books = {"prizepicks": [], "underdog": []}

    def prepare(receipt, old, event, players):
        old["line"] = PENDING["points"]
        receipt["line"] = old["line"]
        receipt["shadow"]["offer"]["line"] = old["line"]
        receipt["quote"], receipt["quote_hash"], _ = forecast.quote_of(old, fx.NOW - timedelta(hours=4))
        receipt["identity"]["role"] = players[0]["role"] = role
        books["underdog"].append(old)
        for i, (stat, line) in enumerate(list(PENDING.items())[1:], 1):
            o = dict(old, offer_id=f"pending-{i}", stat=stat, line=line, label=stat, revision=str(i)*64)
            proof = deepcopy(receipt["identity"])
            other = fx.receipt(o, ident=proof, forecast_at=receipt["forecast_at"], captured_at=receipt["captured_at"])
            other["quote"], other["quote_hash"], _ = forecast.quote_of(o, fx.NOW - timedelta(hours=4))
            fx.put(root, other)
            books["underdog"].append(o)
        for i, (platform, stat) in enumerate([("underdog", "assists"), ("prizepicks", "steals")], 5):
            at = fx.NOW - timedelta(minutes=5)
            o = dict(old, stat=stat, label=stat, line=1.5, revision=str(i)*64,
                     offer_id=str(150+i), observed_at=fx.iso(at))
            if platform == "prizepicks":
                o.update(platform=platform, role="G-F", player_id="cbb:prizepicks:782", event_id="cbb:prizepicks:223",
                         sides={"over": {"multiplier": None}, "under": {"multiplier": None}})
                o.pop("cbb_number", None)
            selected = dict(players[0], observed_at=fx.iso(at))
            proof = identity.resolve(o, [dict(event, observed_at=fx.iso(at))], [selected], now=fx.iso(at))
            assert proof["resolved"]
            if change == "conflict" and platform == "underdog":
                proof["player_id"] = "cbb:espn:4444"
            if change == "no_hybrid" and platform == "prizepicks":
                o["role"] = "F"
            if change == "missing_" + platform:
                continue
            other = fx.receipt(o, ident=proof)
            fx.put(root, other)
            books[platform].append(o)
        if change == "changed_role":
            players[0]["role"] = "G-F"
        elif change == "inactive":
            players[0]["context"].update(status={"type": "inactive"})
        elif change == "rescheduled":
            event["start"] = fx.iso(fx.START + timedelta(seconds=1))
        elif change == "ambiguous":
            players.append(dict(players[0], id="cbb:espn:4445"))
        elif change == "stale_roster":
            players[0]["observed_at"] = fx.iso(fx.NOW - timedelta(hours=7))
        elif change == "repriced":
            for o in books["underdog"][:4]:
                o.update(revision="f"*64)
        elif change == "refusal":
            for o in books["underdog"][:4]:
                denial = fx.receipt(dict(o, revision="e"*64), ident=receipt["identity"], status="withheld")
                fx.put(root, denial)

    fixture(root, stale=True, modify=prepare)
    for platform, offers in books.items():
        put(root, offers, 0, platform, "cbb")
    return books


@pytest.mark.parametrize("role", ["F", "G-F"])
def test_same_player_hybrid_does_not_lose_four_independent_box_logs(tmp_path, role):
    books = slate(tmp_path, role=role)
    env = fx.on("cbb")
    report = member.run(tmp_path, now=fx.NOW, env=env, sports=["cbb"])
    assert report["status"] == "ok", report
    doc = read(tmp_path, 2, env, "cbb")
    assert doc["counts"]["rows_joined"] == 2
    assert doc["counts"]["forecast_stale"] == 4
    pending = {row["offer"]["stat"]: row for row in doc["rows"] if "forecast" not in row}
    assert set(pending) == PENDING.keys()
    expected = {"points": [10, 11], "ra": [7, 7], "pra": [17, 18], "threes": [1, 1]}
    for stat, row in pending.items():
        assert set(row) == {"row_id", "quote", "no_forecast", "offer", "research_log"}
        assert row["quote"]["missing_reason"] == "refresh_pending"
        assert row["offer"]["line"] == PENDING[stat]
        assert [x[-1] for x in row["research_log"]["games"][:2]] == expected[stat]
        assert len(row["research_log"]["games"]) == 12 and "point" not in row["research_log"]
        query = dict(id=row["row_id"], side="over", line=row["offer"]["line"], rev=row["offer"]["revision"])
        _, answer = member.validate(tmp_path, "cbb", query, env=env, now=fx.NOW + timedelta(seconds=3))
        assert answer["problems"] == ["withheld"] and not answer["current"]["slip_ok"]
    put(tmp_path, books["underdog"], 8, "underdog", "cbb")
    renewed = read(tmp_path, 9, env, "cbb")
    assert sum("research_log" in row for row in renewed["rows"]) == 4


@pytest.mark.parametrize("change", [
    "missing_underdog", "missing_prizepicks", "no_hybrid", "conflict", "changed_role",
    "inactive", "rescheduled", "ambiguous", "stale_roster", "repriced", "refusal",
])
def test_dual_position_needs_direct_current_agreement(tmp_path, change):
    slate(tmp_path, change=change)
    doc = member.build(tmp_path, "cbb", now=fx.NOW, env=fx.on("cbb"))
    assert not doc["counts"].get("cbb_pending_logs")
    assert not any("research_log" in row for row in doc["rows"] if row["offer"]["stat"] in PENDING)


def test_no_extra_time_for_role_corroboration(tmp_path, monkeypatch):
    from sports.new_sports import cbb_pending
    from types import SimpleNamespace

    slate(tmp_path)
    at = [0.]
    real = cbb_pending._guard_forward

    def slow_check(*args):
        result = real(*args)
        at[0] += .75
        return result

    monkeypatch.setattr(cbb_pending, "_guard_forward", slow_check)
    monkeypatch.setattr(cbb_pending, "time", SimpleNamespace(monotonic=lambda: at[0]))
    doc = member.build(tmp_path, "cbb", now=fx.NOW, env=fx.on("cbb"))
    assert at[0] == .75 and doc["counts"]["rows_joined"] == 2
    assert not doc["counts"].get("cbb_pending_logs")
