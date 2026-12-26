"""Incomplete replies cannot clear an entire league or silently replace a partial set."""
import json
from datetime import datetime, timezone

import pytest

from sports import pp_slate, ud_slate
from sports.new_sports import offers, underdog
from sports.tests.test_combined_slate_1213 import NOW, chunks, prize, dog


BAD = [{"error": "wait"}, {"errors": [{"status": "500"}]}, {"partial": True}, {"truncated": True},
       {"links": {"next": "/more"}}, {"links":{"previous":"/prev"}},
       {"meta": {"current_page": 1, "total_pages": 1, "pagination": {"has_more": True}}},
       {"pagination": {"next_page": 2}}, {"total_count": 933}]


@pytest.mark.parametrize("provider,fixture", [(pp_slate,prize), (ud_slate,dog)])
def test_partial_combined_read_never_overwrites_previous_slate(tmp_path, provider, fixture):
    path = tmp_path / provider.FILE
    provider.save_stream(path, chunks(fixture()), NOW)
    before = path.read_bytes()
    for marker in BAD:
        with pytest.raises(ValueError):
            provider.save_stream(path, chunks(dict(fixture(), **marker)), NOW + 20)
        assert path.read_bytes() == before
    with provider.Current(path, NOW + 21) as snap:
        assert snap.at == NOW


@pytest.mark.parametrize("parse,fixture,sport", [(offers.prizepicks,prize,"nhl"), (underdog.parse,dog,"cbb")])
def test_fallback_partial_rejected_real_empty_allowed(parse, fixture, sport):
    at = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
    body = fixture()
    rows = "data" if "data" in body else "over_under_lines"
    for flag in BAD:
        with pytest.raises(ValueError):
            parse(dict(body, **flag), sport, at)
        with pytest.raises(ValueError):
            parse(dict(body, **flag, **{rows:[]}), sport, at)
    blank = dict(body, **{rows: []}, errors=[], total_count=0)
    assert parse(blank, sport, at)["received"] == 0
    assert parse(body, sport, at)["offers"]


@pytest.mark.parametrize("provider,fixture", [(pp_slate,prize), (ud_slate,dog)])
def test_successful_reply_with_empty_error_array_is_not_an_outage(tmp_path,provider,fixture):
    body=fixture()
    body.update(errors=[],links={"next":None},total_count=len(body[provider.Current.offers]))
    assert provider.save_stream(tmp_path/provider.FILE,chunks(body),NOW)["received"] == body["total_count"]
