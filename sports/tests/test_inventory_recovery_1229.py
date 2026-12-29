"""Only a missing offer in this successful slate can advance the next scheduled read."""
from contextlib import closing
import json
import sqlite3

import pytest

from sports import listed, listed_coverage as audit, net, pp_slate as pp, ud_slate as ud
from sports.new_sports import quotes
from sports.tests.test_inventory_gap_receipt_1229 import omit
from sports.tests.test_major_inventory_1226 import PP, UD, chunks, dogdoc, NOW, slate, switches  # noqa: F401


def once(root, book, t, missed=False, patch=None):
    def reader(path):
        if missed == 'held':
            raise net.HttpError(429, 'https://example.org', not_before=t + 200, held=True)
        source, fixture = (pp, slate) if book == PP else (ud, dogdoc)
        with pytest.MonkeyPatch.context() as m:
            if missed:
                omit(m, 'nba' if book == PP else 'nfl')
            result = source.save_stream(path, chunks(fixture()), t)
        if patch:
            receipt = audit._path(root, book)
            raw = json.loads(receipt.read_text())
            patch(raw)
            receipt.write_text(json.dumps(raw))
        return result
    return quotes.combined(root, platform=book, clock=lambda:t, reader=reader)


@pytest.mark.parametrize('book', [PP, UD])
def test_next_turn_only_in_normal_worker_then_restore_cadence(tmp_path, book):
    result = once(tmp_path, book, NOW, True)
    assert result['retry_at'] == NOW + 60 and result['inventory_recheck'] is True
    assert once(tmp_path, book, NOW + 55)['status'] == 'paced'
    healthy = once(tmp_path, book, NOW + 61)
    assert healthy['retry_at'] == NOW + 181 and not healthy.get('inventory_recheck')
    file = ('underdog-' if book == UD else '') + 'quote-jobs.db'
    with closing(sqlite3.connect(tmp_path / file)) as db:
        assert db.execute('select count(*) from sends').fetchone()[0] == 2
    again = once(tmp_path, book, NOW + 185, True)
    assert again['retry_at'] == NOW + 305 and not again.get('inventory_recheck')


@pytest.mark.parametrize('edge', ['incomplete', 'same_count', 'other_generation', 'disabled', 'lower_cap'])
def test_unknown_mismatch_never_accelerates(tmp_path, edge, monkeypatch):
    def patch(receipt):
        if edge == 'incomplete':
            receipt['sports']['nba']['incomplete'] = 1
        if edge == 'same_count':
            receipt['sports']['nba']['missing'] = 3
        if edge == 'other_generation':
            receipt['at'] -= 1
    if edge == 'disabled':
        monkeypatch.setenv('SCOUT_INVENTORY_RECHECK_1229', '0')
    if edge == 'lower_cap':
        monkeypatch.setenv('SCOUT_NEW_SPORTS_PP_SEND_CAP', '15')
    result = once(tmp_path, PP, NOW, True, patch)
    assert result['retry_at'] == NOW + 120 and not result.get('inventory_recheck')


def test_provider_hold_always_wins(tmp_path):
    assert once(tmp_path, PP, NOW, True)['inventory_recheck']
    result = once(tmp_path, PP, NOW+61, 'held')
    assert result['retry_at'] == NOW+262
    assert not result.get('inventory_recheck')
    assert once(tmp_path, PP, NOW+160)['status'] == 'paced'


def test_sustained_gap_does_not_spin_and_window_rearms(tmp_path):
    assert once(tmp_path, PP, NOW, True)['inventory_recheck']
    for elapsed in [60, 180, 300, 420, 1660]:
        result = once(tmp_path, PP, NOW+elapsed, True)
        assert result['retry_at'] == NOW + elapsed + 120
    assert once(tmp_path, PP, NOW+1801, True)['inventory_recheck']
