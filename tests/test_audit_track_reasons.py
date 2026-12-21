import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from tests.audit_track_reasons import TrackRefusals


def test_separate_requests_from_per_leg_and_per_entry_problems():
    audit = TrackRefusals()
    req = {"legs": [{"sport": "nba"}]}
    p = {"problems": [{"code": "retry", "text": "ignored"}]}
    data = {"legs": {"a": p, "b": p}, "entries": {"x": {"problems": [{"code": "stale"}]}}}
    raw = gzip.compress(json.dumps(data).encode())
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda i: audit.note(req, 409 if i % 2 else 200, raw, "gzip"), range(700)))
    assert audit.summary() == {"by_sport": {"nba": 350}, "by_reason": {"nba/retry": 350, "nba/stale": 350}}


def test_no_raw_codes_identifiers_or_malformed_responses_in_metrics():
    audit = TrackRefusals()
    raw = b'{"legs":{"private":{"problems":[{"code":"private"}, {"code":[1]}]}}}'
    audit.note({"legs": [{"sport": "private"}]}, 409, raw, "")
    audit.note({"legs": [{}]}, 409, b"bad", "gzip")
    audit.note({"legs": [{"sport": "lol"}]}, 409, b'["private"]', "")
    assert audit.summary() == {"by_sport": {"other": 1, "cs2": 1, "lol": 1},
                               "by_reason": {"other/other": 1, "cs2/unreadable": 1, "lol/unreadable": 1}}
