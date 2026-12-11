import json
from datetime import date
from sports.new_sports import archive


def test_valorant_advances_only_completed_page_and_stops_at_year(tmp_path,monkeypatch):
    pages=[]
    monkeypatch.setattr(archive.collect,'targets',lambda sport,day,c,page:pages.append(page) or [])
    reports=iter([{'cycle_complete':False,'newest_start':'2026-12-01T00:00:00+00:00'},
                  {'cycle_complete':True,'newest_start':'2026-12-01T00:00:00+00:00'},
                  {'cycle_complete':True,'newest_start':'2025-10-01T00:00:00+00:00'}])
    monkeypatch.setattr(archive.collect,'collect',lambda *a,**k:next(reports))
    for _ in range(3):report=archive.batch('valorant',date(2026,12,11),tmp_path,client=object())
    assert pages==[1,1,2]
    assert report['year_cycle_complete']
    assert json.loads((tmp_path/'valorant/archive.json').read_text())['page']==1


def test_cod_discovers_completed_matches_from_event_not_guessed_ids(tmp_path,monkeypatch):
    calls=[]
    class Client:
        def get(self,url):calls.append(url);return url
    def page(url):
        if url.endswith('/matches'):
            return {'allEvents':[{'id':1245,'end_date':'2026-12-13'},{'id':1,'end_date':'2024-12-01'}]}
        return {'matches':[{'id':358256,'status':'complete'},{'id':358257,'status':'upcoming'}]}
    monkeypatch.setattr(archive.history,'cod_page',page)
    targets=[]
    def collect(*a,**kw):targets.extend(kw['target_list']);return {'cycle_complete':True}
    monkeypatch.setattr(archive.collect,'collect',collect)
    report=archive.batch('cod',date(2026,12,11),tmp_path,client=Client())
    assert calls==['https://breakingpoint.gg/matches','https://breakingpoint.gg/events/1245']
    assert [x[1]['id'] for x in targets]==[358256]
    assert report['year_cycle_complete'] and report['archive_events']==1
