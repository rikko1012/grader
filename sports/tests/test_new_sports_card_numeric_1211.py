"""Accepted numeric source values must render identically in research cards."""
import copy

import pytest

from sports.new_sports import research, store
from sports.tests.test_new_sports_1210 import rows


@pytest.mark.parametrize('sport,market',[
    ('wnba','pra'),('cbb','pra'),('cfb','pass_yds'),('mlb','hits'),
    ('nhl','shots_on_goal'),('valorant','kills'),('cod','kills'),
])
def test_numeric_strings_render_same_history_without_mutating_source(sport,market):
    parts=research.MARKETS[sport][market]
    row=next(r for r in rows(sport) if all(k in r['stats'] for k in parts))
    text=copy.deepcopy(row)
    text['stats']={k:str(v) for k,v in text['stats'].items()}
    before=copy.deepcopy(text)
    store.validate(text)  # The canonical source contract already accepts these.
    kw={'before':'2026-12-15T00:00:00Z','scope':row['scope']}
    if sport in ('valorant','cod'):
        kw['positions']=[int(row['scope'].removeprefix('map'))]
    numeric=research.card([row],sport,row['player_id'],market,10.5,**kw)
    got=research.card([text],sport,row['player_id'],market,10.5,**kw)
    assert got['games'] and got==numeric
    assert text==before
