"""Collection authorization does not authorize exposing unfinished member sports."""
import ast
from pathlib import Path

from sports import scheduler


def test_collection_flag_does_not_register_member_or_slip_sports(monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_HISTORY','1')
    jobs=scheduler.default_jobs()
    assert 'new-sports-history' in jobs and 'new-sports-quotes' in jobs
    assert 'new-sports-underdog' in jobs
    # Read the public registry without initializing production databases/imports.
    tree=ast.parse((Path(__file__).parents[2]/'workspace_api.py').read_text(encoding='utf-8'))
    values={}
    for node in tree.body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            name=node.targets[0].id
            if name not in ('SPORTS','READ_SPORTS','SLIP_SPORTS'):continue
            expr=ast.Expression(body=node.value)
            values[name]=eval(compile(expr,'member-registry','eval'),{'__builtins__':{}},values)
    expansion={'mlb','nhl','wnba','cbb','cfb','valorant','cod','rl'}
    assert set(values['READ_SPORTS'])=={'cs2','lol','nba','nfl','soccer','tennis','dota'}
    assert not expansion.intersection(values['SLIP_SPORTS'])


def test_collection_jobs_are_off_without_explicit_enable(monkeypatch):
    monkeypatch.delenv('SCOUT_NEW_SPORTS_HISTORY',raising=False)
    jobs=scheduler.default_jobs()
    assert 'new-sports-history' not in jobs
    assert 'new-sports-quotes' not in jobs
    assert 'new-sports-underdog' not in jobs


def test_provider_pause_keeps_history_and_other_provider_running(monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_HISTORY','1')
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PRIZEPICKS','0')
    monkeypatch.setenv('SCOUT_NEW_SPORTS_UNDERDOG','1')
    jobs=scheduler.default_jobs()
    assert 'new-sports-history' in jobs
    assert 'new-sports-quotes' not in jobs
    assert jobs['new-sports-underdog']['flag']=='SCOUT_NEW_SPORTS_UNDERDOG'
    assert jobs['new-sports-underdog']['cls']==scheduler.LIGHT


def test_provider_capture_does_not_enable_backfill_or_other_provider(monkeypatch):
    monkeypatch.delenv('SCOUT_NEW_SPORTS_HISTORY',raising=False)
    monkeypatch.setenv('SCOUT_NEW_SPORTS_UNDERDOG','1')
    monkeypatch.setenv('SCOUT_NEW_SPORTS_PRIZEPICKS','0')
    jobs=scheduler.default_jobs()
    assert 'new-sports-history' not in jobs and 'new-sports-quotes' not in jobs
    assert 'new-sports-underdog' in jobs
