"""audit-1215 feeds cluster: rate-limit / Retry-After handling of the line readers. No network: every fetch is a fake."""
import json
import time

import pytest

import book_providers as bp


# ------------------------------------------------------------------------------- #11 Sleeper player lookups honour 429 / 403

@pytest.fixture
def sleeper(monkeypatch):
    monkeypatch.setenv("SCOUT_BOOK_SLEEPER", "1")
    bp.reset()
    monkeypatch.setattr(bp, "start", lambda data_dir: False)
    yield
    bp.reset()


def _line(sid, value=38.5):
    return {"status": "active", "game_status": "pre_game", "subject_type": "player", "outcome_type": "over_under",
            "line_type": "normal", "sport": "cs", "wager_type": "kills_maps_1_2", "subject_id": sid, "game_id": "match-1",
            "updated_at": int((time.time() - 90) * 1000),
            "options": [{"status": "active", "outcome": "over", "outcome_value": value, "payout_multiplier": "1.80",
                         "subject_team": "Halcyon", "line_id": "L1"},
                        {"status": "active", "outcome": "under", "outcome_value": value, "payout_multiplier": "1.76",
                         "subject_team": "Halcyon", "line_id": "L2"}]}


class _LookupRefused:
    """The lines read answers; every player-name lookup is refused with `status` (Retry-After `ra`)."""

    def __init__(self, body, status=429, ra=300.0):
        self.body, self.status, self.ra, self.calls = body, status, ra, []

    def __call__(self, url, etag=None, timeout=None, tries=None):
        self.calls.append(url)
        if "/players/" in url:
            raise bp.FetchError(f"HTTP {self.status}", self.status, self.ra)
        return 200, json.dumps(self.body).encode(), 'W/"e1"'


@pytest.mark.parametrize("status,ra", [(429, 300.0), (403, None)])
def test_sleeper_lookup_refusal_stops_lookups_and_sets_backoff(tmp_path, sleeper, status, ra):
    known = {"cs2": {"7": {"name": "vargo", "team": "Halcyon", "at": 1000.0}}}
    (tmp_path / "book_providers_players.json").write_text(json.dumps(known), encoding="utf-8")
    body = [_line("7")] + [_line(str(100 + i)) for i in range(30)]          # 30 players not seen before
    fake = _LookupRefused(body, status, ra)
    st = bp.poll_sleeper(tmp_path, now=1000.0, fetch=fake, sleep=lambda s: None)
    lookups = [u for u in fake.calls if "/players/" in u]
    assert len(lookups) == 1                                                 # the first refusal ends the lookups
    feed = bp.providers()["sleeper"]["feed"]
    assert st["backoff_until"] >= 1000.0 + (ra or feed["backoff_base_s"] * 0.8)
    assert st["failures"] == 1 and st["last_status"] == status
    assert st["at"] == 1000.0 and [o["player"] for o in st["offers"]] == ["vargo"]   # the good lines read is kept
    n = len(fake.calls)
    bp.poll_sleeper(tmp_path, now=1000.0 + feed["poll_s"] + 1, fetch=fake, sleep=lambda s: None)
    assert len(fake.calls) == n                                              # nothing is sent inside the cooldown


def test_sleeper_lookup_unreadable_answer_is_not_a_refusal(tmp_path, sleeper):
    body = [_line("7"), _line("8")]

    def fake(url, etag=None, timeout=None, tries=None):
        if "/players/" in url:
            return 200, b"{not json", None
        return 200, json.dumps(body).encode(), None
    st = bp.poll_sleeper(tmp_path, now=1000.0, fetch=fake, sleep=lambda s: None)
    assert st["failures"] == 0 and st["backoff_until"] == 0.0 and st["lookups"] == 2
