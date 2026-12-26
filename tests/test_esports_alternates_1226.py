"""Display-only alternatives from the current feed, separate from card and slip grades."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import time

import pytest

import feedgate
import underdog
import workspace_dota as dota
from history_point import ud_prices
from tests.test_feed_labels import UD_BODY
from tests.test_workspace_api import env, fresh, get  # noqa: F401
from tests.test_workspace_dota_ud import isolated, one_line, pp_ok, ud_loaded, build  # noqa: F401


def offers(sport, fantasy=False):
    if sport == "CS":
        body = deepcopy(UD_BODY)
        body["over_under_lines"] = body["over_under_lines"][:1]
    else:
        body = one_line()
    for obj in body["players"]:
        obj["sport_id"] = sport
    for game in body["games"]:
        game.update(sport_id=sport, status="scheduled", scheduled_at=underdog.stamp(time.time() + 86400))
    for app in body["appearances"]:
        app.update(match_type="Game")
    anchor = body["over_under_lines"][0]
    ou = anchor["over_under"]
    ou.update(category="player_prop", has_alternates=True)
    anchor.update(stat_value="27.5", over_under_id=ou["id"], expires_at=None, live_event=False)
    stat = ou["appearance_stat"]
    stat.update(graded_by="high_score")
    if fantasy:
        stat.update(stat="fantasy_points_on_games_1_2", display_stat="Fantasy Points in Games 1+2")
    alt = deepcopy(anchor)
    if sport == "CS":
        alt["line_type"] = "alternate"  # a different payout on the main number is still balanced
    alt.update(id="ALTERNATIVE", stat_value="24.5", options=[
        dict(choice="higher", status="active", payout_multiplier="0.95", decimal_price="1.81"),
        dict(choice="lower", status="suspended", payout_multiplier="1.04", decimal_price="2.03")])
    body["over_under_lines"].append(alt)
    return body


def refresh(monkeypatch, body):
    reply = SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)
    monkeypatch.setattr(feedgate, "wrap_get", lambda *args: lambda *a, **kw: reply)
    monkeypatch.setattr(underdog, "_BOARD", dict(underdog._BOARD))
    monkeypatch.setattr(underdog, "_IDS", {})
    monkeypatch.setattr(underdog, "_BUSY", [False])
    monkeypatch.setattr(underdog, "_log_moves", lambda rows: None)
    monkeypatch.setattr(underdog, "_opening", lambda rows: None)
    underdog._refresh()
    assert not underdog._BOARD["error"]
    return underdog._BOARD["rows"][0]


def test_suspended_side_cannot_overwrite_live_payout_or_price():
    body = offers("CS")
    ln = body["over_under_lines"][1]
    opts = ln["options"]
    opts.append(dict(choice="higher", status="suspended", payout_multiplier="1.5", decimal_price="3.8"))
    for options in (opts, list(reversed(opts))):
        ln["options"] = options
        r = underdog.parse(body)[1]
        assert r["higher"] == .95 and r["price_higher"] == 1.81
        assert r["lower"] is r["price_lower"] is None and not r["under_available"]
    ln["options"].append(dict(choice="higher", status="active", payout_multiplier="1.5"))
    assert len(underdog.parse(body)) == 1


@pytest.mark.parametrize("scope,code,label", [
    ("1", "kills_on_map_1", "Kills on Map 1"),
    ("12", "headshots_on_maps_1_2", "Headshots on Maps 1+2"),
    ("123", "kills_on_maps_1_2_3", "Kills on Maps 1+2+3")])
def test_no_grade_or_identity_on_alternate_and_expiration(monkeypatch, scope, code, label):
    body = offers("CS")
    for ln in body["over_under_lines"]:
        ln["over_under"]["appearance_stat"].update(stat=code, display_stat=label)
    current = refresh(monkeypatch, body)
    assert current["scope"] == scope and not current["alt"]
    [row] = underdog.price_ladder(current)
    seen = datetime.fromisoformat(current["seen_at"])
    assert row == dict(platform="underdog", line_type="alternate", line=24.5, over=True, under=False,
                       over_multiplier=.95, seen_at=current["seen_at"],
                       expires_at=(seen + timedelta(seconds=underdog.STALE_S)).isoformat())
    assert underdog._BOARD["rows"][1]["alt"] and not underdog.price_ladder(underdog._BOARD["rows"][1])
    for key in ("ud_player_id", "ud_match_id", "scope", "line", "start", "seen_at", "prop", "team"):
        assert not underdog.price_ladder(dict(current, **{key: "another"}))
    assert not underdog.price_ladder(dict(current, book="prizepicks"))
    assert not underdog.price_ladder(current, seen.timestamp() + underdog.STALE_S)
    assert not underdog.price_ladder(current, seen.timestamp() - 5)
    assert not underdog.price_ladder(dict(current, lock_at=current["seen_at"]))
    underdog._BOARD["error"] = "failed"
    assert not underdog.price_ladder(current)


def test_alternates_must_share_exact_source_group_and_terms():
    body = offers("CS")
    main, alt = body["over_under_lines"]
    now = underdog.stamp()
    key = main["id"]

    def prices():
        return ud_prices.ladders(body, "CS", [key], now, 900)

    assert prices()
    for table, field, bad in (
            (alt, "status", "suspended"), (alt, "live_event", True), (alt, "line_type", "discounted"),
            (alt, "non_discounted_stat_value", 24), (alt, "expires_at", now), (alt, "over_under_id", "other"),
            (alt, "stat_value", "NaN"), (alt, "stat_value", main["stat_value"]), (alt, "sport_id", "DOTA"),
            (alt["options"][0], "payout_multiplier", None), (alt["options"][0], "payout_multiplier", "Inf"),
            (alt["over_under"], "boost", "bonus"), (alt["over_under"], "category", "team_prop"),
            (alt["over_under"]["appearance_stat"], "appearance_id", "other"),
            (alt["over_under"]["appearance_stat"], "graded_by", "low_score"),
            (alt["over_under"]["appearance_stat"], "stat", "kills_on_map_1"),
            (alt["over_under"]["appearance_stat"], "display_stat", "Kills on Map 1")):
        old = dict(table)
        table[field] = bad
        assert not prices(), field
        table.clear()
        table.update(old)
    alt["options"][1]["status"] = "active"
    assert prices()[key][0]["under_multiplier"] == 1.04
    body["over_under_lines"].append(dict(alt, id="other"))
    assert not prices()


def test_balanced_anchors_require_an_explicit_different_line_type():
    body = offers("CS")
    main, alt = body["over_under_lines"]
    main["options"][0]["payout_multiplier"] = ".97"
    alt["line_type"] = "balanced"

    def prices():
        return ud_prices.ladders(body, "CS", [main["id"]], underdog.stamp(), 900, balanced_anchors=True)

    assert not prices()
    alt["line_type"] = "alternate"
    assert prices()[main["id"]][0]["over_multiplier"] == .95
    body["over_under_lines"].append(dict(main, id="second-main", stat_value="30.5"))
    assert not prices()


def test_cs2_price_ladder_reaches_only_current_members_line(env, monkeypatch):
    anchor = refresh(monkeypatch, offers("CS"))
    base = next(x for x in env.rows if x["book"] == "underdog")
    row = dict(base, **anchor)
    env.rows[:] = [row]
    fresh()
    status, doc = get(env, "line?book=underdog&id=" + anchor["id"])
    assert status == 200
    assert doc["price_ladder"] == underdog.price_ladder(anchor)
    assert doc["record"]["offer"]["line"] == 27.5
    assert "price_ladder" not in doc["record"]
    assert get(env, "line?book=underdog&id=ALTERNATIVE")[0] == 404


@pytest.mark.parametrize("fantasy", [True, False])
def test_dota_alternatives_are_only_on_the_detail_card(isolated, monkeypatch, fantasy):
    pp_ok(monkeypatch)
    ud_loaded(offers("DOTA", fantasy))
    st, body = build()
    assert st == 200
    [record] = [r for r in body["records"] if r["offer"]["platform"] == "underdog"]
    assert "price_ladder" not in record
    rid = record["offer"]["offer_id"]
    st, doc = dota.line_doc(None, "dota", "underdog", rid)
    assert st == 200 and doc["record"]["offer"]["line"] == 27.5
    [price] = doc["price_ladder"]
    assert price["over_multiplier"] == .95 and price["line"] == 24.5 and not price["under"]
    assert "offer_id" not in price and "grade" not in price
    changed = deepcopy(dota._SNAP["index"]["underdog", rid])
    changed["player"]["id"] = "ud-other"
    changed_snap = dict(dota._SNAP, index={("underdog", rid):changed})
    assert "price_ladder" not in dota.line_doc(None, "dota", "underdog", rid, changed_snap)[1]
