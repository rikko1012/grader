"""Checked full-game PP ladder facts must stay separate from projections."""
import json
import sqlite3
from copy import deepcopy

import pytest

import grade_every
import workspace_listings as listings
from history_point import ladders, nba_forms, offer_stats
from sports import listed, listed_research, listed_stats, names
from tests.test_fantasy_parts_view_1226 import NOW, PP, clock  # noqa: F401


def slate():
    row = ["1000", NOW + 3600, "123", "222", "One Player", "GSW", "DEN", "G",
           "points", "Points", "full_game", 19.5, True, True, 0]
    offers = []
    for i, (stat, (label, _, _)) in enumerate(nba_forms.MILESTONES.items(), 1):
        assert listed.stat_key("nba", label, label, True) == stat
        alt = [str(1000 + i), *row[1:8], stat, label, "full_game", .5, True, None, 0]
        offers.append(("demon", alt))
    return row, offers


def source(tmp_path, broken=None):
    row, offers = slate()
    root = tmp_path / "period"
    root.mkdir()
    book = dict(league="nba", book=PP, at=NOW-1, v=1, rows=[row], ladders=ladders.pack(offers, [row]))
    listed._path(root, "nba", PP).write_text(json.dumps(book, separators=(",", ":")), encoding="utf8")
    db = sqlite3.connect(tmp_path / "games.db")
    db.executescript("""
        CREATE TABLE sports_game_games(league,event_id,start,home_id,away_id,home_abbr,away_abbr,
         n_plays,pbp_source,participants,ended_at,fetched_at,completed,season_type,state,box_source);
        CREATE TABLE sports_game_players(league,event_id,player_key,athlete_id,player,team_id,opp_id,
          starter,played,stats);
    """)
    for i, raw in enumerate([(14, 10, 10, 0, 1), (19, 9, 5, 0, 1), (13, 10, 9, 0, 1),
                             (4, 9, 10, 10, 1), (13, 19, 22, 3, 4)]):
        start = NOW - 86400 * (i + 1)
        fetched = NOW + 1 if i == 4 else start + 9000
        eid = str(500 + i)
        db.execute("""INSERT INTO sports_game_games VALUES
            ('nba', ?, ?, '1', '2', 'GS', 'DEN', 0, '', 1, ?, ?, 1, 2, 'post', 'full')""",
                   (eid, listed.iso(start), listed.iso(start + 7200), listed.iso(fetched)))
        facts = dict(zip(listed_stats.CATEGORIES, raw), minutes=35)
        if i == 1 and broken is not None:
            facts["blocks"] = broken
        db.execute("""INSERT INTO sports_game_players VALUES
            ('nba', ?, ?, '101', ?, '1', '2', 1, 1, ?)""", (eid, names.key(row[4]), row[4], json.dumps(facts)))
    db.commit()
    db.close()
    report = listed_research.run(root, at=NOW)
    assert report == {"nba": 1}, report
    proof = json.loads((root / "listed-nba-stats.json").read_bytes())
    assert list(proof["series"]) == [offer_stats.binding("nba", row)]
    status, body, _ = listed.response(root, "nba", NOW)
    assert status == 200
    doc = json.loads(body)
    assert doc == dict(books=[book], research=proof)
    return doc


def records(src):
    view = listings.build("nba", None, src, NOW)
    body, *_ = grade_every.build("nba", view["body"], now=NOW)
    return view, {x["market"]["stat"]: x for x in json.loads(body)["records"]}


def test_verified_boxes_to_held_card_without_estimate(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    src = source(tmp_path)
    assert len(src["research"]["nba_milestones"]) == 2
    view, got = records(src)
    before = deepcopy(src)
    before["research"].pop("nba_milestones")
    _, old = records(before)
    assert got["points"] == old["points"]
    for stat, hits in zip(nba_forms.MILESTONES, ((1, 0, 1, 1), (1, 0, 0, 0))):
        rec = got[stat]
        offer = rec["offer"]
        assert not old[stat]["history"]["l10"] and offer == old[stat]["offer"]
        assert rec["price_ladder_only"] and rec["view_only"] and not rec["slip_ok"]
        assert not rec.get("manual_track") and not rec.get("point_estimate")
        assert not any(rec["scout"].get(k) for k in ("grade", "units", "side", "ap", "p_side", "projection", "model_version"))
        assert rec["history"]["l10"] == dict(n=4, over=sum(hits), under=4-sum(hits), push=0)
        status, raw = listings.line(view, PP, offer["offer_id"])
        assert status == 200
        assert [g["value"] for g in json.loads(raw)["history"]["series"]] == list(hits)


@pytest.mark.parametrize("broken", [-1, True, .2, "0"])
def test_missing_or_invalid_component_never_drops_a_game_into_an_optimistic_subset(tmp_path, broken):
    src = source(tmp_path, broken)
    assert "nba_milestones" not in src["research"]


def test_binding_time_scope_and_receipt_must_all_match(tmp_path, monkeypatch):
    src = source(tmp_path)
    proof = src["research"]
    row, offers = slate()
    first = offers[0][1]
    def lookup(r):
        return nba_forms.lookup(proof, r, NOW, milestone=True)
    assert lookup(first)
    assert not nba_forms.lookup(proof, first, NOW)
    for i, v in enumerate((first[0], first[1]+1, "124", "223", "One Player Sr", "IND", "MIA",
                           "F", offers[1][1][8], "Points", "first_half", 1.5, None, True, 1)):
        if i:
            changed = first.copy()
            changed[i] = v
            assert not lookup(changed)
    for k, v in (("at", NOW+1), ("at", NOW-2400), ("league", "nfl")):
        assert not nba_forms.lookup(dict(proof, **{k:v}), first, NOW, milestone=True)
    _, item = next(iter(proof["nba_milestones"].values()))
    item[1][0][2] = 7
    assert sum(bool(lookup(r)) for _, r in offers) == 1
    monkeypatch.setenv("SPORTS_NBA_LATE_FORM", "0")
    assert not any(lookup(r) for _, r in offers)


def test_budget_identity_and_model_isolation():
    row, offers = slate()
    first = offers[0][1]
    assert not nba_forms.Pregame([first], offer_stats.binding).milestones
    cache = nba_forms.Pregame([row, first], offer_stats.binding)
    key = offer_stats.binding("nba", row)
    cache.bind({key: "101"})
    for i in range(3):
        cache.observe("101", str(i), listed.iso(NOW - (i+1)*86400), "DEN",
                      listed_stats.box("nba", {k: 9 for k in listed_stats.CATEGORIES}))
    regular = {key:["101", [], None]}
    doc = b'{"series":{}}'
    assert cache.append_milestones(doc, regular, NOW, 5000, 1e20) != doc
    assert cache.append_milestones(doc, regular, NOW, len(doc)+10, 1e20) == doc
    assert cache.append_milestones(doc, regular, NOW, 5000, 0) == doc
    assert cache.append_milestones(doc, {}, NOW, 5000, 1e20) == doc
    cache.histories["101"][0][-1]["double_double"] = 1
    assert cache.append_milestones(doc, regular, NOW, 5000, 1e20) == doc


def test_wrong_side_or_group_or_primary_never_uses_alternate_proof(tmp_path):
    src = source(tmp_path)
    pp = src["books"][0]
    row, offers = slate()
    special = offers[0][1]
    stat = special[8]
    for wrong in ([("goblin", special)], [("demon", special[:11]+[.5, None, True, 0])],
                  [offers[0], ("demon", ["1004", *special[1:11], 1.5, True, None, 0])]):
        pp["ladders"] = ladders.pack(wrong, [row])
        assert not records(src)[1][stat]["history"]["l10"]
    pp["ladders"] = []
    pp["rows"].append(special)
    assert not records(src)[1][stat]["history"]["l10"]


def test_conflicting_native_identities_do_not_grant_milestone_access():
    row, offers = slate()
    other = row[:]
    other[3] = "999"
    assert not nba_forms.Pregame([row, other, offers[0][1]], offer_stats.binding).milestones
    other = row[:]
    other[4] = "Something Else"
    assert not nba_forms.Pregame([row, other, offers[0][1]], offer_stats.binding).milestones


def test_milestone_input_error_isolated_from_main_publication(tmp_path, monkeypatch):
    def malformed(*args):
        raise ValueError("invalid optional box")
    monkeypatch.setattr(nba_forms.Pregame, "append_milestones", malformed)
    src = source(tmp_path)
    _, got = records(src)
    assert "nba_milestones" not in src["research"]
    assert got["points"]["history"]["l10"]
    assert all(not got[key]["history"]["l10"] for key in nba_forms.MILESTONES)
