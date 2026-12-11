import pytest
from sports.new_sports.collect import Client, response_limit

INDEX='https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard?dates=20261205&limit=500&groups=50'


@pytest.mark.parametrize('url,expected',[
    (INDEX,8_000_000),
    (INDEX.replace('/scoreboard','/summary'),2_000_000),
    (INDEX.replace('site.api.espn.com','other.example'),2_000_000),
    (INDEX.replace('https:','http:'),2_000_000),
])
def test_only_known_scoreboard_indexes_get_larger_bound(url,expected):
    assert response_limit(url)==expected


@pytest.mark.parametrize('url,size,succeeds',[
    (INDEX,2_356_746,True),
    (INDEX.replace('/scoreboard','/summary'),2_356_746,False),
    (INDEX,8_000_001,False),
])
def test_large_college_slate_does_not_stall_history_but_limits_remain(monkeypatch,url,size,succeeds):
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def raise_for_status(self):pass
        def iter_content(self,chunk):
            remaining=size
            while remaining:
                n=min(chunk,remaining);remaining-=n;yield b' '*n
    monkeypatch.setattr('requests.get',lambda *a,**k:Response())
    monkeypatch.setattr('sports.new_sports.collect.time.sleep',lambda *a:None)
    if succeeds:assert len(Client().get(url))==size
    else:
        with pytest.raises(ValueError,match='bounded size'):Client().get(url)
