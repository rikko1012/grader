"""Settlement-only headshot recovery on verified maps."""
from unittest.mock import Mock

import pytest

import cs2_late_scores as late
import hltv
import ops_freshness


def game(number=1, hs=None, **kw):
    return dict(hltv_match=100, number=number, kills=12, headshots=hs,
                map="de_mirage" if number==1 else "de_nuke", **kw)


def cursor():
    cur = Mock()
    cur.fetchall.return_value = [(1,12,0,7,"Mirage","cito"),(2,12,10,7,"Nuke","cito")]
    return cur


def test_zero_is_a_count_and_existing_rows_are_never_replaced():
    rows = [game(),game(2,4)]
    c = cursor()
    first,second = late.fill(c, [42], rows)
    assert first["headshots"] == 0 and first["headshot_source"] == "cito"
    assert second["headshots"] == 4 and "headshot_source" not in second
    assert rows[0]["headshots"] is None
    c.execute.assert_called_once_with(late.SQL, (100,42))
    for sql in (late.SQL, ops_freshness.HS_SQL):
        for check in ("f.matchid", "f.number", "f.mapid", "f.playerid", "f.teamid", "f.k", "map_headshots"):
            assert check in sql


def test_no_request_for_ambiguous_partial_or_complete_rows():
    c = cursor()
    for ids,rows in (([42],[game(1,3)]),([42],[game(partial=True)]),([],[game()]),
                     ([42,44],[game()]),([42],[game(),game()]),([42],[game(),dict(game(2),hltv_match=99)])):
        assert late.fill(c,ids,rows) is rows
    c.execute.assert_not_called()


@pytest.mark.parametrize("bad", [(1,11,0,7,"Mirage","cito"),(1,12,13,7,"Mirage","cito"),
                                (1,12,4,7,"Dust2","cito"),(2,12,4,7,"Mirage","cito"),
                                (1,12,4,7,"Mirage","other"),(1,12,None,7,"Mirage","cito")])
def test_reject_wrong_identity_and_invalid_results(bad):
    c = cursor()
    c.fetchall.return_value = [bad]
    assert late.fill(c,[42],[game()])[0]["headshots"] is None


def test_pair_requires_identical_kills_and_both_maps(monkeypatch):
    rows=[game(),game(2,8)]
    monkeypatch.setattr(hltv,"_series_rows",lambda *args: rows)
    orig=dict(found=True,headshots=None,maps=["de_mirage","de_nuke"],kills=24)
    c=cursor()
    evidence = {}
    assert late.pair(c,[42],100,orig,evidence)==8
    assert evidence == {"per_map": [[12,0],[12,8]], "headshot_sources": ["cito","hltv"]}
    for change in (dict(kills=23),dict(maps=orig["maps"][::-1]),dict(partial=True),dict(found=False)):
        assert late.pair(c,[42],100,dict(orig,**change)) is None
    assert late.pair(c,[42],101,orig) is None
    rows[1]["partial"]=True
    assert late.pair(c,[42],100,orig) is None
    rows.pop()
    assert late.pair(c,[42],100,orig) is None


@pytest.mark.parametrize("hs", [13, -1, True, 1.5, float("inf"), float("nan")])
def test_recovered_map_does_not_validate_an_impossible_existing_headshot_count(monkeypatch, hs):
    rows = [game(), game(2, hs)]
    monkeypatch.setattr(hltv, "_series_rows", lambda *args: rows)
    orig = dict(found=True, headshots=None, maps=["de_mirage", "de_nuke"], kills=24)
    evidence = {}
    assert late.pair(cursor(), [42], 100, orig, evidence) is None
    assert not evidence and rows[0]["headshots"] is None


def test_legacy_reader_only_on_missing_optional_table():
    class MissingTable(Exception):
        pgcode = "42P01"

    c=cursor()
    c.execute.side_effect=MissingTable('relation "feed_map_hs" does not exist')
    rows=[game()]
    assert late.fill(c,[42],rows) is rows
    c.execute.side_effect=MissingTable("map_headshots")
    with pytest.raises(MissingTable):
        late.fill(c,[42],rows)
    c.execute.side_effect=TimeoutError("feed_map_hs")
    with pytest.raises(TimeoutError):
        late.fill(c,[42],rows)
