"""Recover only fresh official games while CBB quotes await a model refresh."""
from datetime import timedelta

import pytest

from sports.new_sports import forecast, identity, member, store, underdog
from sports.tests import test_cbb_roster_numbers_1216 as rosters
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401
from sports.tests.test_new_sports_shadow_1211 import game


def fixture(root, *, platform="underdog", stale=False, modify=None):
    at = fx.NOW - (timedelta(hours=4) if stale else timedelta(minutes=5))
    seen = fx.iso(at)
    feed = rosters.feed()
    feed["games"][0]["scheduled_at"] = fx.iso(fx.START)
    feed["players"][0]["last_name"] = "Davis Jr."
    old, = underdog.parse(feed, "cbb", seen)["offers"]
    if platform == "prizepicks":
        old.update(platform=platform, player_id="cbb:prizepicks:766", event_id="cbb:prizepicks:234",
                   offer_id="444", sides={"over": {"multiplier": None}, "under": {"multiplier": None}})
        old.pop("cbb_number", None)
    event = dict(rosters.game(), observed_at=seen, start=old["start"])
    person, = rosters.roster(rosters.other())
    person["observed_at"] = seen
    verified = identity.resolve(old, [event], [person], now=seen)
    assert verified["resolved"] and "cbb_number" not in verified["proof"]
    receipt = fx.receipt(old, ident=verified, forecast_at=seen, captured_at=seen)
    receipt["quote"], receipt["quote_hash"], _ = forecast.quote_of(old, at)
    new = dict(old) if stale else dict(old, line=14.5, revision="8" * 64)
    stamp = fx.iso(fx.NOW - timedelta(minutes=1))
    event["observed_at"] = person["observed_at"] = stamp
    players = [person]
    if modify:
        modify(receipt, new, event, players)
    fx.put(root, receipt)
    put(root, [new], 0, platform, "cbb")
    fx.source_ok(root, "cbb", fx.NOW)
    d = root / "cbb"
    member.write(d / "calendar" / "day.json", {"observed_at": stamp, "events": [event]})
    member.write(d / "rosters" / "58.json", {"observed_at": stamp, "players": players})
    boxes = [dict(game("5313548", i, pts=10 + i, event=f"cbb:espn:{7000+i}", sport="cbb",
                       start=fx.NOW - timedelta(days=i+1)), team="USF", opponent="ALA") for i in range(12)]
    # A later correction cannot rewrite the cutoff. A separate game for a different ID is irrelevant.
    late = fx.iso(fx.NOW + timedelta(seconds=1))
    store.append(d / "history.db", [*boxes, dict(boxes[0], observed_at=late, known_at=late,
                                                 stats={"pts": 60, "min": 30}),
                                     dict(boxes[0], player_id="cbb:espn:779", stats={"pts": 70, "min": 40})])
    return new


@pytest.mark.parametrize("platform", ["underdog", "prizepicks"])
@pytest.mark.parametrize("stale", [True, False])
def test_repriced_or_expired_forecast_recovers_the_official_log_only(tmp_path, platform, stale):
    import workspace_newsports

    new = fixture(tmp_path, platform=platform, stale=stale)
    env = fx.on("cbb")
    report = member.run(tmp_path, now=fx.NOW, env=env, sports=["cbb"])
    assert report["status"] == "ok", report
    counts = report["sports"]["cbb"]["counts"]
    assert counts["withheld_transient"] == counts["cbb_pending_logs"] == 1, counts
    assert counts["rows_joined"] == 0 and counts["prices_" + platform + "_expected"] == 1
    row, = read(tmp_path, env=env, sport="cbb")["rows"]
    assert set(row) == {"row_id", "no_forecast", "quote", "offer", "research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"
    for k in ("player_id", "event_id", "platform", "sides", "line", "revision"):
        assert row["offer"][k] == new[k]
    log = row["research_log"]
    assert set(log) == {"event_id", "player_id", "stat", "scope", "games", "history_at"}
    assert log["player_id"] == "cbb:espn:5313548" and log["event_id"] == "cbb:espn:401906766"
    assert [g[-1] for g in log["games"]] == list(range(10, 22))
    rec = workspace_newsports._bare_record(row, "cbb")
    assert rec["history"]["l10"]["n"] == 10 and rec["history"]["l10"]["over"] == (3 if stale else 5)
    assert rec["player"]["id"] == new["player_id"] and not rec["slip_ok"]
    assert rec["scout"]["projection"] is None and rec["scout"]["grade"] is None
    query = dict(id=row["row_id"], side="over", line=new["line"], rev=new["revision"])
    _, result = member.validate(tmp_path, "cbb", query, env=env, now=fx.NOW + timedelta(seconds=7))
    assert result["problems"] == ["withheld"] and not result["current"]["slip_ok"]
    put(tmp_path, [new], 8, platform, "cbb")
    same, = read(tmp_path, 9, env, "cbb")["rows"]
    assert same["research_log"] == log and "forecast" not in same
    put(tmp_path, [dict(new, player_id="cbb:" + platform + ":other")], 10, platform, "cbb")
    replaced, = read(tmp_path, 11, env, "cbb")["rows"]
    assert "research_log" not in replaced


@pytest.mark.parametrize("change", [
    lambda r, o, e, p: p.append(dict(p[0], id="cbb:espn:8311")),
    lambda r, o, e, p: p[0].update(id="cbb:espn:8311"),
    lambda r, o, e, p: p[0]["context"].update(status={"type": "inactive"}),
    lambda r, o, e, p: p[0].update(role="F"),
    lambda r, o, e, p: e.update(id="cbb:espn:7777"),
    lambda r, o, e, p: e.update(start=fx.iso(fx.START + timedelta(seconds=1))),
    lambda r, o, e, p: e.update(status="live"),
    lambda r, o, e, p: o.update(team="XYZ"),
    lambda r, o, e, p: o.update(teams=["USF", "XYZ"]),
    lambda r, o, e, p: o.update(player_id="cbb:underdog:new"),
    lambda r, o, e, p: o.update(scope="first_half"),
    lambda r, o, e, p: r["identity"]["proof"].update(provider_player_id="cbb:prizepicks:1"),
    lambda r, o, e, p: r["identity"].update(team_id="801"),
    lambda r, o, e, p: r["identity"]["proof"].update(cbb_number="4"),
    lambda r, o, e, p: r["identity"]["proof"].update(roster_basis=["inferred"]),
    lambda r, o, e, p: p.clear(),
])
def test_same_name_is_never_sufficient(tmp_path, change):
    fixture(tmp_path, modify=change)
    doc = member.build(tmp_path, "cbb", now=fx.NOW, env=fx.on("cbb"))
    assert doc["counts"]["withheld_transient"] == 1
    assert not doc["rows"] and not doc["counts"].get("research_unavailable")


def test_stale_source_disabled_research_and_hard_limits(tmp_path):
    fixture(tmp_path)
    for flag in ("SPORTS_CBB_PENDING_LOGS", "SCOUT_QUOTE_HISTORY", "SCOUT_NEWSPORT_CURRENT_QUOTES"):
        env = dict(fx.on("cbb"), **{flag: "0"})
        assert not member.build(tmp_path, "cbb", now=fx.NOW, env=env)["rows"]
    for limit in ({"max_rows": 0}, {"max_bytes": 1200}, {"budget_s": 0}):
        assert not member.build(tmp_path, "cbb", now=fx.NOW, env=fx.on("cbb"), **limit)["rows"]
    fx.source_ok(tmp_path, "cbb", fx.NOW - timedelta(hours=7))
    assert not member.build(tmp_path, "cbb", now=fx.NOW, env=fx.on("cbb"))["rows"]
