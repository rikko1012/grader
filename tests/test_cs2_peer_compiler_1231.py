"""Offline tests for the pre-switch CS2 reference compiler. No private exports required."""
import csv
import gzip
import json
from types import SimpleNamespace

import pytest

from scripts import build_cs2_peer_refs as compiler


START = "2026-10-27T13:30:00.000+00:00"
LOG = "2026-10-27T00:04:52+00:00"
KEY = (31779, "sdaim", "nemesis")
SCHEMA = "match date event lan map_no map player team opp k d ek ed adr eadr kast ekast rating swing hs own opp_score"


def page(root, folder, data, name="page"):
    path = root / folder / (name + ".json.gz")
    path.parent.mkdir(exist_ok=True)
    with gzip.open(path, "wt", encoding="utf8") as f:
        json.dump(data, f)


def archive(root, *rows):
    path = root / "prop_grades.csv.gz"
    with gzip.open(path, "wt", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.fixture
def case():
    # Public match and scoreboard fields, with a local test forecast packet.
    schedule = dict(original=START, start_lo=START, start_hi=START, relisted=[], decision="unchanged",
                    original_from="prizepicks listing at the first forecast", rule_verified=False,
                    source="HLTV schedule time of match 2399706")
    result = dict(source="hltv", identity="canonical match", hltv_match=2399706, maps_used=[1, 2],
                  per_map=[[8, 4], [12, 5]], rounds=[18, 17], won=[False, False], schedule=schedule)
    p = dict(id=15371, player_id=31779, player="Sdaim", team="Nemesis", opponent="Inner Circle",
             match_slug="inner-circle-esports-vs-team-nemesis-cs-27-10-2026", match_start=START, logged_at=LOG,
             book="prizepicks", prop="hs", scope="12", line=14.5, line_type="standard", actual=9.,
             status="settled", on_board=1, test=2, market_id="16245090", result=json.dumps(result),
             actual_maps='["de_nuke", "de_mirage"]')
    p["lambda"] = 16.28
    grade = dict(book=p["book"], line_id=p["market_id"], start_time="2026-10-27T13:30:00Z",
                 player="Sdaim", team="Nemesis", opponent="Inner Circle", market="headshots", maps="1-2",
                 line="14.5", odds_type="standard", status="graded", result="lower", actual="9.0",
                 map_values="4+5", matchid="2399706")
    game = dict(id=2399706, player_id=23047, player="Sdaim", team="Nemesis", opponent="Inner Circle",
                team_id=13355, opp_id=13117, date="2026-10-27",
                maps=[[1, "nuke", 8, 17, None, 4, 5, 13], [2, "mirage", 12, 13, None, 5, 4, 13]])
    compact = dict(id=99201, pick_id=p["id"], kind="first", logged_at=LOG, match_start=START)
    perf = dict(hltv_player_ids=[23047], hltv_opp_team=13117, round_share=dict(team_id=13355, opp_id=13117))
    data = dict(prop="hs", scope="12", line_type="standard", is_standin=False, roster_confirmed=True, perf=perf)
    full = dict(compact, inputs=data, line=14.5, **{"lambda": 16.28})
    return SimpleNamespace(p=p, grade=grade, game=game, compact=compact, full=full)


def forecasts(root, case):
    page(root, "fcompact", {"rows": [case.compact]})
    page(root, "finputs", {"rows": [case.full]})
    return compiler.firsts(root, "finputs"), compiler.firsts(root, "fcompact")


def audited_row(case):
    return dict(forecast_id="fc:99201", pick_id=case.p["id"], made_at=LOG, start=START, start_canonical=START,
                event_id="hltv:2399706", line=case.p["line"], projection_mean=case.p["lambda"],
                made_after_match_earliest_listed_start=False, made_after_match_first_settlement=False,
                suspect_inplay=False, revision_kind="first")


def test_archived_forecasts_exact_receipt_and_unique_identity(tmp_path, case):
    raw = audited_row(case)
    path = tmp_path / "sample.jsonl.gz"
    for n in (1, 2):
        with gzip.open(path, "wt", encoding="utf8") as f:
            f.write(json.dumps(dict(raw, forecast_id="fc:1")) + "\n")
            f.write((json.dumps(raw) + "\n") * n)
        if n == 2:
            with pytest.raises(ValueError, match="Duplicate audited"):
                compiler.prior_forecasts(path, {"fc:99201"})
            continue
        found = compiler.prior_forecasts(path, {"fc:99201"})
        assert list(found) == ["fc:99201"]
        receipt = found["fc:99201"]
        assert compiler.archived(case.p, 2399706, receipt, False)
        slug = dict(receipt, event_id="slug:" + case.p["match_slug"])
        assert compiler.archived(case.p, 2399706, slug, True)
        assert not compiler.archived(case.p, 2399706, slug, False)
        assert not compiler.archived(case.p, 2399706, None, False)
        assert compiler.archived(case.p, 2399706, None, True)


@pytest.mark.parametrize("field,value", [
    ("pick_id", 2), ("made_at", START), ("start", LOG), ("line", 14), ("projection_mean", 10),
    ("start_canonical", "2026-10-27T00:34:51Z"), ("start_canonical", "invalid"),
    ("revision_kind", "revision"), ("event_id", "hltv:2399707"), ("made_after_match_earliest_listed_start", True),
    ("made_after_match_first_settlement", True), ("suspect_inplay", True), ("suspect_inplay", None)])
def test_earliest_forecast_conflict_never_overridden_by_a_second_witness(case, field, value):
    row = audited_row(case)
    row[field] = value
    assert not compiler.archived(case.p, 2399706, row, True)
    assert not compiler.archived(case.p, 2399706, row, False)


def test_firsts_bind_ids_and_utc_cutoff(tmp_path, case):
    cutoff = "2026-12-04T19:00:00-05:00"
    page(tmp_path, "finputs", {"rows": [case.full, dict(case.full, kind="update"),
                                         dict(case.full, logged_at=cutoff)]})
    rows = compiler.firsts(tmp_path, "finputs")
    assert list(rows) == [15371]
    f = rows[15371]
    assert (f["id"], f["pids"], f["team"], f["opp"], f["opponent"]) == (99201, [23047], 13355, 13117, 13117)
    assert (f["line"], f["projection"], f["prop"], str(f["scope"])) == (14.5, 16.28, "hs", "12")
    assert f["confirmed"] is True and f["standin"] is False


@pytest.mark.parametrize("folder", ["fcompact", "finputs"])
@pytest.mark.parametrize("conflict", [dict(id=99202), dict(pick_id=15372)])
def test_duplicate_pick_or_forecast_reference_across_pages(tmp_path, case, folder, conflict):
    row = case.compact if folder == "fcompact" else case.full
    page(tmp_path, folder, {"rows": [row]})
    page(tmp_path, folder, {"rows": [dict(row, **conflict)]}, "second")
    with pytest.raises(ValueError):
        compiler.firsts(tmp_path, folder)


def test_one_confirmed_or_two_distinct_unconfirmed_witnesses(tmp_path, case):
    entries, first = forecasts(tmp_path, case)
    players = {15371: case.p}
    assert compiler.fingerprint(players, entries, first) == {KEY: (23047, 13355, True)}
    entries[15371]["confirmed"] = False
    assert not compiler.fingerprint(players, entries, first)
    players[15372] = dict(case.p, id=15372)
    first[15372] = dict(case.compact, pick_id=15372, id=99202)
    entries[15372] = dict(entries[15371], id=99202)
    assert compiler.fingerprint(players, entries, first) == {KEY: (23047, 13355, False)}


@pytest.mark.parametrize("pick,entry", [
    ({"test": 1}, {}), ({"test": False}, {}), ({"on_board": True}, {}), ({"on_board": 2}, {}),
    ({"book": "unknown"}, {}), ({"player_id": True}, {}), ({"team": ""}, {}),
    ({}, {"id": 99209}), ({}, {"line": 14}), ({}, {"projection": 16.3}), ({}, {"logged_at": START}),
    ({}, {"pids": [23047, 23048]}), ({}, {"pids": []}), ({}, {"standin": True}), ({}, {"team": 0}),
    ({}, {"opp": 7654}), ({}, {"opponent": 7654}), ({}, {"opp": 13355, "opponent": 13355}),
])
def test_bad_witness_cannot_certify_another_game(tmp_path, case, pick, entry):
    entries, first = forecasts(tmp_path, case)
    entries[15371].update(entry)
    assert not compiler.fingerprint({15371: dict(case.p, **pick)}, entries, first)


@pytest.mark.parametrize("old,pid,team", [(31779, 23048, 13355), (31780, 23047, 13355), (31779, 23047, 5555)])
def test_cross_game_identity_ambiguity_cancels_original_binding(tmp_path, case, old, pid, team):
    entries, first = forecasts(tmp_path, case)
    players = {15371: case.p, 15372: dict(case.p, id=15372, player_id=old)}
    first[15372] = dict(case.compact, pick_id=15372, id=99202)
    entries[15372] = dict(entries[15371], id=99202, pids=[pid], team=team)
    assert KEY not in compiler.fingerprint(players, entries, first)


def test_duplicate_grade_remains_ambiguous_and_other_book_is_independent(tmp_path, case):
    g = case.grade
    path = archive(tmp_path, g, dict(g, line="14"), g, dict(g, book="underdog"))
    grades = compiler.grade_archive(path)
    assert not grades.get(("prizepicks", "16245090"))
    assert grades["underdog", "16245090"] == dict(g, book="underdog")


def test_exact_market_rejects_conflicting_offer_and_result_fields(tmp_path, case):
    grade = compiler.grade_archive(archive(tmp_path, case.grade))["prizepicks", "16245090"]
    assert compiler.exact_market(case.p, case.game, grade)
    for field, value in dict(book="underdog", line_id="16245091", start_time=LOG, player="r3salt", team="Other",
                             opponent="Inner Circle Academy", market="kills", maps="1-3", line="14", odds_type="alt",
                             status="void", result="higher", actual="10", map_values="5+4", matchid="2399707").items():
        assert not compiler.exact_market(case.p, case.game, dict(grade, **{field: value})), field
    assert not compiler.exact_market(case.p, case.game, None)


@pytest.fixture
def files(tmp_path, case):
    rows = [[2399706, "2026-10-27", "Test event", False, n, name, 23047, 13355, 13117, k, d,
             *([None] * 8), hs, own, opp] for n, name, k, d, _, hs, own, opp in case.game["maps"]]
    board = dict(cols=SCHEMA.split(), rows=rows, players={"23047": "Sdaim"},
                 teams={"13355": ["Nemesis"], "13117": ["Inner Circle"]})
    page(tmp_path, "hltv", board)
    forecasts(tmp_path, case)
    page(tmp_path, "picks", {"picks": [case.p]})
    snapshot = tmp_path / "empty.jsonl.gz"
    snapshot.write_bytes(gzip.compress(b""))
    return tmp_path, archive(tmp_path, case.grade), snapshot


def test_compiler_rejects_duplicate_pick_between_files(tmp_path, case, files):
    page(tmp_path, "picks", {"picks": [dict(case.p, opponent="Other")]}, "second")
    with pytest.raises(ValueError, match="Duplicate pick"):
        compiler.make(*files)


def test_direct_packet_compiles_only_ids_and_checksum(files):
    row, = compiler.make(*files)
    assert row[:-1] == [2399706, 23047, 13355, 13117, "hs", "12", 15371, 99201]
    assert len(row[-1]) == 64 and int(row[-1], 16) > 0
    assert json.loads(compiler.encode([row])) == [row]


@pytest.mark.parametrize("issue", ["opponent", "player", "test", "inferred", "line_type", "stat", "scope",
                                   "other_opponent_id", "other_team_id", "other_player_id", "standin"])
def test_direct_conflict_is_not_repaired_by_another_forecast(tmp_path, case, files, issue):
    # A separate qualifying record corroborates this name and team, never the disputed listing.
    other = dict(case.p, id=15372, result=None)
    page(tmp_path, "picks", {"picks": [other]}, "second")
    page(tmp_path, "fcompact", {"rows": [dict(case.compact, pick_id=15372, id=99202)]}, "second")
    page(tmp_path, "finputs", {"rows": [dict(case.full, pick_id=15372, id=99202)]}, "second")
    packet = case.full["inputs"]
    if issue in ("opponent", "player", "test", "inferred"):
        case.p.update({"opponent": {"opponent": "Other"}, "player": {"player": "r3salt"},
                       "test": {"test": 1}, "inferred": {"on_board": 2}}[issue])
    elif issue in ("stat", "scope", "line_type", "standin"):
        packet.update({"stat": {"prop": "kills"}, "scope": {"scope": "123"},
                       "line_type": {"line_type": "alternate"}, "standin": {"is_standin": True}}[issue])
    elif issue == "other_player_id":
        packet["perf"]["hltv_player_ids"] = [20709]
    elif issue == "other_team_id":
        packet["perf"]["round_share"]["team_id"] = 12345
    else:
        packet["perf"]["hltv_opp_team"] = packet["perf"]["round_share"]["opp_id"] = 12345
    page(tmp_path, "picks", {"picks": [case.p]})
    page(tmp_path, "finputs", {"rows": [case.full]})
    with pytest.raises(ValueError, match="No supported"):
        compiler.make(*files)
