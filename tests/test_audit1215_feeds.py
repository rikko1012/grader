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


# ------------------------------------------------------------- #37 Retry-After in HTTP-date form (Underdog, Dota PP, direct books)

def _later(s):
    import email.utils
    return email.utils.formatdate(time.time() + s, usegmt=True)


def _http_error(header):
    from types import SimpleNamespace
    return SimpleNamespace(response=SimpleNamespace(headers={"Retry-After": header}))


def test_direct_books_read_the_http_date_retry_after():
    assert bp._retry_after(_later(600)) == pytest.approx(600, abs=5)
    assert bp._retry_after("120") == 120.0
    assert bp._retry_after(None) is None and bp._retry_after("soon") is None


@pytest.mark.parametrize("mod", ["underdog", "dota_pp_direct"])
def test_ud_and_dota_pp_read_the_http_date_retry_after_bounded(mod):
    import importlib
    m = importlib.import_module(mod)
    assert m._retry_after(_http_error(_later(240))) == pytest.approx(240, abs=5)
    assert m._retry_after(_http_error(_later(10 ** 6))) == m.RETRY_AFTER_MAX               # same bound as the seconds form
    assert m._retry_after(_http_error("60")) == 60.0
    assert m._retry_after(_http_error("soon")) == 0.0 and m._retry_after(_http_error(None)) == 0.0
    assert m._retry_after(_http_error("Thu, 01 Jan 1970 00:05:00 GMT")) == 0.0             # a past date: no wait
    assert m._retry_after(_http_error("Thu, 01 Jan 1960 00:00:00 -0000")) == 0.0           # naive pre-epoch date: never raises
    assert bp._retry_after("Thu, 01 Jan 1960 00:00:00 -0000") is None


# ------------------------------------------------------------------ #35 OddsPapi honours Retry-After across every request key

@pytest.fixture
def op(monkeypatch):
    import oddspapi
    monkeypatch.setattr(oddspapi, "key", lambda: "TEST-FIXTURE-NOT-A-KEY")
    monkeypatch.setattr(oddspapi, "_HOLD", [0.0], raising=False)
    monkeypatch.setattr(oddspapi, "MIN_GAP", 0.0)
    return oddspapi


class _OpSession:
    def __init__(self, status, ra=None):
        self.status, self.ra, self.calls = status, ra, []

    def get(self, url, params=None, timeout=None):
        from types import SimpleNamespace
        self.calls.append(url.rsplit("/", 1)[-1])
        hdrs = {"Retry-After": self.ra} if self.ra is not None else {}
        return SimpleNamespace(status_code=self.status, headers=hdrs, json=lambda: [])


@pytest.mark.parametrize("ra,expect", [("300", 300), (None, 30), ("later", 30)])
def test_oddspapi_429_holds_every_key_for_retry_after(op, monkeypatch, ra, expect):
    s = _OpSession(429, ra)
    monkeypatch.setattr(op, "_SESSION", s)
    t0 = time.time()
    with pytest.raises(RuntimeError) as e:
        op._get("/fixtures", sportId=17)
    assert "TEST-FIXTURE" not in str(e.value)
    assert op._HOLD[0] == pytest.approx(t0 + expect, abs=3)
    with pytest.raises(RuntimeError):
        op._get("/odds", fixtureId="fx1")                    # another key, inside the cooldown: no request
    assert s.calls == ["fixtures"]
    op._HOLD[0] = time.time() - 1                            # cooldown over: requests resume
    s.status = 200
    assert op._get("/odds", fixtureId="fx1") == [] and s.calls == ["fixtures", "odds"]


def test_oddspapi_http_date_retry_after_and_other_errors_set_no_hold(op, monkeypatch):
    monkeypatch.setattr(op, "_SESSION", _OpSession(503, _later(600)))
    with pytest.raises(RuntimeError):
        op._get("/fixtures")
    assert op._HOLD[0] == pytest.approx(time.time() + 600, abs=5)
    op._HOLD[0] = 0.0
    assert op._retry_after_s("Thu, 01 Jan 1960 00:00:00 -0000") == 0.0
    monkeypatch.setattr(op, "_SESSION", _OpSession(404))
    with pytest.raises(RuntimeError):
        op._get("/fixtures")
    assert op._HOLD[0] == 0.0
