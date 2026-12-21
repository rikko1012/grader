"""A slow card or delayed public record must not block independent slip checks."""
import pytest

import workspace_sports as sports
from tests.test_sport_continuity_1213 import down  # noqa: F401


PICKS = "/api/sports/picks/check"
VERIFY = "/api/sports/newsports/validate"


@pytest.mark.parametrize("path,query", [
    ("history", {"league": "nba", "id": "one"}),
    ("player", {"league": "nfl", "id": "two"}),
    ("offers/moves", {"keys": "[]"}),
    ("results/public", {}),
    ("expansion/record", {"sport": "soccer"}),
    ("newsports/settle", {"sport": "nhl"}),
])
def test_failed_optional_read_does_not_short_circuit_a_pick(down, path, query):  # noqa: F811
    bad, reads = down
    route = "/api/sports/" + path
    bad.add(route)
    with pytest.raises(sports.Down):
        sports.call(None, route, query)
    with pytest.raises(sports.Down, match="waiting after a failure"):
        sports.call(None, route, query)
    assert sports.call(None, PICKS, {"picks": "[]"})[0]["ok"]
    assert sports.call(None, VERIFY, {"sport": "nhl", "id": "o1"})[0]["ok"]
    assert len(reads) == 3


def test_pick_failure_keeps_its_backoff_without_breaking_cards_or_other_validators(down):  # noqa: F811
    bad, reads = down
    bad.update([PICKS, "sport=cod"])
    for route, q in [(PICKS, {"picks": "[]"}), (VERIFY, {"sport": "cod"})]:
        with pytest.raises(sports.Down):
            sports.call(None, route, q)
        with pytest.raises(sports.Down, match="waiting after a failure"):
            sports.call(None, route, q)
    assert sports.call(None, VERIFY, {"sport": "valorant", "id": "o2"})[0]["ok"]
    assert sports.call(None, "/api/sports/player", {"league": "nba", "id": "one"})[0]["ok"]
    assert len(reads) == 4


def test_new_validators_are_bounded_and_ignore_dynamic_ids():
    before = len(sports._BOARD_BREAK)
    for sport in ("mlb", "nhl", "wnba", "cfb", "cbb", "cod", "valorant"):
        hold = sports._hold(VERIFY, {"sport": sport, "id": "o1"})
        assert hold is not sports._BREAK
        assert hold is sports._hold(VERIFY, {"sport": sport, "id": "o2", "line": "2.5"})
        assert hold is not sports._hold(PICKS, {"picks": "[]"})
    for sport in ("fake", ["nhl"], None):
        assert sports._hold(VERIFY, {"sport": sport}) is sports._BREAK
    assert len(sports._BOARD_BREAK) == before


@pytest.mark.parametrize("offer_ok", [True, False])
def test_live_check_still_validates_exact_price_and_preserves_refusal(down, monkeypatch, offer_ok):  # noqa: F811
    import io
    import json
    from contextlib import contextmanager
    from urllib.parse import parse_qs, urlparse
    from tests.test_concurrent_pick_checks_1214 import TestServer, pick
    bad, _ = down
    bad.add("/history")
    with pytest.raises(sports.Down):
        sports.call(None, "/api/sports/history", {"league": "nba", "id": "a"})
    sent = []

    @contextmanager
    def respond(base, path, headers, timeout):
        request = urlparse(path)
        sent.extend(json.loads(parse_qs(request.query)["picks"][0]))
        assert request.path == PICKS
        item = sent[0]
        row = {"record_id": item["record_id"], "side": item["side"], "ok": offer_ok}
        if offer_ok:
            row["forecast_id"] = item["forecast_id"]
        else:
            row["code"] = "side_not_offered"
        f = io.BytesIO(json.dumps({"version": "pk-1", "results": [row]}).encode())
        f.headers = {}
        yield f

    monkeypatch.setattr(sports, "_open_routed", respond)
    result = sports.live_check(TestServer, "nba", pick(3), "over")
    assert sent == [{"platform": "underdog", "record_id": "record-3", "side": "over", "forecast_id": "fc-3",
                     "surface": "board", "shown": {"p_over": 0.55, "p_under": 0.45, "p_push": 0.0}}]
    assert result["ok"] is offer_ok
    if not offer_ok:
        assert result["code"] == "side_not_offered"
