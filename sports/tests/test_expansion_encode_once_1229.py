"""An oversize soccer wire response must not reserialize a slate under the research lock."""
from datetime import date
import json

import pytest

from sports import expansion_wire as wire


@pytest.mark.parametrize('edge', ['first', 'middle', 'last', 'exact', 'below'])
def test_soccer_groups_encoded_once_and_exact_at_size_boundary(monkeypatch, edge):
    monkeypatch.setenv('SPORTS_BOUNDED_EXPANSION', '1')
    # Span multiple rewrite blocks with literal separator text, control characters,
    # escaped backslashes and quotes in both data and keys.
    name = 'a: b, c\t"é\\t\n\\ ' * 10
    rows = [{'i': i, name: [name, i, False, None, {'k\t': 'x, y: z'}]} for i in range(257)]
    doc = {'offers': rows, 'f\t': {str(i): row for i, row in enumerate(rows)},
           'checked': date(2026, 12, 29), 'note': name * 500}
    normal = json.dumps(doc, default=str).encode()
    compact = json.dumps(doc, default=str, separators=(',', ':')).encode()
    limit = {'first': 1, 'middle': len(normal) // 2, 'last': len(normal) - 1,
             'exact': len(normal), 'below': len(normal) + 1}[edge]
    monkeypatch.setattr(wire, '_COMPACT_AT', limit)
    dumps = json.dumps
    seen = []

    def observe(value, **kwargs):
        if isinstance(value, (list, dict)):
            assert len(value) <= wire._CHUNK
            seen.extend(row['i'] for row in (value if isinstance(value, list) else value.values()))
        return dumps(value, **kwargs)

    monkeypatch.setattr(json, 'dumps', observe)
    assert wire.encode(doc, research=True, sport='soccer') == (compact if len(normal) > limit else normal)
    assert seen == list(range(len(rows))) * 2
