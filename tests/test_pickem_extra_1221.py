"""Offline only. Actual active league names and source price values from the
repo; altered league, stat and fixture metadata are parser contract tests, not
observations of extra league availability, player coverage or pricing.
"""
import copy
import json
import urllib.error

import pytest

import book_providers as bp
import pickem_extra as extra
from tests.test_pickem_readers import dabble_mode, CS2_ID, Fake, NOW, load


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bp.reset()
    for flag in ("SCOUT_BOOK_DABBLE", "SCOUT_RESEARCH_1220", "SCOUT_PICKEM_EXTRA"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SCOUT_DABBLE_RESUME", raising=False)
    monkeypatch.setattr(bp, "start", lambda *a: False)
    yield
    bp.reset()


def test_dynamic_exact_leagues_only():
    active = load("competitions_active.json")
    result = extra.discover(active)
    assert len(result) == 11
    assert {v[0] for v in result.values()} == {"nhl", "cbb", "cfb", "tennis", "soccer"}
    rows = active["data"]["activeCompetitions"]
    nhl = next(r for r in rows if r.get("code") == "NHL")
    original = nhl["id"]
    nhl["id"] = CS2_ID  # provider rotates the id; no hard-coded id fallback
    assert original not in extra.discover(active) and CS2_ID in extra.discover(active)
    nhl["id"] = "../unexpected"
    assert len(extra.discover(active)) == 10
    nhl["id"] = original
    nhl["name"] = "NHL Alternate"
    assert len(extra.discover(active)) == 10
    nhl["name"] = "US NHL"
    nhl["sportName"] = "Basketball"
    assert len(extra.discover(active)) == 10
    nhl["sportName"] = "Ice Hockey"
    rows.append(dict(nhl, id=CS2_ID))
    assert len(extra.discover(active)) == 10


KEYS = {"nhl": ("shots-on-goal", "shots_on_goal"), "cbb": ("points", "points"),
        "cfb": ("passing-yards", "pass_yds"), "tennis": ("aces", "aces"),
        "soccer": ("shots-on-target", "shots_on_target")}


def sample(sport="nhl"):
    ids = extra.discover(load("competitions_active.json"))
    cid, comp = next((k, v) for k, v in ids.items() if v[0] == sport)
    doc = load("cs2_details.json")
    d = doc["data"]
    fid = d["prices"][0]["id"]
    d.update(id=fid, competitionName=comp[1], competitionId=cid, sportId=comp[3], sportName=comp[2])
    for t in d["teams"]:
        t["sportId"] = comp[3]
    key = KEYS[sport][0]
    d["playerProps"] = d["playerProps"][:2]
    for r in d["playerProps"]:
        r["stats"] = [key]
        if sport == "tennis":
            r["playerName"] = r["teamName"]
    mid = d["playerProps"][0]["marketId"]
    m = next(m for m in d["markets"] if m["id"] == mid)
    d["markets"] = [dict(m, resultingType=key, name=key)]
    d["prices"] = [v for v in d["prices"] if v["marketId"] == mid]
    return doc, (fid, cid, extra._start(d["advertisedStart"])), comp


def parsed(doc, event, comp):
    return extra.parse(doc, event, comp, NOW, bp.providers()["dabble"])


@pytest.mark.parametrize("sport", KEYS)
def test_raw_values_only_and_explicit_scope(sport):
    doc, event, comp = sample(sport)
    row, = parsed(doc, event, comp)
    assert row["book"] == "dabble" and row["sport"] == sport and row["kind"] == "raw"
    assert row["stat"] == KEYS[sport][1] and row["period"] == "full_game"
    assert row["team"] in row["teams"] and len(set(row["teams"])) == 2
    assert row["source_id"].startswith("dabble:" + event[0]) and len(row["source_id"]) <= 240
    assert row["seen"] == NOW and row["start"] == event[2] and row["expires"] == NOW + 900
    assert not ({"grade", "stake", "units", "slip", "probability", "payout"} & row.keys())
    d = doc["data"]
    prices = {v["selectionId"]: v["price"] for v in d["prices"]}
    assert all(row[r["lineType"]] == prices[r["selectionId"]] and row["line"] == r["value"] for r in d["playerProps"])
    d["prices"] = d["prices"][:1]
    one, = parsed(doc, event, comp)
    assert len([k for k in ("over", "under") if one[k] is not None]) == 1
    d["prices"] = []
    assert not parsed(doc, event, comp)


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(status="Closed"),
    lambda d: d.update(isDisplayed=False),
    lambda d: d.update(competitionId=CS2_ID),
    lambda d: d.update(id=CS2_ID),
    lambda d: d.update(advertisedStart="2026-11-06T10:00:00Z"),
    lambda d: d["teams"].pop(),
    lambda d: d["teams"][0].update(name=d["teams"][1]["name"]),
    lambda d: d["markets"][0].update(isDfsAllowed=False),
    lambda d: d["markets"][0].update(status="suspended"),
    lambda d: d["markets"][0].update(name="1st Period Shots On Goal"),
    lambda d: d["markets"][0].update(scope="1h"),
    lambda d: d["playerProps"][0].update(isOptimal=False),
    lambda d: d["playerProps"][0].update(playerName="Different"),
    lambda d: d["playerProps"][0].update(playerId=CS2_ID),
    lambda d: d["playerProps"][0].update(teamId=CS2_ID),
    lambda d: d["playerProps"][0].update(selectionId=d["playerProps"][1]["selectionId"]),
    lambda d: d["playerProps"][0].update(value=True),
    lambda d: d["playerProps"][0].update(stats=["not-listed"]),
    lambda d: d["playerProps"][0].update(value=float("nan")),
    lambda d: d["prices"].extend(copy.deepcopy(d["prices"])),
    lambda d: [v.update(status="suspended") for v in d["prices"]],
    lambda d: [v.update(price=float("inf")) for v in d["prices"]],
])
def test_invalid_answer_does_not_create_a_line(mutate):
    doc, event, comp = sample()
    mutate(doc["data"])
    assert not parsed(doc, event, comp)


class Recorded(Fake):
    def __init__(self):
        super().__init__()
        self.doc, self.event, _ = sample()
        self.details[self.event[0]] = self.doc
        self.fail, self.attempts = None, []

    def __call__(self, url, etag=None, **kw):
        self.attempts.append((url, etag, kw))
        if self.fail and self.event[0] in url:
            raise self.fail
        return super().__call__(url, etag=etag, **kw)


def tick(path, now, source):
    def scheduled(d):
        bp.poll_dabble(d, now=now, fetch=source, sleep=lambda s: None)
    bp.poll_one("dabble", scheduled, path, now=now)
    return bp.state("dabble")


@pytest.mark.parametrize("polite", [False, True])
def test_primary_first_and_no_member_side_effects(tmp_path, monkeypatch, polite):
    dabble_mode(monkeypatch, polite)    # feeds-noblock-1221: rollback path and polite mode (flat 180 s ladder)
    src = Recorded()
    st = tick(tmp_path, NOW, src)
    assert len(st["offers"]) == 5 and {r["sport"] for r in st["offers"]} == {"cs2", "lol"}
    assert len(src.calls) == 9 and src.event[1] in src.calls[-2][0] and src.event[0] in src.calls[-1][0]
    assert all(kw["tries"] == 1 and kw["timeout"] <= 5 for _, _, kw in src.attempts[-2:])
    assert "nhl" not in bp.providers()["dabble"]["sports"] and not bp.offers("dabble", "nhl", NOW)
    # polite mode keeps only the request budget's send times (no URL, header, body or price)
    files = sorted(str(f.relative_to(tmp_path)).replace("\\", "/") for f in tmp_path.rglob("*") if f.is_file())
    assert files == ([".cache/feed-budget-dabble.json"] if polite else [])
    row, = extra.offers("nhl", NOW)
    row["teams"].clear()
    assert len(extra.offers("nhl", NOW)[0]["teams"]) == 2
    assert extra.offers("nhl", NOW + 899) and not extra.offers("nhl", NOW + 900)
    assert not extra.offers("nhl", NOW - 1) and not extra.offers("nhl", float("nan"))
    assert not extra.offers("nba", NOW)
    for key in ("SCOUT_PICKEM_EXTRA", "SCOUT_RESEARCH_1220", "SCOUT_BOOK_DABBLE"):
        monkeypatch.setenv(key, "0")
        assert not extra.offers("nhl", NOW)
        monkeypatch.setenv(key, "1")
    assert len(src.calls) == 9  # no reads made by the helper
    src.status = 304
    st = tick(tmp_path, NOW + 180, src)
    assert len(src.calls) == 13 and src.event[1] not in src.calls[-2][0]
    assert st["not_modified"] == 3 and extra.offers("nhl", NOW + 180)[0]["seen"] == NOW + 180
    src.status = 200
    src.doc["data"]["status"] = "Suspended"
    tick(tmp_path, NOW + 360, src)
    assert not extra.offers("nhl", NOW + 360)


@pytest.mark.parametrize("status,wait", [(403, 21600), (429, 3600), (503, 3600)])
def test_supplemental_refusal_stops_the_same_provider_across_restart(tmp_path, status, wait):
    src = Recorded()
    src.fail = bp.FetchError("refused", status, retry_after=3600)
    st = tick(tmp_path, NOW, src)
    assert st["last_status"] == status and st["backoff_until"] >= NOW + wait
    assert len(st["offers"]) == 5 and not extra.offers("nhl", NOW)
    assert st["read_phase"] == "extra fixture details nhl"
    n = len(src.attempts)
    bp.reset()
    restored = tick(tmp_path, NOW + wait - 1, src)
    assert len(src.attempts) == n and restored["last_status"] == status
    assert not extra.offers("nhl", NOW + wait - 1)


def test_no_hard_coded_refusal_window_any_more(tmp_path, monkeypatch):
    """feeds-noblock-1221: the one-off 2026-12-21 03:33-09:34Z migration guard (a faked 403 on any Render restart inside the
    window) is gone. A restart with no saved hold reads as usual, within the request budget."""
    start = bp._iso_ts("2026-12-21T03:33:16Z")
    monkeypatch.setenv("RENDER", "true")
    assert not hasattr(bp, "_DABBLE_NOT_BEFORE") and not hasattr(bp, "_DABBLE_REFUSED")
    src = Fake()
    st = tick(tmp_path, start + 1, src)
    assert src.calls and st["last_status"] != 403 and st["failures"] == 0


def test_do_not_shorten_long_retry_after_or_reset_from_poll_start(tmp_path, monkeypatch):
    when = bp._iso_ts("2026-12-21T03:33:16Z")
    clock = [when]
    delay = 24 * 3600
    monkeypatch.delenv("RENDER", raising=False)
    def unavailable(*a, **kw):
        clock[0] += 37
        raise bp.FetchError("HTTP 429", 429, retry_after=delay)
    def run(d):
        bp.poll_dabble(d, fetch=unavailable, clock=lambda: clock[0])

    bp.poll_one("dabble", run, tmp_path, now=when)
    assert bp.state("dabble")["backoff_until"] == when + delay + 37
    monkeypatch.setenv("RENDER", "true")
    bp.reset()
    src = Fake()
    st = tick(tmp_path, when + 45, src)
    assert not src.calls and st["last_status"] == 429 and st["backoff_until"] == when + delay + 37
    bp.reset()
    tick(tmp_path, when + delay + 36, src)
    assert not src.calls
    tick(tmp_path, when + delay + 37, src)
    assert src.calls


def test_no_extra_request_during_rollbacks_at_caps_or_on_primary_failure(tmp_path, monkeypatch):
    for flag in ("SCOUT_RESEARCH_1220", "SCOUT_PICKEM_EXTRA", "full", "budget", "failed", "row_limit"):
        bp.reset()
        feed = bp.providers()["dabble"]["feed"]
        src = Recorded()
        with monkeypatch.context() as m:
            if flag == "full":
                # Two primary fixtures consume all slots for a two-sport config.
                m.setitem(feed, "max_fixtures_per_sport", 1)
                m.setitem(bp.providers()["dabble"], "sports", ["cs2", "lol"])
            elif flag == "budget":
                m.setitem(feed, "poll_budget_s", 2)
            elif flag == "failed":
                src.fail_details.add(CS2_ID)
            elif flag == "row_limit":
                m.setitem(feed, "max_offers", 5)
            else:
                m.setenv(flag, "0")
            st = tick(tmp_path, NOW, src)
            assert all(src.event[1] not in url and src.event[0] not in url for url, _ in src.calls), flag
            assert not extra.offers("nhl", NOW)
            assert len(st["offers"]) == (2 if flag == "failed" else 5)


def test_rolling_discovery_distributes_spare_slots_and_honors_missing_lists(tmp_path):
    src = Recorded()
    for i, sport in enumerate(("cbb", "cfb", "soccer", "tennis")):
        d = sample(sport)[0]
        fid = d["data"]["markets"][0]["id"][:-1] + str(i)
        d["data"]["id"] = fid
        src.details[fid] = d
    for i in range(5):
        t = NOW + i * 180
        before = len(src.calls)
        st = tick(tmp_path, t, src)
        if i:
            assert len(src.calls) - before <= 2 + 3  # two primary fixtures and three spare requests
        assert len(st["offers"]) == 5 and len(st["extra_lists"]) == i + 1
        assert len(st["extra_cache"]) <= extra.MAX_EVENTS
    assert all(len(extra.offers(s, t)) == 1 for s in extra.SPORTS)
    assert len({extra.offers(s, t)[0]["source_id"] for s in extra.SPORTS}) == len(extra.SPORTS)
    assert not any(extra.offers(s, t + 900) for s in extra.SPORTS)
    assert next(h for h in bp.health(t) if h["id"] == "dabble")["extra_rows"] == {s: 1 for s in extra.SPORTS}


def test_failed_league_does_not_starve_the_next_one(tmp_path):
    src = Recorded()
    def broken(url, **kw):
        if src.event[1] in url:
            raise bp.FetchError("one unavailable league", 502)
        return src(url, **kw)
    st = tick(tmp_path, NOW, broken)
    assert not st["failures"] and st["extra_status"] == "read failed"
    st = tick(tmp_path, NOW + 180, broken)
    assert st["extra_status"] == "ok" and len(st["extra_lists"]) == 1
    assert next(iter(st["extra_lists"])) != src.event[1]


def test_retry_after_503_is_not_retried_inside_a_dabble_read():
    calls = []
    def unavailable(req, **kw):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 503, "hold", {"Retry-After": "600"}, None)
    feed = bp.providers()["dabble"]["feed"]
    with pytest.raises(bp.FetchError) as caught:
        bp.http_get(feed["base_url"] + feed["competitions_path"], opener=unavailable, tries=2, sleep=lambda s: None)
    assert len(calls) == 1 and caught.value.retry_after == 600
