import pytest
from sports.new_sports import facts


def test_fact_capacity_reserves_incoming_payload_and_preserves_existing(tmp_path, monkeypatch):
    at = '2026-12-11T01:00:00Z'
    assert facts.append(tmp_path, 'cbb', 'roster', '1', {'starter': 'old'}, at)
    path = tmp_path / 'pregame.db'
    size = sum(p.stat().st_size for p in (path, path.with_name(path.name + '-wal')) if p.exists())
    monkeypatch.setattr(facts, 'MAX_BYTES', size + 8192)
    with pytest.raises(RuntimeError, match='capacity'):
        facts.append(tmp_path, 'cbb', 'roster', '1', {'starter': 'new', 'detail': 'x' * 20000},
                     '2026-12-11T02:00:00Z')
    assert facts.as_of(tmp_path, 'cbb', 'roster', '1', '2026-12-11T03:00:00Z')['facts'] == {'starter': 'old'}
    monkeypatch.setattr(facts, 'MAX_BYTES', 0)
    assert not facts.append(tmp_path, 'cbb', 'roster', '1', {'starter': 'old'}, '2026-12-11T03:00:00Z')


def test_new_fact_not_available_before_fetch_or_backdated(tmp_path):
    at='2026-12-11T01:00:00Z'
    facts.append(tmp_path,'cbb','roster','1',{'starter':'old','observed_at':at},at)
    assert facts.as_of(tmp_path,'cbb','roster','1','2026-12-11T00:59:59Z') is None
    assert facts.as_of(tmp_path,'cbb','roster','1',at)['facts']['starter']=='old'
    with pytest.raises(ValueError):facts.append(tmp_path,'cbb','roster','1',{'starter':'new'},'2026-12-11T00:00:00Z')


def test_corrections_append_and_identical_polls_preserve_first_known_time(tmp_path):
    assert facts.append(tmp_path,'nhl','event','1',{'lineup':'A'},'2026-12-11T01:00:00Z')
    assert not facts.append(tmp_path,'nhl','event','1',{'lineup':'A'},'2026-12-11T02:00:00Z')
    assert facts.append(tmp_path,'nhl','event','1',{'lineup':'B'},'2026-12-11T03:00:00Z')
    assert facts.append(tmp_path,'nhl','event','1',{'lineup':'A'},'2026-12-11T04:00:00Z')
    assert facts.as_of(tmp_path,'nhl','event','1','2026-12-11T03:30:00Z')['facts']['lineup']=='B'
    assert facts.as_of(tmp_path,'nhl','event','1','2026-12-11T04:00:00Z')['facts']['lineup']=='A'
    assert facts.as_of(tmp_path,'mlb','event','1','2026-12-11T04:00:00Z') is None
