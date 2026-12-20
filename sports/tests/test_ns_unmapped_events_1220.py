"""sweep-1220 NS-2 / NS-3: the coverage table counts whole unmapped games and suffix-only name misses. Read-only counters."""
import json

from sports.new_sports import coverage_audit as ca
from sports.tests.test_new_sports_shadow_1211 import NOW, build, offer


def test_a_game_no_offer_could_map_is_counted_once(tmp_path):
    build(tmp_path, [offer('o1'), offer('o2', line=16.5),
                     offer('o3', event_id='wnba:prizepicks:g2', teams=['CCC', 'DDD'], team='CCC', opponent='DDD'),
                     offer('o4', line=9.5, event_id='wnba:prizepicks:g2', teams=['CCC', 'DDD'], team='CCC',
                           opponent='DDD')])
    out = ca.audit(tmp_path, 'wnba', now=NOW)
    assert out['offers'] == 4
    assert out['unmapped_events'] == {'events': 1, 'offers': 2, 'examples': [
        {'platform': 'prizepicks', 'event_id': 'wnba:prizepicks:g2', 'offers': 2}]}
    # The buckets are unchanged: the counter is an addition, never a second bucket.
    assert sum(out['buckets'].values()) == 4
    assert 'suffix_name_misses' not in out


def test_a_partly_mapped_game_is_not_an_unmapped_game(tmp_path):
    build(tmp_path, [offer('o1'), offer('o2', player='Somebody Else', player_id='wnba:prizepicks:p2')])
    out = ca.audit(tmp_path, 'wnba', now=NOW)
    assert out['buckets'].get('refused:identity:unverified_player_event_team') == 1
    assert out['unmapped_events']['events'] == 0


def test_suffix_only_misses_are_counted_for_college_rosters(tmp_path):
    build(tmp_path, [offer('c1', sport='cbb', event_id='cbb:prizepicks:g1', player_id='cbb:prizepicks:p1')],
          sport='cbb', history=False)
    path = tmp_path / 'cbb' / 'rosters' / 'T1.json'
    doc = json.loads(path.read_text())
    doc['players'][0]['name'] = 'Pat One III'
    path.write_text(json.dumps(doc))
    out = ca.audit(tmp_path, 'cbb', now=NOW)
    assert out['offers'] == 1, out
    assert out['suffix_name_misses'] == 1
    assert out['unmapped_events']['events'] == 1


def test_suffix_stems():
    people = [{'name': n} for n in ('Bruce Branch III', 'Isaac Williams IV', 'Paul McNeil Jr.', 'Lee Beebe Jr',
                                    'Emmett Mosley V', 'Plain Name', 'Ivan', 'Jr.')]
    assert ca._suffix_stems('cbb', people) == {'brucebranch', 'isaacwilliams', 'paulmcneil', 'leebeebe', 'emmettmosley'}
    assert ca._suffix_stems('nhl', people) is None
