"""soccer-history-1203: the member card's game series follows the forecast's input rules (xc-1 targets, the
Josh King FotMob link, LIVE since unpark-3-1220: unset = on, "0" = rollback) without importing sports/ into the esports web process. Lives in tests/ because
sports/tests may not import root modules (sports/tests/test_sports_isolation.py)."""
from pathlib import Path

KING = 'soccer:player:espn:409541'
CLUB_PLAYERS = {'soccer:player:espn:' + k for k in ('236322', '297370', '238318', '395625')}


def test_club_links_roll_back_only_the_detail_source(monkeypatch):
    import workspace_expansion as wx
    espn = {"source":"espn", "event_id":"s", "value":2}
    detail = {"source":"fotmob", "event_id":"t", "value":3}
    for athlete in CLUB_PLAYERS:
        evidence = {"identity":{"player_id":athlete}, "games":[detail,espn]}
        monkeypatch.setenv("SOCCER_FM_LINK_1203", "0")
        assert wx.member_games(evidence) == [espn]
        monkeypatch.setenv("SOCCER_FM_LINK_1203", "1")
        assert wx.member_games(evidence) == [detail,espn]


def test_card_series_drops_what_the_forecast_may_not_read(monkeypatch):
    import workspace_expansion as wx
    own = [{'event_id': 'o', 'date': '2026-11-20', 'value': 30, 'source': 'espn'}]
    fm = [{'event_id': 'f', 'date': '2026-11-21', 'value': 31, 'source': 'fotmob'}]
    tagged = [{'event_id': 't', 'date': '2026-11-22', 'value': 2, 'source': 'espn', 'competition': 'ita.1'}]
    king = {'identity': {'player_id': KING, 'competition': 'eng.1'}, 'games': tagged + fm + own}
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '0')
    monkeypatch.setenv('SOCCER_XCOMP_HISTORY', '1')
    assert wx.member_games(king) == own                    # xc-1 not applicable (no target) + King link rolled back
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    assert wx.member_games(king) == fm + own
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)
    assert wx.member_games(king) == fm + own               # unpark-3-1220: unset = the link is on (live default)
    for off in ('0', 'off', ''):
        monkeypatch.setenv('SOCCER_FM_LINK_1203', off)     # only '1' / unset is on, exactly as on the sports service
        assert wx.member_games(king) == own, off
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    monkeypatch.setattr(wx, 'XCOMP_PASSED_TARGETS', frozenset({'eng.1'}))
    assert wx.member_games(king) == tagged + fm + own
    other = {'identity': {'player_id': 'soccer:player:espn:1', 'competition': 'eng.1'}, 'games': fm + own}
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '0')
    assert wx.member_games(other) == fm + own              # only the gated player's FotMob rows are hidden


def test_card_rules_mirror_the_forecast_side_and_import_nothing_from_sports():
    import subprocess
    import sys
    import workspace_expansion as wx
    # equality with the sports-side values: sports/tests/test_soccer_history_1203.py (reads this module's source)
    assert wx.XCOMP_PASSED_TARGETS == frozenset() and wx.GATED_FOTMOB_PLAYERS == frozenset({KING} | CLUB_PLAYERS)
    code = ("import sys, workspace_expansion as wx; "
            "wx.member_games({'identity': {'player_id': 'soccer:player:espn:409541', 'competition': 'eng.1'}, "
            "'games': [{'source': 'fotmob', 'competition': 'ita.1'}]}); "
            "print(sorted(m for m in sys.modules if m == 'sports' or m.startswith('sports.')))")
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=str(Path(wx.__file__).parent))
    assert out.returncode == 0 and out.stdout.strip() == '[]', out.stderr[-500:]


def test_board_accepts_a_forecast_carrying_a_prior_shrink_record():
    import copy
    import workspace_expansion as wx
    from tests.test_expansion_main_board import forecast_fixture, forecast_key, source
    doc = source('soccer')
    offer = doc['offers'][0]
    facts = doc['research'][wx._key(offer)]
    f = dict(forecast_fixture(offer, facts), prior_shrink={'version': 'ps-1', 'lambda': .3, 'p_over_model': .8,
                                                           'p_under_model': .2})
    assert wx._forecast(offer, facts, {forecast_key(offer): copy.deepcopy(f)}) == f
