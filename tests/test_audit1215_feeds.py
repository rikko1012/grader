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


def _sleeper_setup(tmp_path):
    known = {"cs2": {"7": {"name": "vargo", "team": "Halcyon", "at": 1000.0}}}
    (tmp_path / "book_providers_players.json").write_text(json.dumps(known), encoding="utf-8")
    return [_line("7")] + [_line(str(100 + i)) for i in range(30)]          # 30 players not seen before


def _split(calls):
    return [u for u in calls if "/players/" not in u], [u for u in calls if "/players/" in u]


@pytest.mark.parametrize("status,ra", [(429, 300.0), (429, None), (403, None), (403, 30.0)])
def test_sleeper_lookup_refusal_holds_lookups_only(tmp_path, sleeper, status, ra):
    fake = _LookupRefused(_sleeper_setup(tmp_path), status, ra)
    st = bp.poll_sleeper(tmp_path, now=1000.0, fetch=fake, sleep=lambda s: None)
    lines, lookups = _split(fake.calls)
    assert len(lines) == 1 and len(lookups) == 1                            # the first refusal ends the lookups
    feed = bp.providers()["sleeper"]["feed"]
    # the lines poll is untouched: success, normal cadence, no provider backoff
    assert st["failures"] == 0 and st["backoff_until"] == 0.0 and st["next_at"] == 1000.0 + feed["poll_s"]
    assert st["at"] == 1000.0 and [o["player"] for o in st["offers"]] == ["vargo"]   # the good lines read is kept
    # 403 = refused: the provider path's floor (refused_backoff_s, else backoff_max_s), never shortened by a small Retry-After;
    # 429: Retry-After in full, else the exponential lookup backoff
    hold = (max(ra or 0, feed.get("refused_backoff_s", feed["backoff_max_s"])) if status == 403 else ra or feed["backoff_base_s"])
    assert st["lookups_until"] == 1000.0 + hold and st["lookup_failures"] == 1
    # the admin status names the refusal; the lines row stays ok (not failing, backoff, refused or stale)
    assert st["last_status"] == status and "player lookups refused" in st["last_error"] and str(status) in st["last_error"]
    row = next(r for r in bp.health(now=1000.0) if r["id"] == "sleeper")
    assert row["state"] == "ok" and row["last_status"] == status and row["last_error"] == st["last_error"] and row["backoff_until"] is None
    t = 1000.0 + feed["poll_s"]                                              # the next LINES poll is still at poll_s
    bp.poll_sleeper(tmp_path, now=t, fetch=fake, sleep=lambda s: None)
    lines2, lookups2 = _split(fake.calls)
    assert len(lines2) == 2 and st["at"] == t and st["failures"] == 0
    if status == 403 or ra:                                                  # the hold outlasts poll_s: no lookup yet
        assert len(lookups2) == 1 and st["last_status"] == status            # still named while the hold lasts
    else:                                                                    # 60 s hold passed: one lookup, doubled hold
        assert len(lookups2) == 2 and st["lookup_failures"] == 2 and st["lookups_until"] == t + 2 * feed["backoff_base_s"]


def test_sleeper_lookup_refusal_note_clears_once_lookups_answer(tmp_path, sleeper):
    fake = _LookupRefused(_sleeper_setup(tmp_path), 429, 60.0)
    st = bp.poll_sleeper(tmp_path, now=1000.0, fetch=fake, sleep=lambda s: None)
    assert st["last_status"] == 429 and st["last_error"]

    def ok(url, etag=None, timeout=None, tries=None):
        if "/players/" in url:
            return 200, json.dumps({"player_id": url.rsplit("/", 1)[-1], "first_name": "P", "last_name": "X", "team": "H"}).encode(), None
        return fake(url, etag, timeout, tries)
    t = 1000.0 + bp.providers()["sleeper"]["feed"]["poll_s"]
    bp.poll_sleeper(tmp_path, now=t, fetch=ok, sleep=lambda s: None)
    assert st["last_status"] == 200 and st["last_error"] is None and st["lookup_error"] is None


def test_sleeper_lookup_retry_after_honoured_lines_stay_fresh(tmp_path, sleeper):
    fake = _LookupRefused(_sleeper_setup(tmp_path), 429, 1800.0)
    feed = bp.providers()["sleeper"]["feed"]
    st = bp.poll_sleeper(tmp_path, now=1000.0, fetch=fake, sleep=lambda s: None)
    assert st["lookups_until"] == 2800.0                                     # Retry-After honoured in full for lookups
    t = 1000.0
    seen_960 = False
    while t + feed["poll_s"] < 2800.0:
        t += feed["poll_s"]
        seen_960 |= t == 1960.0
        assert bp.freshness(st, feed, t) == "ok"                             # the age before each poll: never stale
        bp.poll_sleeper(tmp_path, now=t, fetch=fake, sleep=lambda s: None)
        assert st["at"] == t and st["failures"] == 0
    assert seen_960                                                          # +960 s (> stale_after_s 900) was covered
    lines, lookups = _split(fake.calls)
    assert len(lookups) == 1 and len(lines) == 1 + int((t - 1000.0) / feed["poll_s"])   # no lookup before lookups_until
    bp.poll_sleeper(tmp_path, now=2800.0 + feed["poll_s"], fetch=fake, sleep=lambda s: None)
    assert len(_split(fake.calls)[1]) == 2                                   # after the hold, lookups resume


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
    assert bp._retry_after("Thu, 01 Jan 1960 00:00:00 -0000") in (None, 0.0)              # None on Windows, 0.0 on Linux

