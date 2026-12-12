"""VLR start times (lc-1212): vlr.gg's data-utc-ts is US Eastern wall time. Read as UTC, every Valorant event sat 5 h
(4 h in summer) before the PrizePicks start and no Valorant offer could pass identity.resolve's 15-minute start check."""
import json
import re
from pathlib import Path

import pytest

from sports.new_sports import esports_entities as es, history, identity, offers

FIX = Path(__file__).parent / 'fixtures' / 'new_sports_1210'
AT = '2026-12-10T20:00:00+00:00'


def test_vlr_page_proves_its_timestamp_is_eastern():
    html = (FIX / 'valorant.html').read_text(encoding='utf-8')
    block = re.search(r'data-utc-ts="2026-12-10 06:35:00"[^>]*>\s*5:35 AM CST', html)
    assert block, 'fixture shows data-utc-ts 06:35 as 5:35 AM CST (11:35 UTC)'
    assert all(r['start'] == '2026-12-10T11:35:00+00:00' for r in history.vlr_match(html, '798094', AT))


@pytest.mark.parametrize('value,expected', [
    ('2026-12-10 23:00:00', '2026-12-11T04:00:00+00:00'),     # EST, UTC-5
    ('2026-07-10 23:00:00', '2026-07-11T03:00:00+00:00'),     # EDT, UTC-4
])
def test_vlr_start_follows_new_york_time(value, expected):
    assert history.vlr_start(value) == expected


@pytest.mark.parametrize('value', ['2026-11-01 01:30:00', '2026-03-08 02:30:00'])
def test_vlr_start_refuses_dst_repeat_and_gap(value):
    with pytest.raises(ValueError):
        history.vlr_start(value)


def test_captured_prizepicks_valorant_offers_now_join_the_vlr_roster():
    e, players = es.valorant((FIX / 'vlr_upcoming.html').read_text(encoding='utf-8'), '795965', AT)
    assert e['start'] == '2026-12-11T04:00:00+00:00'
    rows = offers.prizepicks(json.loads((FIX / 'pp_valorant.json').read_text(encoding='utf-8')), 'valorant', AT)['offers']
    assert rows and all(o['start'] == e['start'] for o in rows)
    proofs = [identity.resolve(o, [e], players, now='2026-12-10T20:05:00+00:00') for o in rows]
    assert all(p['resolved'] and p['event_id'] == 'valorant:vlr:795965' for p in proofs)
    # the start check itself is unchanged: a 5 h difference still refuses
    shifted = dict(e, start='2026-12-10T23:00:00+00:00')
    assert not identity.resolve(rows[0], [shifted], players, now='2026-12-10T20:05:00+00:00')['resolved']
