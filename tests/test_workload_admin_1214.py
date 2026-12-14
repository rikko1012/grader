"""Exercise the real admin handler and its other picklog readers in the same process."""
import picklog
import server
import dota_capture
from tests.test_audit13_site import get


def test_no_member_access_and_the_three_native_locations_are_read_only(tmp_path, monkeypatch):
    from forecast_feedback import workload_evidence as evidence
    previous = evidence.response
    calls = []

    def inspect(folder, sport, query):
        calls.append((sport, folder))
        return previous(folder, sport, query)

    monkeypatch.setattr(evidence, 'response', inspect)
    monkeypatch.setattr(server, 'ADMIN_TOKEN', 'test-only-read-1214')
    monkeypatch.setattr(picklog, 'DB', tmp_path / 'cs2' / 'picks.db')
    monkeypatch.setattr(server, 'LOL_CENTER', tmp_path / 'league')
    monkeypatch.setattr(dota_capture, 'journal_dir', lambda: tmp_path / 'dota')
    monkeypatch.delenv('LOL_CENTER_DB', raising=False)
    url = '/admin/workload-evidence.json?sport='
    headers = {'X-Admin-Token': 'test-only-read-1214'}
    assert get(url + 'cs2').code != 200 and not calls
    assert get(url + 'nba', headers=headers).code == 400 and not calls
    for s, directory in (('cs2','cs2'),('lol','league'),('dota','dota')):
        h = get(url + s, headers=headers)
        assert h.code == 200 and h.body()['status'] == 'no_capture'
        assert calls[-1] == (s, tmp_path / directory)
        assert any(k.lower()=='cache-control' and 'no-store' in v for k,v in h.sent)
    monkeypatch.setenv('LOL_CENTER_DB', str(tmp_path / 'custom' / 'league.db'))
    assert get(url + 'lol', headers=headers).code == 200
    assert calls[-1] == ('lol', tmp_path / 'custom')
    assert not list(tmp_path.iterdir())
