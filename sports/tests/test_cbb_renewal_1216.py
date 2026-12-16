"""CBB Underdog jersey-dependent joins stay bound through the fast quote path."""
from datetime import timedelta

import pytest

from sports.new_sports import identity, member, underdog
from sports.tests import test_cbb_roster_numbers_1216 as data
from sports.tests.test_current_quotes_1213 import clean, fx, put, read  # noqa: F401


def build(root, *, direct=False):
    at = fx.iso(fx.NOW - timedelta(minutes=5))
    source = data.feed()
    source["games"][0]["scheduled_at"] = fx.iso(fx.START)
    if direct:
        source["players"][0]["last_name"] = "Davis Jr."
    offer, = underdog.parse(source, "cbb", at)["offers"]
    game = dict(data.game(), observed_at=at, start=offer["start"])
    player, = data.roster(data.other())
    proof = identity.resolve(offer, [game], [dict(player, observed_at=at)], now=at)
    assert proof["resolved"] and ("cbb_number" in proof["proof"]) == (not direct)
    receipt = fx.receipt(offer, ident=proof)
    fx.put(root, receipt)
    offer["observed_at"] = fx.iso(fx.NOW)
    fx.offers_file(root, "cbb", [offer], platform="underdog", built=fx.NOW)
    env = fx.on("cbb")
    assert member.run(root, now=fx.NOW, env=env, sports=["cbb"])["status"] == "ok"
    old, = read(root, env=env, sport="cbb")["rows"]
    assert old["identity"]["player_id"] == proof["player_id"]
    assert "cbb_number" not in old["offer"]
    return offer, env, old


def renew(root, env, offer, secs=10):
    put(root, [offer], secs, "underdog", "cbb")
    row, = read(root, secs + 1, env, "cbb")["rows"]
    return row


def bare(row):
    assert row.get("quote", {}).get("missing_reason") == "refresh_pending"
    assert set(row) == {"offer", "quote", "row_id", "no_forecast"}


@pytest.mark.parametrize("number", [None, "9", 4, "04"])
def test_new_quote_needs_the_same_number_after_cache_hit(tmp_path, number):
    offer, env, old = build(tmp_path)
    same = renew(tmp_path, env, offer)
    assert same["forecast"] == old["forecast"] and same["identity"] == old["identity"]
    assert same["join"]["forecast_confirmed_at"] == old["join"]["forecast_confirmed_at"]
    assert read(tmp_path, 12, env, "cbb")["rows"] == [same]
    if number is None:
        del offer["cbb_number"]
    else:
        offer["cbb_number"] = number
    bare(renew(tmp_path, env, offer, 20))
    q = dict(id=old["row_id"], side="over", line=offer["line"], rev=offer["revision"])
    _, verdict = member.validate(tmp_path, "cbb", q, env=env, now=fx.NOW + timedelta(seconds=22))
    assert not verdict["ok"] and "withheld" in verdict["problems"]


def test_stale_proof_cannot_recover_old_history_on_a_changed_line(tmp_path):
    offer, env, old = build(tmp_path)
    moved = dict(offer, line=18.5, revision="5" * 64)
    same = renew(tmp_path, env, moved)
    assert same["research_log"]["player_id"] == old["identity"]["player_id"]
    bare(renew(tmp_path, env, dict(moved, cbb_number="9"), 20))


def test_switch_off_invalidates_cached_proof_even_without_new_quote(tmp_path, monkeypatch):
    offer, env, _ = build(tmp_path)
    assert "forecast" in renew(tmp_path, env, offer)
    monkeypatch.setenv("SPORTS_CBB_ROSTER_NUMBERS", "0")
    bare(read(tmp_path, 12, env, "cbb")["rows"][0])
    bare(read(tmp_path, 12, dict(env, SCOUT_NEWSPORT_CURRENT_QUOTES="0"), "cbb")["rows"][0])


def test_direct_name_remains_valid_without_jersey_but_cannot_move_to_another_player(tmp_path):
    offer, env, old = build(tmp_path, direct=True)
    del offer["cbb_number"]
    disabled = dict(env, SPORTS_CBB_ROSTER_NUMBERS="0")
    assert renew(tmp_path, disabled, offer)["forecast"] == old["forecast"]
    bare(renew(tmp_path, env, dict(offer, player_id="cbb:underdog:other"), 20))


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("field", ["player_id", "event_id", "proof_sha256"])
def test_cannot_reuse_proof_on_another_espn_identity(tmp_path, direct, field):
    offer, env, _ = build(tmp_path, direct=direct)
    doc = fx.snap(tmp_path, "cbb")
    doc["rows"][0]["identity"][field] += "1"
    member.write(tmp_path / "cbb" / member.SNAPSHOT_NAME, doc)
    bare(renew(tmp_path, env, offer))


def test_legacy_snapshot_cannot_prove_a_number_on_renewal(tmp_path):
    offer, env, old = build(tmp_path)
    doc = fx.snap(tmp_path, "cbb")
    doc["rows"][0]["identity"].pop("cbb_binding", None)
    member.write(tmp_path / "cbb" / member.SNAPSHOT_NAME, doc)
    assert read(tmp_path, 7, env, "cbb")["rows"][0]["forecast"] == old["forecast"]
    bare(renew(tmp_path, env, offer))


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("field", ["team", "team_name", "opponent", "opponent_name", "player_id", "event_id", "start"])
def test_binding_covers_the_original_fixture_even_if_public_offer_is_replaced(tmp_path, direct, field):
    offer, env, _ = build(tmp_path, direct=direct)
    doc = fx.snap(tmp_path, "cbb")
    offer[field] = fx.iso(fx.START + timedelta(minutes=1)) if field == "start" else "Replacement"
    if field in ("player_id", "event_id"):
        offer[field] = "cbb:underdog:999"
    doc["rows"][0]["offer"][field] = offer[field]
    member.write(tmp_path / "cbb" / member.SNAPSHOT_NAME, doc)
    bare(renew(tmp_path, env, offer))


def test_receipt_replacement_and_missing_proof_cannot_renew(tmp_path):
    offer, env, _ = build(tmp_path)
    doc = fx.snap(tmp_path, "cbb")
    doc["rows"][0]["forecast"]["id"] = "nsf-" + "f" * 32
    member.write(tmp_path / "cbb" / member.SNAPSHOT_NAME, doc)
    bare(renew(tmp_path, env, offer))
    del doc["rows"][0]["identity"]
    member.write(tmp_path / "cbb" / member.SNAPSHOT_NAME, doc)
    bare(renew(tmp_path, env, offer, 20))
