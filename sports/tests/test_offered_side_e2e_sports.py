"""End-to-end regression for the Dec 1 offered-side fix d5f5338b (sports/expansion_offers.py, sports/adapters.py,
sports/lines.py), owner 2026-12-01 "Not offered - yes it is offered": a PrizePicks STANDARD line whose feed says
allowed_wager_types 'over' offers both sides. Followed past the parsers:
- soccer / tennis: JSON:API body -> expansion_offers.prizepicks -> expansion_board.save -> expansion_board.board (the
  offers the publisher reads) -> expansion_forecasts.make_forecast: the model's higher-chance side (Under here) at its own
  chance, never a forced Over at the Over's low chance (D2 soccer 'forced Over' reproducer v_forced_over.py).
- NBA / NFL: body -> adapters.pp_offers -> worker._store_offers -> store.offers (current revision) -> snapshots.offer_view
  -> snapshots.compact_quote: the board quote's "o" flags are [1, 1]; sports/lines.pp_parse (the lines archive) agrees.
Goblin / demon lines keep the feed's sides (negative controls). The list shape ['over'] is NOT read by the sports parsers
(xfail strict: see the two xfail tests; the 3 saved repo fixture bodies never send a list). Every player and number is a TEST FIXTURE
except the saved NBA body (sports/tests/fixtures/pp_nba.json, a real 'over' standard line)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from sports import adapters, config, lines, snapshots, store, worker
from sports import expansion_board as board, expansion_forecasts as model, expansion_offers as offers
from sports.contracts import utc
from sports.tests import helpers as h
from sports.tests.conftest import fixture as load_fixture
from sports.tests.test_expansion_forecasts import fixture as forecast_fixture

REAL_STD_OVER = "16111206"           # pp_nba.json: a real standard line the feed marks allowed_wager_types "over"


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('SOCCER_HALF_THIN_GUARD', 'TENNIS_HISTORY_DEPTH', 'SOCCER_GA_PRIOR', 'TENNIS_POP_SHRINK',
              'TENNIS_THIN_LEAN_CAP', 'SOCCER_FM_ZERO_FILL', 'SOCCER_SA_INPUTS', 'TENNIS_UD_CHANCE_LETTER'):
        monkeypatch.delenv(k, raising=False)


# ---------------------------------------------------------------- soccer / tennis

def _exp_body(sport, start, wager, odds_type="standard", line=4.5):
    """One PrizePicks projection (sports/tests/test_expansion_offers.pp shape) for soccer Shots or tennis 1st-set games won."""
    stat, league, dur = ("Shots", "SOCCER", "Full") if sport == "soccer" else ("1st Set Total Games Won", "TENNIS", "1st Set")
    return {'data': [{'type': 'projection', 'id': 'o1', 'attributes': {
        'stat_type': stat, 'line_score': line, 'start_time': start, 'status': 'pre_game', 'projection_type': 'Single Stat',
        'allowed_wager_types': wager, 'odds_type': odds_type},
        'relationships': {k: {'data': {'type': k, 'id': v}} for k, v in [('new_player', 'p1'), ('game', 'g1'), ('duration', 'd1')]}}],
        'included': [{'type': 'new_player', 'id': 'p1', 'attributes': {'league': league, 'name': 'Player', 'position': 'Forward'}},
                     {'type': 'duration', 'id': 'd1', 'attributes': {'name': dur}},
                     {'type': 'game', 'id': 'g1', 'attributes': {}}]}


def _board_offer(sport, wager, monkeypatch, tmp_path, odds_type="standard"):
    """Parsed, saved and read back the way the publisher reads offers (expansion_forecasts.publish -> boards.board)."""
    monkeypatch.setenv(f'SCOUT_{sport.upper()}_ENABLED', '1')
    monkeypatch.setattr(board, 'root', lambda _: tmp_path)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = utc(now + timedelta(hours=6))
    body = _exp_body(sport, start, wager, odds_type)
    parsed = offers.prizepicks(body, sport, utc(now))
    assert len(parsed) == 1, parsed
    board.save(sport, parsed, {'prizepicks': {'ok': True, 'checked_at': utc(now), 'offers': 1}}, utc(now), tmp_path)
    status, data = board.board(SimpleNamespace(query={'sport': sport}))
    assert status == 200 and len(data['offers']) == 1, (status, data)
    return data['offers'][0], utc(now)


def _facts(sport, offer, now):
    """The fixture history (sports/tests/test_expansion_forecasts.fixture), mean 3.3 per game, dated before now."""
    _, facts = forecast_fixture(sport)
    facts['event']['start'] = offer['start']
    stamp0 = datetime.fromisoformat(now.replace('Z', '+00:00'))
    for i, g in enumerate(facts['games']):
        g['date'] = g['known_at'] = (stamp0 - timedelta(days=i + 1)).isoformat()
    return facts


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_model_under_on_a_standard_over_only_line_is_the_graded_side(sport, monkeypatch, tmp_path):
    offer, now = _board_offer(sport, 'over', monkeypatch, tmp_path)
    assert offer['platform'] == 'prizepicks' and offer['variant'] == 'standard' and offer['line'] == 4.5
    assert set(offer['sides']) == {'over', 'under'}                    # the board offer carries both sides
    f, reason = model.make_forecast(offer, _facts(sport, offer, now), now)
    assert reason is None and f is not None
    nonpush = 1 - f['p_push']
    p_over, p_under = f['p_over'] / nonpush, f['p_under'] / nonpush
    assert p_under > p_over                                             # the model leans Under at 4.5 (history mean 3.3)
    assert f['side'] == 'under' and f['p_side'] == pytest.approx(p_under) and f['p_side'] == pytest.approx(max(p_over, p_under))
    assert f['grade']                                                   # every offered prop gets a letter (or Lean)


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_goblin_over_only_keeps_the_feeds_side(sport, monkeypatch, tmp_path):
    """Negative control (passes before and after the fix): an adjusted-odds line offers only what the feed lists; its
    letter is the offered side's own chance (soccer-grades-1120 decision 1)."""
    offer, now = _board_offer(sport, 'over', monkeypatch, tmp_path, odds_type='goblin')
    assert set(offer['sides']) == {'over'}
    f, reason = model.make_forecast(offer, _facts(sport, offer, now), now)
    assert reason is None and f['side'] == 'over' and f['p_side'] < 0.5


@pytest.mark.xfail(strict=True, raises=TypeError,
                   reason="expansion_offers.prizepicks looks allowed_wager_types up in a dict: a list value (['over']) raises "
                          "TypeError (unhashable) and the whole soccer / tennis PrizePicks read fails. The 3 saved repo fixture "
                          "bodies (57 projections) send a string or null, never a list; prizepicks._wager_tokens documents a "
                          "list as possible; CS2 / LoL parsers accept both shapes.")
def test_list_shaped_wager_on_a_standard_soccer_line_reads_both_sides():
    start = utc(datetime.now(timezone.utc) + timedelta(hours=6))
    rows = offers.prizepicks(_exp_body('soccer', start, ['over']), 'soccer', utc(datetime.now(timezone.utc)))
    assert len(rows) == 1 and set(rows[0]['sides']) == {'over', 'under'}


# ---------------------------------------------------------------- NBA / NFL

def _pp_body(league, wager, odds_type="standard"):
    """The saved NBA body with its real standard 'over' line (FG Attempted, not a graded market) set to a graded stat."""
    body = load_fixture("pp_nba.json")
    p, = [x for x in body["data"] if x["id"] == REAL_STD_OVER]
    p["attributes"].update(allowed_wager_types=wager, odds_type=odds_type, adjusted_odds=odds_type != "standard",
                           stat_type="Points" if league == "nba" else "Pass Yards",
                           stat_display_name="Points" if league == "nba" else "Pass Yards")
    return body


def _quote(db, league, wager, odds_type="standard"):
    lg = config.league(league)
    b = adapters.pp_offers(_pp_body(league, wager, odds_type), lg, h.T0, None)
    mine = [r for r in b.records if r.offer_id == f"pp:{REAL_STD_OVER}"]
    assert len(mine) == 1, [q for q in b.quarantine if q.get("source_key") == REAL_STD_OVER]
    worker._store_offers(db, "prizepicks", league, b, h.T0, True)
    cur = [(rid, o) for rid, o in store.offers(db, league=league) if o.offer_id == f"pp:{REAL_STD_OVER}"]
    assert len(cur) == 1
    rid, o = cur[0]
    assert o.variant == odds_type and o.stat == ("points" if league == "nba" else "pass_yds")
    q = snapshots.offer_view(rid, o, {"revision": 1})
    return o, q, snapshots.compact_quote(dict(q, last_seen_at=h.T0))


@pytest.fixture
def db(tmp_path):
    d = store.connect(tmp_path / "e2e.db")
    yield d
    d.close()


@pytest.mark.parametrize("league", ["nba", "nfl"])
def test_standard_over_only_line_quotes_both_sides_on_the_board(league, db):
    o, q, cq = _quote(db, league, "over")
    assert o.offered_sides() == ("over", "under")
    assert {s["side"]: s["offered"] for s in q["sides"]} == {"over": True, "under": True}
    assert cq["o"] == [1, 1] and cq["v"] == "standard"
    row, = [r for r in lines.pp_parse(_pp_body(league, "over"), config.league(league)) if r["offer_id"] == f"pp:{REAL_STD_OVER}"]
    assert row["sides"]["over"]["offered"] is True and row["sides"]["under"]["offered"] is True


@pytest.mark.parametrize("league", ["nba", "nfl"])
@pytest.mark.parametrize("ot", ["goblin", "demon"])
def test_goblin_demon_over_only_keep_the_feeds_side(league, ot, db):
    """Negative control (passes before and after the fix)."""
    o, q, cq = _quote(db, league, "over", odds_type=ot)
    assert o.offered_sides() == ("over",) and cq["o"] == [1, 0]
    row, = [r for r in lines.pp_parse(_pp_body(league, "over", ot), config.league(league)) if r["offer_id"] == f"pp:{REAL_STD_OVER}"]
    assert row["sides"]["under"]["offered"] is False


@pytest.mark.xfail(strict=True,
                   reason="adapters.pp_offers compares allowed_wager_types with string values only: a list value (['over']) "
                          "on a standard NBA/NFL line is quarantined as unknown_wager_types (the line is dropped, not "
                          "two-sided). sports/lines.pp_parse reads it as both sides. The 3 saved repo fixture bodies (57 "
                          "projections) never send a list. d5f5338b keeps unknown field values excluded: whether a list "
                          "counts as unknown is an owner call.")
def test_list_shaped_wager_on_a_standard_nba_line_is_kept_two_sided():
    b = adapters.pp_offers(_pp_body("nba", ["over"]), config.league("nba"), h.T0, None)
    mine = [r for r in b.records if r.offer_id == f"pp:{REAL_STD_OVER}"]
    assert len(mine) == 1 and mine[0].offered_sides() == ("over", "under")
