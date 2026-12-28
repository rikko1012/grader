"""An exact renewed PrizePicks quote may retain verified CBB facts, never a stale model."""
from datetime import timedelta
import json

import pytest

from sports.new_sports import cbb_refresh as refresh, forecast, member
from sports.tests.test_cbb_pending_1228 import fixture
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401


def opened(root, *, sibling=False, bad=None, expiry=40, env=None):
    def near_limit(receipt, offer, event, players):
        made = fx.NOW - timedelta(seconds=member.FORECAST_MAX_AGE_S - expiry)
        seen = fx.iso(made)
        old = receipt["shadow"]["offer"]
        old["observed_at"] = seen
        receipt["forecast_at"] = receipt["captured_at"] = seen
        receipt["quote"], receipt["quote_hash"], _ = forecast.quote_of(old, made)
        if sibling:
            other = dict(offer, offer_id="445", line=4.5, stat="rebounds", label="Rebounds",
                         observed_at=fx.iso(fx.NOW-timedelta(minutes=5)))
            other["revision"] = "5"*64
            sibling_receipt = fx.receipt(other, ident=receipt["identity"])
            fx.put(root, sibling_receipt)
        if bad:
            bad(receipt, offer, event, players)
    offer = fixture(root, platform="prizepicks", stale=True, modify=near_limit)
    if sibling:
        other = dict(offer, offer_id="445", line=4.5, stat="rebounds", label="Rebounds", revision="5"*64)
        put(root, [offer, other], 0, "prizepicks", "cbb")
    status = member.run(root, now=fx.NOW, env=env or fx.on("cbb"), sports=["cbb"])
    assert status["status"] == "ok", status
    return offer


def row_at(root, secs, env=None):
    doc = read(root, secs, env or fx.on("cbb"), "cbb")
    return next(r for r in doc["rows"] if r["offer"]["offer_id"] == "444")


def assert_facts(row):
    assert set(row) == {"offer", "quote", "row_id", "no_forecast", "link", "research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["link"] == {"event_id": "cbb:espn:401906766", "player_id": "cbb:espn:5313548"}
    log = row["research_log"]
    assert [g[-1] for g in log["games"]] == list(range(10, 22))
    assert all(log[k] == v for k, v in row["link"].items())


@pytest.mark.parametrize("renew", [None, 25, 41, 240])
def test_exact_quote_retains_the_espn_link_after_model_or_snapshot_expiry(tmp_path, renew):
    import workspace_newsports

    offer = opened(tmp_path)
    joined = row_at(tmp_path, 3)
    assert "forecast" in joined and "link" not in joined
    if renew is not None:
        put(tmp_path, [offer], renew, "prizepicks", "cbb")
    if renew is None or renew < 40:
        assert "forecast" in row_at(tmp_path, 39)
    t = max(40, (renew or 0) + 1)
    row = row_at(tmp_path, t)
    assert_facts(row)
    assert all(row["link"][k] == joined["identity"][k] for k in row["link"])
    assert row["offer"]["observed_at"] == fx.iso(fx.NOW+timedelta(seconds=renew or 0))
    assert row["research_log"]["history_at"] == fx.iso(fx.NOW)
    assert row["quote"]["expires_at"] == fx.iso(fx.NOW+timedelta(seconds=(renew or 0)+300))
    rec = workspace_newsports._bare_record(row, "cbb")
    assert rec["event"]["id_kind"] == "canonical" and rec["player"]["id"] == row["link"]["player_id"]
    assert rec["history"]["l10"]["n"] == 10 and rec["scout"]["grade"] is None
    assert rec["scout"]["projection"] is None and not rec["slip_ok"]
    query = dict(id=row["row_id"], side="over", line=offer["line"], rev=offer["revision"])
    _, result = member.validate(tmp_path, "cbb", query, env=fx.on("cbb"), now=fx.NOW+timedelta(seconds=t))
    assert result["problems"] == ["withheld"] and not result["current"]["slip_ok"]
    assert result["current"]["forecast_id"] is None and result["current"]["letter"] is None


def test_fresh_worker_pending_link_needs_an_independently_confirmed_sibling(tmp_path):
    offer = opened(tmp_path, sibling=True, expiry=-10)
    assert_facts(row_at(tmp_path, 3))
    put(tmp_path, [offer], 211, "prizepicks", "cbb")
    assert_facts(row_at(tmp_path, 212))
    # A new generation without any active joined row cannot inherit the link.
    report = member.run(tmp_path, now=fx.NOW+timedelta(seconds=212), env=fx.on("cbb"), sports=["cbb"])
    assert report["sports"]["cbb"]["counts"]["rows_joined"] == 0
    row = row_at(tmp_path, 213)
    assert "link" not in row and "forecast" not in row


def test_combined_26_5_market_keeps_only_completed_points_and_rebounds(tmp_path):
    def combined(r, o, event, players):
        old = r["shadow"]["offer"]
        old.update(line=26.5, stat="pr", revision="a"*64)
        o.update(line=26.5, stat="pr", label="Pts+Rebs", revision=old["revision"])
        r.update(line=26.5, market="pr")
        r["quote"], r["quote_hash"], _ = forecast.quote_of(old, member._instant(r["forecast_at"]))
    o = opened(tmp_path, sibling=True, bad=combined, expiry=-15)
    put(tmp_path, [o], 212, "prizepicks", "cbb")
    row = row_at(tmp_path, 213)
    assert row["link"]["player_id"] == "cbb:espn:5313548"
    assert row["offer"]["line"] == 26.5 and row["research_log"]["stat"] == "pr"
    assert [g[3] for g in row["research_log"]["games"]] == list(range(14, 26))
    assert "forecast" not in row and "policy" not in row


def test_another_valid_espn_player_cannot_replace_the_bound_identity(tmp_path):
    import hashlib
    offer = opened(tmp_path)
    path = tmp_path / "cbb" / refresh.NAME
    payload = json.loads(path.read_bytes()[32:])
    next(iter(payload[2].values()))[-1]["player_id"] = "cbb:espn:777"
    raw = member._canon(payload).encode()
    path.write_bytes(hashlib.sha256(raw).digest()+raw)
    put(tmp_path, [offer], 205, "prizepicks", "cbb")
    row = row_at(tmp_path, 206)
    assert "link" not in row and "research_log" not in row


@pytest.mark.parametrize("change", [
    {"event_id": "cbb:prizepicks:212"}, {"player_id": "cbb:prizepicks:723"},
    {"player": "Someone Else"}, {"role": "C"}, {"team": "UK"}, {"teams": ["XYZ", "USF"]},
    {"opponent": "XYZ"}, {"start": fx.iso(fx.START+timedelta(seconds=1))},
    {"scope": "first_half"}, {"stat": "pr"}, {"label": "PTS"}, {"line": 26.5},
    {"revision": "6"*64}, {"sides": {"over": {"multiplier": None}}},
])
def test_exact_same_market_and_price_required(tmp_path, change):
    o = opened(tmp_path)
    put(tmp_path, [dict(o, **change)], 220, "prizepicks", "cbb")
    row = row_at(tmp_path, 221)
    assert "link" not in row and "research_log" not in row and "forecast" not in row


@pytest.mark.parametrize("bad", [
    lambda r, o, e, p: p[0]["context"].update(status={"type": "inactive"}),
    lambda r, o, e, p: p.append(dict(p[0], id="cbb:espn:5111")),
    lambda r, o, e, p: p[0].update(id="cbb:espn:5111"),
    lambda r, o, e, p: p[0].update(role="F"),
    lambda r, o, e, p: e.update(start=fx.iso(fx.START+timedelta(seconds=1))),
    lambda r, o, e, p: e.update(status="live"),
    lambda r, o, e, p: r["identity"]["proof"].update(roster_basis=["inferred"]),
    lambda r, o, e, p: r["identity"]["proof"].update(provider_player_id="cbb:prizepicks:1"),
])
def test_original_join_alone_cannot_prove_official_facts(tmp_path, bad):
    o = opened(tmp_path, bad=bad)
    put(tmp_path, [o], 220, "prizepicks", "cbb")
    row = row_at(tmp_path, 221)
    assert "link" not in row and "research_log" not in row


@pytest.mark.parametrize("switch", [refresh.SWITCH, "SCOUT_RESEARCH_1220", "SCOUT_QUOTE_HISTORY", "SPORTS_CBB_PENDING_LOGS"])
def test_disabled_at_read_or_during_build(tmp_path, switch):
    env = dict(fx.on("cbb"), **{switch: "0"})
    o = opened(tmp_path)
    put(tmp_path, [o], 205, "prizepicks", "cbb")
    assert_facts(row_at(tmp_path, 207))
    row = row_at(tmp_path, 208, env)
    assert "link" not in row and "research_log" not in row
    opened(tmp_path / "off", env=env)
    assert not (tmp_path / "off" / "cbb" / refresh.NAME).exists()


def test_cache_does_not_cross_integrity_or_generation_boundaries(tmp_path):
    offer = opened(tmp_path)
    path = tmp_path / "cbb" / refresh.NAME
    raw = path.read_bytes()
    assert all(v not in raw for v in (b"forecast", b"projection", b"policy", b"multiplier", b"roster",
                                     b"sides", b"nsf-", offer["player"].encode(), offer["revision"].encode()))
    put(tmp_path, [offer], 211, "prizepicks", "cbb")
    assert_facts(row_at(tmp_path, 212))
    path.write_bytes(raw[:-1])
    assert "link" not in row_at(tmp_path, 213)
    path.write_bytes(raw)
    assert_facts(row_at(tmp_path, 214))
    snapshot = tmp_path / "cbb" / member.SNAPSHOT_NAME
    old = json.loads(snapshot.read_bytes())
    old["built_at"] = fx.iso(fx.NOW+timedelta(seconds=1))
    member.write(snapshot, old)
    assert "link" not in row_at(tmp_path, 215)


def test_proof_must_cover_entire_quote_lifetime_and_never_renew_its_own_clock(tmp_path):
    o = opened(tmp_path)
    edge = refresh.LIFE - member.QUOTE_MAX_AGE_S
    for delay, ok in ((edge-1, True), (edge, False), (edge+120, False), (refresh.LIFE, False)):
        put(tmp_path, [o], delay, "prizepicks", "cbb")
        row = row_at(tmp_path, delay+1)
        assert ("link" in row) == ok
        assert ("research_log" in row) == ok
        assert "forecast" not in row
