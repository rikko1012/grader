import json
from sports.model import daily
from sports import containment


def test_status_streams_old_calibration_logs_instead_of_loading_every_row(monkeypatch,tmp_path):
    monkeypatch.setattr(daily,'paths',lambda:{'state':tmp_path/'absent.json','cal_log':tmp_path/'log.jsonl'})
    class Log:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def __iter__(self):return (json.dumps({'i':i})+'\n' for i in range(10000))
        def readlines(self):raise AssertionError('Unbounded calibration log read')
    monkeypatch.setattr(daily,'open',lambda *a,**k:Log(),raising=False)
    monkeypatch.setattr(containment,'load',lambda:({},None))
    monkeypatch.setattr(containment,'snapshot',lambda:{})
    result=daily.admin_view()
    assert [x['i'] for x in result['cal_mi_log']]==list(range(9960,10000))
