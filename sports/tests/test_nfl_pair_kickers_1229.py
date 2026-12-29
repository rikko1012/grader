"""Only verified, individual Q1 kicks from the same final and offer belong on a pair card."""
from copy import deepcopy
import json
import sqlite3
import time

import pytest

from history_point import ladders, offer_stats, paired, paired_games as cards
from sports import listed, listed_research as research, listed_stats, names, paired_games as worker, research_periods
from sports.games import store
from sports.tests.test_nfl_form_ids_1226 import collect as forms
from sports.tests.test_nfl_pair_history_1226 import NOW, START, pair, render, single


def _play(pid, quarter, yards, made=True):
    people = [dict(id=pid, role="kicker")]
    if made:
        people.append(dict(id=pid, role="scorer"))
    return dict(period=quarter, type="Field Goal Good" if made else "Field Goal Missed",
                yards=yards, athletes=json.dumps(people))


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setenv("SPORTS_PAIRED_FORMS", "1")
    monkeypatch.setenv("SCOUT_PP_LADDERS", "1")
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(store.SCHEMA.format(ID="INTEGER PRIMARY KEY", REAL="REAL"))
    start = NOW - 86400
    db.execute("""INSERT INTO sports_game_games
        (league,event_id,start,ended_at,fetched_at,home_id,away_id,home_abbr,away_abbr,
         completed,state,season_type,box_source,pbp_source,participants,n_plays)
        VALUES ('nfl','701',?,?,?,'a','b','IND','CIN',1,'post',2,'full','full',1,5)""",
               (listed.iso(start), listed.iso(start + 9000), listed.iso(start + 9500)))
    rows = [single(0), single(1)]
    for i, r in enumerate(rows):
        r[4] = r[4].replace("Punter", "Kicker")
        r[7:10] = ["K", "field_goals", "FG Made"]
        stats = dict(field_goals=2-i, fg_att=2, extra_points=0, xp_att=0, kicking_points=3*(2-i))
        facts = {listed_stats.NFL_FIELDS[k]: v for k, v in stats.items()}
        facts["kicking.longFieldGoalMade"] = (45, 36)[i]
        db.execute("""INSERT INTO sports_game_players
            (league,event_id,athlete_id,team_id,opp_id,player,player_key,played,stats)
            VALUES ('nfl','701',?,?,?,?,?,1,?)""",
                   (str(91+i), "ab"[i], "ba"[i], r[4], names.key(r[4]), json.dumps(facts)))
    # One existing split triggers the ordinary play read for both athletes.
    rows.append(["305", *rows[0][1:8], offer_stats.PP_NFL, "Fantasy Score", "first_half", *rows[0][11:]])
    for i, scope in enumerate(("full_game", "first_half", "q1")):
        row = pair("FG Made", "K", scope)
        row[0], row[4], row[11] = str(306+i), "One Kicker + Two Kicker", .5
        rows.append(row)
    plays = [_play("91", 1, 45), _play("92", 1, 32, False), _play("92", 2, 36),
             dict(period=3, type="Timeout", athletes="[]"), _play("91", 4, 22)]
    for n, play in enumerate(plays, 1):
        play.update(seq=n, play_id=str(n))
    yield db, rows, plays
    db.close()


def collect(db, rows, plays, periods=None):
    db.execute("DELETE FROM sports_game_plays_z WHERE league='nfl' AND event_id='701'")
    store._put_plays(db, "nfl", "701", [[p.get(k) for k in store.PLAY_PACK_COLS] for p in plays])
    kicks = {}
    series = research.compute(db, "nfl", rows, NOW, time.monotonic() + 4, fantasy_parts={}, pair_kicks=kicks,
                              periods=periods)
    return series, kicks


def prove(db, rows, series, kicks):
    raw = worker.extension(db, rows, series, NOW, time.monotonic() + 3, research.team, "nfl", kicks)
    doc = dict(v=1, league="nfl", at=NOW, series=series)
    if raw:
        doc.update(json.loads(b'{"v":1' + raw))
    return doc


def test_direct_makes_and_observed_zero_keep_their_own_period_and_athlete(feed):
    db, rows, plays = feed
    original = deepcopy(rows)
    series, kicks = collect(*feed)
    assert research.compute(db, "nfl", rows, NOW, time.monotonic() + 4, fantasy_parts={}) == series
    proof = prove(db, rows, series, kicks)
    opened = render(rows, proof)
    assert rows == original
    for row, values in zip(rows[-3:], ([2, 1], [1, 1], [1, 0])):
        card = opened[paired.signature("nfl", row)][1]
        assert [p["games"][0]["value"] for p in card["players"]] == values
        assert card["period"] == row[10] and card["line"] == row[11]
    assert card["source"] == "ESPN final boxes and plays"
    assert not card["common"] and not any(card[k] for k in ("over", "under", "equal"))
    assert "projection" not in card and "grade" not in card
    assert not paired.parse("nfl", rows[-1], NOW)
    assert not cards.parse("nfl", pair("Kicking Points", "K", "q1"), NOW)
    assert not cards.parse("nfl", pair("FG Made", "K", "q2"), NOW)
    assert worker.token(rows, NOW, "nfl") != worker.token(rows[:-1], NOW, "nfl")


def test_second_player_alternate_only_uses_exact_slot_never_an_alternate_price(feed, tmp_path):
    db, rows, _ = feed
    series, kicks = collect(*feed)
    proof = prove(db, rows, series, kicks)
    other = rows.pop(1)
    other[11:14] = [2.5, True, None]
    book = dict(v=1, book="prizepicks", league="nfl", at=NOW, rows=rows,
                ladders=ladders.pack([("demon", other)], rows))
    event = dict(id="nfl:espn:999", id_kind="canonical", status="scheduled", start_utc=listed.iso(START))

    def open_card():
        return cards.cards(rows, proof, {}, {(START, ("CIN", "IND")): event}, NOW,
                           str, listed.timestamp, "nfl", book)

    signature = paired.signature("nfl", rows[-1])
    assert open_card()[signature][1]["line"] == .5
    selected = forms(tmp_path, book, proof, at=NOW)
    assert [r["offer_id"] for r in selected] == [rows[-3][0]]
    no_quarter = deepcopy(proof)
    del no_quarter["pair_games"][cards.key(rows[-1], "nfl")]
    assert forms(tmp_path, book, no_quarter, at=NOW) == selected
    del book["ladders"]
    assert not open_card()


def test_same_count_play_correction_supersedes_warm_quarter_proof(feed, tmp_path, monkeypatch):
    db, rows, plays = feed
    monkeypatch.setenv("SPORTS_PERIOD_SUMMARIES_1213", "1")
    key = cards.key(rows[-1], "nfl")
    for step in ("cold", "warm", "disputed"):
        if step == "disputed":
            plays[0]["athletes"] = json.dumps([dict(id="91", role="kicker"), dict(id="92", role="scorer")])
        with research_periods.Summaries(tmp_path, "nfl") as periods:
            series, kicks = collect(*feed, periods=periods)
            assert periods.hits == int(step == "warm")
        proof = prove(db, rows, series, kicks)
        assert (key in proof["pair_games"]) == (step != "disputed")


@pytest.mark.parametrize("case", [
    "wrong_scorer", "missing_scorer", "ambiguous_kicker", "penalty", "distance",
    "incomplete", "duplicate", "missing_quarter", "no_q1_attempt", "wrong_box", "wrong_pat",
    "partial", "missing_participants", "unverified_revision", "changed_team", "expired", "clock",
    "unmatched", "alias", "transplant", "missing_parts", "mismatched_score", "negative",
    "wrong_bucket", "bad_half", "bad_overtime", "missing_quarter_proof",
])
def test_disputed_quarter_cannot_be_inferred_from_another_period_or_player(feed, case):
    db, rows, plays = feed
    if case == "wrong_scorer":
        plays[0]["athletes"] = json.dumps([dict(id="91", role="kicker"), dict(id="92", role="scorer")])
    elif case == "missing_scorer":
        plays[0]["athletes"] = json.dumps([dict(id="91", role="kicker")])
    elif case == "ambiguous_kicker":
        plays[0]["athletes"] = json.dumps([dict(id=pid, role="kicker") for pid in ("91", "92")])
    elif case == "penalty":
        plays[0]["penalty"] = 1
    elif case == "distance":
        plays[0]["yards"] = 44
    elif case == "incomplete":
        db.execute("UPDATE sports_game_games SET n_plays=6")
    elif case == "duplicate":
        plays[0]["play_id"] = "2"
    elif case == "missing_quarter":
        plays[3]["period"] = 4
    elif case == "no_q1_attempt":
        plays[1]["period"] = 2
    elif case in ("wrong_box", "wrong_pat"):
        stats = json.loads(db.execute("SELECT stats FROM sports_game_players WHERE athlete_id='91'").fetchone()[0])
        stats[listed_stats.NFL_FIELDS["fg_att" if case == "wrong_box" else "xp_att"]] += 1
        db.execute("UPDATE sports_game_players SET stats=? WHERE athlete_id='91'", (json.dumps(stats),))
    elif case == "partial":
        db.execute("UPDATE sports_game_games SET pbp_source='partial'")
    elif case == "missing_participants":
        db.execute("UPDATE sports_game_games SET participants=0")
    series, kicks = collect(*feed)
    key = ("91", "701", "q1")
    if case == "missing_parts":
        kicks[key][1][2][0].pop()
    elif case == "mismatched_score":
        kicks[key][1][2][0][1] = 0
    elif case == "negative":
        kicks[key][1][2][0][4] = -1
    elif case == "wrong_bucket":
        kicks[key][1][2][0][:] = [1, 0, 0, 1, 0, 0]  # Same score, wrong events.
    elif case == "bad_half":
        kicks["91", "701"][1][0] = 2
    elif case == "bad_overtime":
        kicks["91", "701"][2] = True
    elif case == "missing_quarter_proof":
        del kicks[key]
    elif case == "unverified_revision":
        db.execute("UPDATE sports_game_games SET fetched_at=?", (listed.iso(NOW - 1),))
    elif case == "changed_team":
        db.execute("UPDATE sports_game_players SET team_id='b' WHERE athlete_id='91'")
    proof = prove(db, rows, series, kicks)
    if case == "transplant":
        proof["pair_games"][cards.key(rows[-1], "nfl")] = proof["pair_games"][cards.key(rows[-2], "nfl")]
    elif case == "unmatched":
        rows[1][2] = "999"
    elif case == "alias":
        rows.insert(0, ["400", *rows[1][1:3], "700", *rows[1][4:]])
    result = render(rows, proof, at=NOW + paired.TTL if case == "expired" else NOW,
                    event={"lock_utc": listed.iso(NOW)} if case == "clock" else None)
    assert paired.signature("nfl", rows[-1]) not in result
    if case in ("wrong_scorer", "no_q1_attempt", "bad_half", "unverified_revision", "missing_quarter_proof"):
        assert paired.signature("nfl", rows[-3]) in result
