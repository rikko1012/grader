"""Cache schemas only; saved values, identities, revisions and hashes stay exact."""
import copy
import json
from dataclasses import fields, make_dataclass

import pytest
from sports.contracts import schema
from sports.tests import helpers as h


def reference(cls, d):
    names = {f.name for f in fields(cls)}
    kw = {k: schema._freeze(v) for k, v in d.items() if k in names}
    for f in fields(cls):
        sub = schema._NESTED.get((cls.__name__, f.name))
        if sub and kw.get(f.name) is not None:
            kw[f.name] = tuple(x if isinstance(x, sub) else sub(**x) for x in kw[f.name])
    return cls(**kw)


@pytest.mark.parametrize('record', [h.event(), h.offer(), h.kalshi_rung(9.5, .3, .32), h.stat(), h.forecast()])
def test_saved_json_decodes_identically_without_mutating_input(record):
    data = json.loads(json.dumps(record.to_dict()))
    data['future_unknown_field'] = ['ignored']
    before = copy.deepcopy(data)
    for _ in range(2):
        actual = schema.from_dict(data)
        expected = reference(type(record), data)
        assert actual == expected
        assert actual.to_dict() == expected.to_dict()
        assert actual.content_hash() == expected.content_hash()
        assert actual.validate() == expected.validate()
    assert data == before


def test_repeated_forecasts_do_not_rebuild_dataclass_layout(monkeypatch):
    schema._decode_fields.cache_clear()
    original = schema.fields
    calls = []
    monkeypatch.setattr(schema, 'fields', lambda cls: (calls.append(cls), original(cls))[1])
    data = h.forecast().to_dict()
    for _ in range(100):
        schema.from_dict(data)
    assert calls == [schema.Forecast]


def test_nested_quotes_and_cache_never_reuse_previous_record_values():
    a = h.offer(line=2.5)
    b = h.offer(line=9.5, sides=(schema.SideQuote('over', True),))
    assert schema.from_dict(a.to_dict()) == a
    assert schema.from_dict(b.to_dict()) == b
    assert schema.from_dict(a.to_dict()) == a


def test_custom_dataclass_layout_cache_is_bounded():
    schema._decode_fields.cache_clear()
    for i in range(100):
        cls = make_dataclass(f'Custom{i}', [('value', int)], bases=(schema._Record,), frozen=True)
        assert cls.from_dict({'value': i}).value == i
    assert schema._decode_fields.cache_info().currsize == 64
