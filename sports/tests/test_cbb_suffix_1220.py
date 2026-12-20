"""sweep-1220 NS-3: Underdog omits Sr./II/III/IV/V as well as Jr. No real account data."""
import pytest

from sports.new_sports import cbb_roster, identity
from sports.tests import test_cbb_roster_numbers_1216 as base


def numbered(suffix, **fields):
    last = 'Davis' + suffix
    return base.other(**dict(dict(lastName=last, displayName='Chris ' + last, fullName='Chris ' + last), **fields))


@pytest.mark.parametrize('suffix', [' Jr.', ' Sr.', ' II', ' III', ' IV', ' V'])
def test_every_generational_suffix_binds_with_the_jersey_proof(suffix):
    picked = base.match(people=base.roster(numbered(suffix)))
    assert picked['resolved'] and picked['player_id'] == 'cbb:espn:5313548'
    assert picked['proof']['cbb_number'] == '4'


@pytest.mark.parametrize('suffix', [' Sr.', ' II', ' III', ' IV', ' V'])
def test_switch_off_restores_jr_only(monkeypatch, suffix):
    monkeypatch.setenv('SPORTS_CBB_SUFFIX_NUMBERS', '0')
    assert not base.match(people=base.roster(numbered(suffix)))['resolved']
    assert base.match(people=base.roster(numbered(' Jr.')))['resolved']


@pytest.mark.parametrize('suffix', [' III', ' IV'])
def test_suffix_proof_keeps_every_existing_check(suffix):
    # A different jersey, a wrong role, an unverified full name or a suffix that is
    # not generational never binds. A namesake on the roster stays ambiguous.
    for change in (dict(jersey='6'), dict(position={'abbreviation': 'F'}), dict(fullName='C. Davis' + suffix),
                   dict(status={'type': 'inactive'})):
        assert not base.match(people=base.roster(numbered(suffix, **change)))['resolved']
    assert not base.match(people=base.roster(numbered(' VI')))['resolved']
    assert not base.match(people=base.roster(numbered(' 3rd')))['resolved']
    twin = base.other(id='982', jersey='7', displayName='Chris Davis', fullName='Chris Davis', lastName='Davis')
    assert base.match(people=base.roster(numbered(suffix), twin))['reason'] == 'ambiguous_identity'
    junior = numbered(' Jr.', id='983', jersey='4')
    # Two players cannot share the jersey, so neither keeps a number.
    assert not base.match(people=base.roster(numbered(suffix), junior))['resolved']


def test_official_numbers_accepts_only_verified_suffix_names(monkeypatch):
    raw = [dict(numbered(' III'), id='1', jersey='1'), dict(numbered(' IV'), id='2', jersey='2'),
           base.other(id='3', jersey='3', displayName='Chris Plain', fullName='Chris Plain', lastName='Plain')]
    assert cbb_roster.official_numbers(raw) == {('1', 'Chris Davis III'): '1', ('2', 'Chris Davis IV'): '2'}
    monkeypatch.setenv('SPORTS_CBB_SUFFIX_NUMBERS', '0')
    assert cbb_roster.official_numbers(raw) == {}


@pytest.mark.parametrize('pid,official,book', [
    ('5210917', 'Bruce Branch III', 'Bruce Branch'), ('5060709', 'Robert Wright III', 'Robert Wright'),
    ('5243130', 'Isaac Williams IV', 'Isaac Williams'), ('5037875', 'Tyrone Riley IV', 'Tyrone Riley'),
])
def test_dec20_underdog_spellings_are_verified_aliases(pid, official, book):
    player = {'id': 'cbb:espn:' + pid, 'sport': 'cbb', 'name': official, 'aliases': [official]}
    names = identity.player_keys(player, espn=True)
    assert identity.key(book) in names and identity.key(official) in names
    # Only the registered ESPN id gains the alias, and only under its official name.
    assert identity.key(book) not in identity.player_keys(dict(player, id='cbb:espn:1'), espn=True)
    assert identity.key(book) not in identity.player_keys(dict(player, name=book + ' Jr.', aliases=[]), espn=True)
    assert identity.key(book) not in identity.player_keys(player, espn=False)
