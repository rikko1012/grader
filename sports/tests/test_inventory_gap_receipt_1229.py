"""A changing provider clock should be diagnosable after the next successful refresh."""
import json
import pytest

from sports import listed, listed_coverage as audit
from sports.tests.test_major_inventory_1226 import PP, UD, NOW, dogdoc, run, slate, switches  # noqa: F401
from sports.tests.test_nba_fixture_minute_1228 import delayed


def omit(monkeypatch, sport):
    write = listed.write

    def drop(root, lg, book, doc):
        if lg == sport:
            doc = dict(doc, rows=[], ladders=[])
        return write(root, lg, book, doc)

    monkeypatch.setattr(listed, 'write', drop)


@pytest.mark.parametrize('book,lg,source,count', [(PP,'nba',slate,5), (UD,'nfl',dogdoc,1)])
def test_gap_survives_recovery_without_inflating_loss(tmp_path, monkeypatch, book, lg, source, count):
    with monkeypatch.context() as m:
        omit(m, lg)
        gap = run(tmp_path, book, source())
    assert gap['state'] == 'partial' and gap['missing'] == count
    proof = gap['last_gap']
    assert proof['at'] == NOW and proof['missing'] == count
    assert sum(proof['observations'].values()) == count and audit.alerts([gap])
    ok = run(tmp_path, book, source(), NOW + 1)
    assert ok['state'] == 'ok' and ok['same'] == count and not ok['missing'] and not audit.alerts([ok])
    assert ok['last_gap'] == proof
    assert 'last_gap' not in run(tmp_path, book, source(), NOW + 21601)
    assert len(audit._path(tmp_path, book).read_bytes()) < audit.MAX_STATUS


@pytest.mark.parametrize('delay,tag', [
    (0, 'fixture_due'), (100, 'quote_later'), (300, 'quote_earlier'),
])
def test_clock_mismatch_stays_missing_without_independent_proof(tmp_path, delay, tag):
    doc, atoms = delayed(lead=60)
    atoms['game']['start_time'] = listed.iso(NOW + delay)
    result = run(tmp_path, PP, doc)
    assert result['state'] == 'partial' and result['missing'] == 1
    assert result['last_gap']['observations'] == {tag: 1}
    assert result['locked_fixture'] == 0


@pytest.mark.parametrize('mode', ['name', 'count', 'past', 'future', 'negative', 'size', 'wrong-book', 'invalid-json'])
def test_no_untrusted_proof_is_reissued(tmp_path, mode):
    previous = dict(book=PP, at=NOW, last_gap={'nba':dict(at=NOW, missing=1, observations={'quote_later':1})})
    proof = previous['last_gap']['nba']
    if mode == 'name': proof['observations'] = {'Player':1}
    if mode == 'count': proof['missing'] = 2
    if mode == 'past': proof['at'] = NOW - 21600
    if mode == 'future': proof['at'] = NOW + 5
    if mode == 'negative': proof['observations'] = {'quote_later':2,'quote_earlier':-1}
    if mode == 'size': previous['extra'] = 'a' * (audit.MAX_STATUS + 1)
    if mode == 'wrong-book': previous['book'] = UD
    audit._path(tmp_path, PP).write_text(json.dumps(previous) if mode != 'invalid-json' else '{')
    output = run(tmp_path, PP, slate(), NOW + 1)
    assert output['state'] == 'ok' and 'last_gap' not in output


def test_failed_file_does_not_override_complete_audit(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        omit(m, 'nba')
        prior = run(tmp_path, PP, slate())
    monkeypatch.setattr(listed,'write',lambda *a:None)
    blocked = run(tmp_path, PP, slate(), NOW + 2)
    assert blocked['incomplete'] == 1
    assert blocked['last_gap'] == prior['last_gap'] and audit.alerts([blocked])
