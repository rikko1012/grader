"""valcod-1220 (web side): workspace_valcod turns the sports snapshot's per-map facts into card filter fields (data only)."""
import workspace_valcod as wv


def test_web_enrich_adds_filter_fields_for_card_rows():
    row = {'offer': {'stat': 'kills'},
           'valcod': {'v': 1, 'stat': 'kills',
                      'games': {'E1': [[1, 'Haven', 'jett', 26, 18], [2, 'Lotus', 'jett', 17, 15]],
                                'E2': [[1, 'Den', 'Search & Destroy', 11, 9], [2, 'Raid', 'Hardpoint', None, 30]]},
                      'filters': {'maps': [['Haven', 1], ['Lotus', 1]], 'agents': [['jett', 2]]}}}
    games = [{'value': 33}, {'value': 99}]
    f = wv.apply('valorant', row, games, ['E1', 'E9'])
    g = games[0]
    assert g['maps'] == ['Haven', 'Lotus'] and g['values'] == [18, 15] and g['agents'] == ['jett', 'jett']
    assert (g['overtime'], g['high_round'], g['blowout'], g['rounds']) == (True, True, True, 43)
    assert games[1] == {'value': 99}                                      # unknown event: untouched
    assert f['flags'] == {'high_round': 1, 'blowout': 1, 'overtime': 1} and f['agents'] == [['jett', 2]]
    # splits from the receipt keep theirs; facts that disagree with them are refused
    shared = [{'position': 1, 'value': 18}, {'position': 2, 'value': 15}]
    games = [{'value': 33, 'splits': shared}]
    wv.apply('valorant', row, games, ['E1'])
    assert games[0]['splits'][0]['map'] == 'Haven' and 'map' not in shared[0]  # copied, never mutating the snapshot
    bad = [{'value': 33, 'splits': [{'position': 1, 'value': 5}, {'position': 2, 'value': 15}]}]
    wv.apply('valorant', row, bad, ['E1'])
    assert 'map' not in bad[0]['splits'][0]
    # CoD: S&D flags only from S&D maps; rounds only when every map is S&D
    cod = {'offer': {'stat': 'kills'}, 'valcod': dict(row['valcod'], filters={'maps': [], 'modes': []})}
    games = [{'value': 39}]
    wv.apply('cod', cod, games, ['E2'])
    assert games[0]['modes'] == ['Search & Destroy', 'Hardpoint'] and games[0]['high_round'] is True
    assert 'rounds' not in games[0] and games[0]['blowout'] is False
    # switch off / other sport / stat mismatch: nothing
    games = [{'value': 33}]
    assert wv.apply('nhl', row, games, ['E1']) is None and games == [{'value': 33}]
    assert wv.apply('valorant', {**row, 'offer': {'stat': 'deaths'}}, games, ['E1']) is None

