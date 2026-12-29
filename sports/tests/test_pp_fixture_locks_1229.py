"""Prior authenticated kickoff survives a short pregame PP clock correction."""
from copy import deepcopy
import json

import pytest

from history_point import ladders
from sports import listed, listed_coverage as audit, pp_fixture_locks as clocks, pp_slate as pp
from sports.tests.test_created_slate_1213 import chunks, observed
from sports.tests.test_pp_period_evidence_1226 import switches  # noqa: F401

TIP = listed.timestamp("2026-12-29T01:00:00Z")
APP = "prizepicks"


def slate(code="NBA", tip=TIP, gid="207497", external="s5WtuHCqyMl2SpkXm2bQuu4I"):
    doc, rel, game, q = observed()
    key = code + "_game_" + external
    game.update(start_time=listed.iso(tip), external_game_id=key)
    game["metadata"].update(league_name=code, game_id=key)
    rel["league"]["name"] = rel["new_player"]["league"] = code
    rel["new_player"].update(combo=False, name="First Player")
    rel["duration"]["name"] = "Full"
    doc["included"][-1]["id"] = gid
    single = doc["data"][-1]
    single["id"] = "18597131"
    single["relationships"]["game"]["data"]["id"] = gid
    stat, extra = ("Points", "Rebounds") if code == "NBA" else ("Receiving Yards", "Receptions")
    q.update(league_ppid=code, event_type="team", game_id=key, description="SAS", start_time=listed.iso(tip),
             projection_type="Single Stat", stat_type=stat, stat_display_name=stat, allowed_wager_types="under_or_over")
    for i, label in enumerate((stat, extra)):
        alt = deepcopy(single)
        alt["id"] = str(18597132 + i)
        alt["attributes"].update(odds_type="demon", stat_type=label, stat_display_name=label, line_score=10.5,
                                 allowed_wager_types="over")
        doc["data"].append(alt)
    doc["meta"]["total_count"] = len(doc["data"])
    return doc, game


def publish(root, doc, at, sport="nba"):
    pp.save_stream(root / pp.FILE, chunks(doc), at)
    source = pp.listed_now(root / pp.FILE)
    report = next(r for r in audit.status(root, {APP: source}, at + 1) if r.get("sport") == sport)
    return report, json.loads(listed._path(root, sport, APP).read_bytes())


@pytest.mark.parametrize("code", ["NBA", "NFL"])
@pytest.mark.parametrize("delay", [60, 600, 780, 1200])
def test_before_and_after_repeated_short_move(tmp_path, code, delay):
    lg = code.lower()
    original = slate(code)[0]
    first, before = publish(tmp_path, original, TIP - 296, lg)
    assert first["same"] == 3 and "prior_locks" not in before
    moved = slate(code, TIP + delay)[0]
    for at in (TIP - 60, TIP - 1):
        status, table = publish(tmp_path, moved, at, lg)
        assert status["expected"] == status["same"] == status["published"] == 3
        assert status["state"] == "ok" and table["prior_locks"] == {"207497": [TIP, TIP + delay]}
        left, right = before["rows"][0], table["rows"][0]
        assert right == [left[0], TIP + delay, *left[2:], TIP]
        groups = list(ladders.unpack(table, at))
        assert len(groups) == 2 and len(list(ladders.additional(table, at))) == 1
        for key, [(kind, row)] in groups:
            assert kind == "demon" and row[11:] == [10.5, True, None, 0, TIP]
            assert row[1] == TIP + delay and key == ladders.identity(row)
        assert not list(ladders.unpack(table, TIP))
    for at in (TIP, TIP + delay - 1):
        status, table = publish(tmp_path, moved, at, lg)
        assert not table["rows"] and not table.get("ladders")
        assert status["state"] == "ok" and status["inactive"] == status["locked_fixture"] == 3
        assert not status["missing"] and not status["started_fixture"] and not status["expected"]
    evidence = (tmp_path / clocks.FILE).read_bytes()
    assert len(evidence) <= clocks.MAX_BYTES and b"Player" not in evidence and b"18597131" not in evidence


def test_closed_even_after_gap_or_failed_write_of_next_receipt(tmp_path, monkeypatch):
    publish(tmp_path, slate()[0], TIP - 296)
    # One feed can omit the game or show a different fixture before reinstating it.
    publish(tmp_path, slate(gid="32000", external="anotherGame")[0], TIP + 30)
    previous = clocks.os.replace

    def no_receipt(src, dest):
        if dest.name == clocks.FILE:
            raise OSError
        return previous(src, dest)

    monkeypatch.setattr(clocks.os, "replace", no_receipt)
    # The Dec 29 CLE / BOS capture still said created at 01:12:35, after
    # the actual 01:10:43 start recorded by this same provider a minute later.
    report, table = publish(tmp_path, slate(tip=TIP + 780)[0], TIP + 755)
    assert report["locked_fixture"] == 3 and not table["rows"] and not table["ladders"]


@pytest.mark.parametrize("case", ["wrong_external", "wrong_native", "reversed", "different_team", "large",
                                  "next_day", "subminute", "different_local_day", "other_sport"])
def test_independent_fixtures_and_real_reschedules_are_untouched(tmp_path, case):
    publish(tmp_path, slate()[0], TIP - 296)
    args = dict(tip=TIP + 600)
    if case == "wrong_external":
        args.update(external="DifferentGame")
    if case == "wrong_native":
        args.update(gid="207498")
    if case == "large":
        args.update(tip=TIP + 21 * 60)
    if case == "next_day":
        args.update(tip=TIP + 86400)
    if case == "subminute":
        args.update(tip=TIP + 601)
    if case == "other_sport":
        args.update(code="NFL")
    doc, game = slate(**args)
    teams = game["metadata"]["game_info"]["teams"]
    if case == "reversed":
        teams["away"], teams["home"] = teams["home"], teams["away"]
    if case == "different_team":
        teams["home"]["abbreviation"] = "POR"
    if case == "different_local_day":
        game["start_time"] = "2026-12-28T20:10:00-05:00"
    report, table = publish(tmp_path, doc, TIP + 1, args.get("code", "NBA").lower())
    assert report["same"] == 3 and not report["locked_fixture"]
    assert "prior_locks" not in table and len(table["rows"][0]) == 15


@pytest.mark.parametrize("bad", ["bad_metadata", "live", "repeat_game", "corrupt", "oversize", "future"])
def test_no_hold_from_unverified_earlier_clock(tmp_path, bad):
    doc, game = slate()
    if bad == "bad_metadata":
        game["metadata"]["game_id"] = "NBA_game_bad"
    if bad == "live":
        game["is_live"] = True
    if bad == "repeat_game":
        doc["included"].append(deepcopy(doc["included"][-1]))
    publish(tmp_path, doc, TIP - 296)
    path = tmp_path / clocks.FILE
    if bad == "corrupt":
        path.write_bytes(b"{")
    if bad == "oversize":
        path.write_bytes(path.read_bytes() + b" " * clocks.MAX_BYTES)
    if bad == "future":
        _, rows = json.loads(path.read_bytes())
        path.write_text(json.dumps([TIP + 400, rows]))
    report, table = publish(tmp_path, slate(tip=TIP + 600)[0], TIP)
    assert report["same"] == 3 and "prior_locks" not in table


def test_uncorroborated_later_quote_still_warns(tmp_path):
    publish(tmp_path, slate()[0], TIP - 296)
    doc, _ = slate(tip=TIP + 780)
    doc["data"][-1]["attributes"]["start_time"] = listed.iso(TIP + 900)
    report, table = publish(tmp_path, doc, TIP + 755)
    assert report["locked_fixture"] == 2 and report["missing"] == 1 and report["state"] == "partial"
    assert report["last_gap"]["observations"] == {"quote_later": 1}
    assert not table["rows"] and not table["ladders"]


@pytest.mark.parametrize("bad", ["expired", "bad_proof", "wrong_start", "bad_line", "bad_ladder"])
def test_server_checks_the_earlier_deadline_even_with_legacy_web(tmp_path, bad):
    publish(tmp_path, slate()[0], TIP - 296)
    _, table = publish(tmp_path, slate(tip=TIP + 600)[0], TIP - 60)
    if bad == "bad_proof":
        table["prior_locks"]["207497"][0] += 60
    if bad == "wrong_start":
        table["prior_locks"]["207497"][1] += 60
    if bad == "bad_line":
        table["rows"][0].pop()
    if bad == "bad_ladder":
        table["ladders"][0][0][-1] += 1
    listed.write(tmp_path, "nba", APP, table)
    at = TIP if bad == "expired" else TIP - 1
    answer, = json.loads(listed.response(tmp_path, "nba", at)[1])["books"]
    assert len(answer["rows"]) == int(bad == "bad_ladder")
    assert len(answer["ladders"]) == {"bad_line": 2, "bad_ladder": 1}.get(bad, 0)
