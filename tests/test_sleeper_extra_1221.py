"""Offline checks for supplemental Sleeper lines. No real provider calls."""
import json

import pytest

import book_providers as bp
import sleeper_extra as se
from tests.test_phase4_books import line

NOW = 1797825600
# Observed source ID shapes and league codes. Prices are inherited from the
# existing offline Sleeper fixture, never a fallback in the collector.
CASES = {
    "nhl": ("20261221_FLA_STL", "STL", "FLA", "shots", "shots_on_goal"),
    "cbb": ("20261221_DUKE_TTU", "TTU", "DUKE", "pts_reb_ast", "pra"),
    "cfb": ("1367982922136576000", "M-OH", "DEL", "receiving_yards", "rec_yds"),
    "nba": ("1393724025401769984", "PHI", "CHA", "points_and_rebounds", "pr"),
    "nfl": ("202611516", "KC", "NE", "tackles_and_assists", "tackles"),
}


def quote(sport="nhl", sid="7", *, stat=None, team=None, game=None):
    gid, home, _, raw, _ = CASES[sport]
    raw = stat or raw
    row = line(sport=sport, sid=sid, stat=raw, team=team or home, game_id=game or gid,
               updated_at=(NOW - 20) * 1000, season="2026", season_type="regular",
               market_type=f"{raw}_over_under_player_{sid}")
    for opt in row["options"]:
        opt.update({k: v for k, v in row.items() if k not in ("options", "updated_at")})
    return row


def game(sport="nhl", **kwargs):
    # The opposing team can have only a stat the board deliberately excludes.
    return [quote(sport, **kwargs), quote(sport, "91", team=CASES[sport][2], stat="fantasy_points")]


class Feed:
    def __init__(self, rows):
        self.rows, self.status, self.players = rows, 200, {}
        self.calls, self.looked, self.lines = [], [], []
        self.fail = None

    def __call__(self, url, etag=None, timeout=None, tries=None):
        self.calls.append(url)
        if "/players/" in url:
            assert tries == 1
            sport, sid = url.split("/")[-2:]
            self.looked.append((sport, sid))
            if sport == "cs":
                return 200, b'{"player_id":"7","metadata":{"username":"vargo"}}', None
            # one distinct name per subject (two same-named teammates are never bound by name)
            doc = dict(active=True, player_id=sid, first_name="Test" if sid == "7" else "Test" + sid, last_name=sport.title(),
                       sport=sport, team=CASES[sport][1], espn_id=None)
            mod = self.players.get((sport, sid), {})
            if isinstance(mod, Exception):
                raise mod
            doc.update(mod)
            return 200, json.dumps(doc).encode(), None
        self.lines.append((url, etag))
        if self.fail:
            raise self.fail
        return self.status, json.dumps(self.rows).encode() if self.status == 200 else None, '"fixture"'

    def poll(self, root, t=NOW, clock=None):
        return bp.poll_sleeper(root, now=t, fetch=self, sleep=lambda _: None, clock=clock or (lambda: t))


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    bp.reset()
    for f in ("BOOK_SLEEPER", "PICKEM_EXTRA", "RESEARCH_1220", "NEWSPORT_MEMBER_CBB",
              "NEWSPORT_MEMBER_CFB", "NEWSPORT_MEMBER_NHL"):
        monkeypatch.setenv("SCOUT_" + f, "1")
    yield
    bp.reset()


def cfg():
    return bp.providers()["sleeper"]["feed"]


def test_one_poll_active_sports_private_rows_no_legacy_side_effects(tmp_path):
    feed = Feed([line()] + [r for s in CASES for r in game(s)])
    feed.players["cbb", "7"] = {"espn_id": 123}
    st = feed.poll(tmp_path)
    assert feed.lines == [(cfg()["lines_url"] + "&sports[]=nhl&sports[]=cbb&sports[]=cfb", None)]
    assert feed.looked == [("cs", "7")] + [(s, "7") for s in CASES]
    assert st["requests"] == 7 and st["lookups"] == 6
    assert [x["sport"] for x in bp.offers("sleeper", now=NOW)] == ["cs2"]
    assert bp.public("sleeper")["sports"] == ["cs2", "lol", "nba", "nfl"]
    assert set(bp.load_players(tmp_path)) == {"cs2"}
    assert not any(r["sport"] in ("nhl", "cbb", "cfb") for r in st["_body"])
    for s, (gid, team, opponent, raw, canon) in CASES.items():
        row, = se.candidates(s, NOW)
        assert row == dict(sport=s, book="sleeper", game_id=gid, player="Test " + s.title(), subject_id="7",
                           team=team, teams=sorted((team, opponent)), season="2026",
                           espn_id="123" if s == "cbb" else None, position=None, raw_stat=raw, stat=canon,
                           period="full_game",
                           source_id=f"sleeper:{s}:{gid}:{raw}_over_under_player_7", kind="multiplier",
                           line=38.5, over=1.8, under=1.76, seen=NOW, source_at=NOW - 20, expires=NOW + 900)
        row["teams"].clear()
        row["player"] = "edited"
        again, = se.candidates(s, NOW)
        assert again["teams"] and again["player"] != "edited" and se.publication(s, NOW)
        hash(se.publication(s, NOW))
        assert se.publication(s, NOW - 1) == se.publication(s, NOW + 900) == ()
        assert se.candidates(s, NOW + 900) == []
    health = next(h for h in bp.health(now=NOW) if h["id"] == "sleeper")
    assert health["extra_rows"] == dict.fromkeys(CASES, 1) and health["offers"] == 1
    assert "Test Nhl" not in json.dumps(health)
    assert st["requests"] == len(feed.calls) == 7


@pytest.mark.parametrize("flag", ["BOOK_SLEEPER", "PICKEM_EXTRA", "RESEARCH_1220", "NEWSPORT_MEMBER_NHL"])
def test_both_writer_and_reader_require_flags(tmp_path, monkeypatch, flag):
    feed = Feed(game())
    feed.poll(tmp_path)
    assert se.candidates("nhl", NOW)
    monkeypatch.setenv("SCOUT_" + flag, "0")
    assert se.candidates("nhl", NOW) == [] and se.publication("nhl", NOW) == ()
    feed.poll(tmp_path, NOW + 120)
    url, tag = feed.lines[-1]
    assert tag is None and "nhl" not in url and len(feed.looked) == 1
    if flag == "NEWSPORT_MEMBER_NHL":
        assert url == cfg()["lines_url"] + "&sports[]=cbb&sports[]=cfb"
    else:
        assert url == cfg()["lines_url"]
    monkeypatch.setenv("SCOUT_" + flag, "1")
    feed.status = 304
    assert feed.poll(tmp_path, NOW + 240)["failures"] == 1
    assert not se.publication("nhl", NOW + 240)


@pytest.mark.parametrize("withdrawal", ["empty", "closed", "other", "invalid"])
def test_304_revalidates_observation_only_and_200_withdraws(tmp_path, withdrawal):
    feed = Feed(game())
    feed.poll(tmp_path)
    before = se.publication("nhl", NOW)
    feed.status = 304
    st = feed.poll(tmp_path, NOW + 120)
    assert feed.lines[1][1] == '"fixture"' and st["not_modified"] == 1 and len(feed.looked) == 1
    row, = se.candidates("nhl", NOW + 120)
    assert row["source_at"] == NOW - 20 and row["seen"] == NOW + 120
    assert se.publication("nhl", NOW + 120) != before
    feed.status = 200
    feed.rows = {"empty": [], "closed": [dict(r, status="closed") for r in game()],
                 "other": game("cbb"), "invalid": {"missing": []}}[withdrawal]
    feed.poll(tmp_path, NOW + 240)
    assert not se.publication("nhl", NOW + 240) and not se.candidates("nhl", NOW + 240)
    feed.status = 304
    feed.poll(tmp_path, NOW + 360)
    assert not se.candidates("nhl", NOW + 360)


def test_lines_failure_keeps_original_timestamps_and_respects_backoff(tmp_path):
    feed = Feed(game())
    feed.poll(tmp_path)
    feed.fail = bp.FetchError("slow", 429, 960)
    st = feed.poll(tmp_path, NOW + 120)
    feed.poll(tmp_path, NOW + 240)
    assert len(feed.lines) == 2 and st["backoff_until"] >= NOW + 1080
    assert se.candidates("nhl", NOW + 899)[0]["seen"] == NOW
    assert not se.candidates("nhl", NOW + 900)


@pytest.mark.parametrize("status,delay", [(403, None), (429, 380), (503, 380)])
def test_lookup_refusal_holds_all_name_reads_but_not_line_poll(tmp_path, status, delay):
    feed = Feed(game() + game("cfb"))
    feed.players["nhl", "7"] = bp.FetchError("hold", status, delay)
    st = feed.poll(tmp_path)
    assert st["lookups_until"] >= NOW + (delay or cfg()["backoff_max_s"])
    assert st["lookup_status"] == status and st["failures"] == 0
    feed.status = 304
    feed.poll(tmp_path, NOW + 120)
    assert len(feed.lines) == 2 and feed.looked == [("nhl", "7")]
    assert not se.candidates("nhl", NOW + 120) and not se.candidates("cfb", NOW + 120)


def test_one_remaining_slot_rotates_sports_and_ids_even_after_bad_profiles(tmp_path):
    cfg()["player_lookups_per_poll"] = 2
    feed = Feed([line()] + [r for s in CASES for r in (*game(s), quote(s, "8"))])
    for s in CASES:
        feed.players[s, "7"] = {"active": False}
    feed.poll(tmp_path)
    assert feed.looked == [("cs", "7"), ("nhl", "7")]
    cfg()["player_lookups_per_poll"] = 1
    feed.status = 304
    for i in range(1, 10):
        feed.poll(tmp_path, NOW + 120 * i)
    assert feed.looked[1:] == [(s, sid) for sid in ("7", "8") for s in CASES]
    for s in CASES:
        assert [x["subject_id"] for x in se.candidates(s, NOW + 1080)] == ["8"]


def test_primary_pressure_wall_time_and_overfull_sport_fail_closed(tmp_path, monkeypatch):
    cfg()["player_lookups_per_poll"] = 1
    feed = Feed([line()] + game())
    feed.poll(tmp_path)
    assert feed.looked == [("cs", "7")] and not se.candidates("nhl", NOW)
    elapsed = iter((0, se.MAX_SECONDS))
    feed.poll(tmp_path, NOW + 120, clock=lambda: next(elapsed))
    assert len(feed.looked) == 1
    monkeypatch.setattr(se, "MAX_ROWS", 2)
    # the cap counts only added-stat rows: two of them plus unmapped markets stay within it
    feed.rows = game() + [quote(sid="8")] + [quote(sid=str(20 + i), stat="fantasy_points") for i in range(5)] + game("cbb")
    st = feed.poll(tmp_path, NOW + 240)
    assert st["_extra_capped"] == () and st["extra_status"] == "unmatched candidates"
    feed.rows = game() + [quote(sid="8"), quote(sid="9")] + game("cbb")
    st = feed.poll(tmp_path, NOW + 360)
    assert not se.candidates("nhl", NOW + 360) and se.candidates("cbb", NOW + 360)
    assert st["_extra_capped"] == ("nhl",) and st["extra_status"] == "unmatched candidates; row cap: nhl"


def test_primary_profile_resolves_same_id_once_and_future_primary_market_wins(tmp_path):
    feed = Feed(game("nba") + [quote("nba", stat="points")])
    st = feed.poll(tmp_path)
    assert feed.looked == [("nba", "7")] and se.candidates("nba", NOW)[0]["stat"] == "pr"
    assert [r["stat"] for r in st["offers"]] == ["points"]
    bp.providers()["sleeper"]["stats"]["nba"]["another_alias"] = ["pr", "game"]
    feed.poll(tmp_path, NOW + 120)
    assert not se.candidates("nba", NOW + 120)
    assert feed.looked == [("nba", "7")] and [r["stat"] for r in st["offers"]] == ["points"]


def test_legacy_cached_name_is_never_identity_proof(tmp_path):
    bp.save_players(tmp_path, {"nba": {"7": {"name": "Wrong Person", "team": "PHI", "at": NOW}}})
    feed = Feed(game("nba") + [quote("nba", stat="points")])
    st = feed.poll(tmp_path)
    assert feed.looked == [("nba", "7")]
    assert st["offers"][0]["player"] == "Wrong Person"   # untouched primary cache
    assert se.candidates("nba", NOW)[0]["player"] == "Test Nba"
    assert bp.load_players(tmp_path)["nba"]["7"]["name"] == "Wrong Person"


def test_expired_roster_cannot_survive_304(tmp_path):
    cfg()["player_cache_days"] = 180 / 86400
    feed = Feed(game())
    feed.poll(tmp_path)
    feed.status = 304
    feed.poll(tmp_path, NOW + 120)
    assert se.candidates("nhl", NOW + 179)[0]["expires"] == NOW + 180
    assert not se.publication("nhl", NOW + 180)
    feed.players["nhl", "7"] = {"sport": "cbb"}
    feed.poll(tmp_path, NOW + 240)
    assert len(feed.looked) == 2 and not se.candidates("nhl", NOW + 240)


@pytest.mark.parametrize("mod", [{"active": False}, {"sport": "nba"}, {"team": "FLA"},
                                 {"player_id": "9"}, {"first_name": None}, {"espn_id": "bad"}])
def test_no_name_without_same_active_player_and_team(tmp_path, mod):
    feed = Feed(game())
    feed.players["nhl", "7"] = mod
    feed.poll(tmp_path)
    assert not se.candidates("nhl", NOW)


@pytest.mark.parametrize("key", ["sport", "subject_id", "game_id", "market_type", "wager_type",
                                 "line_type", "outcome_type", "subject_type", "game_status",
                                 "season", "season_type", "subject_team", "outcome_value", "outcome"])
def test_crossed_option_never_accepted(tmp_path, key):
    feed = Feed(game())
    feed.rows[0]["options"][1][key] = "other"
    feed.poll(tmp_path)
    assert not se.candidates("nhl", NOW) and not feed.looked


def test_invalid_or_ambiguous_inputs_create_no_lookups(tmp_path):
    d = quote(sid="14")
    d["options"][0]["outcome"] = "under"
    unavailable = quote(sid="15")
    for opt in unavailable["options"]:
        opt["payout_multiplier"] = "1"
    collision = quote(sid="16")
    for opt in collision["options"]:
        opt["outcome_value"] += 1
    feed = Feed([quote(sid="1", game="20260230_FLA_STL"), quote(sid="2", team="NYR", game="20261221_FLA_BOS"),
                 quote(sid="../bad"), quote(sid="3", stat="first_qtr_points"),
                 quote(sid="4", stat="fantasy_points"), dict(quote(sid="5"), game_status="live"),
                 dict(quote(sid="6"), line_type="alternate"), dict(quote(sid="7"), status="closed"),
                 dict(quote(sid="8"), updated_at=(NOW + 7200) * 1000), dict(quote(sid="9"), options=None),
                 dict(quote(sid="10"), market_type="wrong"), d, unavailable, collision, quote(sid="16"),
                 dict(quote(sid="11"), sport=[]), dict(quote(sid="12"), subject_type="team"),
                 dict(quote(sid="13"), period="first_period")])
    feed.poll(tmp_path)
    assert not feed.looked and not se.candidates("nhl", NOW)


def test_opaque_id_needs_both_teams_dated_id_allows_one_quoted_team(tmp_path):
    feed = Feed([quote(s) for s in CASES])
    feed.poll(tmp_path)
    assert feed.looked == [("nhl", "7"), ("cbb", "7")]
    assert se.candidates("nhl", NOW)[0]["teams"] == ["STL"]
    assert se.candidates("cbb", NOW)[0]["teams"] == ["TTU"]
    feed.rows = game("cfb") + [quote("cfb", "9", team="APP", stat="fantasy_points")]
    feed.poll(tmp_path, NOW + 120)
    assert not se.candidates("cfb", NOW + 120)
    feed.rows = game("cfb")
    feed.rows[1]["status"] = "closed"
    feed.poll(tmp_path, NOW + 240)
    assert not se.candidates("cfb", NOW + 240)


def test_one_paid_side_only_and_qb_only_interceptions(tmp_path):
    rows = game("cfb", stat="interceptions") + [quote("cfb", "8", stat="interceptions")]
    rows[0]["options"][1]["status"] = "closed"
    feed = Feed(rows)
    feed.players["cfb", "7"] = {"position": "QB"}
    feed.players["cfb", "8"] = {"position": "CB"}
    feed.poll(tmp_path)
    r, = se.candidates("cfb", NOW)
    assert r["stat"] == "pass_int" and r["subject_id"] == "7" and r["over"] == 1.8 and r["under"] is None


def test_withdrawals_and_changes_disappear_before_slow_lookup(tmp_path):
    feed = Feed([quote(), quote(sid="8"), quote(sid="9")])
    feed.poll(tmp_path)
    assert len(se.candidates("nhl", NOW)) == 3
    changed = quote(sid="8")
    for o in changed["options"]:
        o["outcome_value"] += 1
    feed.rows = [quote(), changed, quote(sid="10")]
    mid_poll = []

    def fetch(url, **kw):
        if "/players/" in url:
            mid_poll.extend(se.candidates("nhl", NOW + 120))
        return feed(url, **kw)

    bp.poll_sleeper(tmp_path, now=NOW + 120, fetch=fetch, sleep=lambda _: None)
    row, = mid_poll
    assert row["subject_id"] == "7" and row["seen"] == NOW
    assert {r["subject_id"] for r in se.candidates("nhl", NOW + 120)} == {"7", "8", "10"}
    feed.rows = [quote(sid="9", game="20261222_FLA_STL")]
    feed.poll(tmp_path, NOW + 240)
    assert feed.looked.count(("nhl", "9")) == 1
    assert se.candidates("nhl", NOW + 240)[0]["game_id"] == "20261222_FLA_STL"


def test_malformed_200_is_not_a_revalidatable_generation(tmp_path):
    feed = Feed(game())
    feed.poll(tmp_path)
    st = bp.poll_sleeper(tmp_path, now=NOW + 120, fetch=lambda *a, **k: (200, b"{", None))
    assert not se.candidates("nhl", NOW + 120) and st["etag"] is None
    feed.status = 304
    feed.poll(tmp_path, NOW + 240)
    assert not se.candidates("nhl", NOW + 240)


def test_every_approved_map_and_only_full_game_scope(tmp_path):
    rows = []
    for s, stats in se.STATS.items():
        rows.extend(quote(s, stat=raw) for raw in stats)
        rows.append(game(s)[1])
        rows.extend(quote(s, stat=raw) for raw in ("assists_first_period", "fantasy_points",
                                                   "first_qtr_points", "anytime_touchdowns"))
    feed = Feed(rows)
    feed.players["cfb", "7"] = {"position": "QB"}
    feed.poll(tmp_path)
    for s, stats in se.STATS.items():
        got = se.candidates(s, NOW)
        assert {r["raw_stat"]: r["stat"] for r in got} == stats
        assert all(r["period"] == "full_game" for r in got)
        assert len(set(r["source_id"] for r in got)) == len(got)


# --- review fixes (release 2) ---

def test_failed_identity_lookups_are_held_not_refetched_every_poll(tmp_path):
    feed = Feed(game() + game("cfb"))
    feed.players["nhl", "7"] = {"active": False}                       # fetched, fails the identity checks
    feed.players["cfb", "7"] = bp.FetchError("gone", 404, None)        # no usable answer
    feed.poll(tmp_path)
    assert sorted(feed.looked) == [("cfb", "7"), ("nhl", "7")]
    feed.status = 304
    for i in range(1, 6):
        feed.poll(tmp_path, NOW + 120 * i)
    assert len(feed.looked) == 2                                       # neither asked again while held
    t = NOW + se.UNREADABLE_S + 1
    feed.poll(tmp_path, t)
    assert feed.looked[2:] == [("cfb", "7")]                           # the short hold ended first
    feed.poll(tmp_path, NOW + se.REJECTED_S + 1)
    assert ("nhl", "7") in feed.looked[3:]
    assert not se.candidates("nhl", NOW + se.REJECTED_S + 1)


def test_failed_lookup_is_asked_again_when_the_row_team_changes(tmp_path):
    feed = Feed(game())
    feed.players["nhl", "7"] = {"team": "FLA"}                         # Sleeper says FLA, the line says STL
    feed.poll(tmp_path)
    feed.poll(tmp_path, NOW + 120)
    assert feed.looked == [("nhl", "7")] and not se.candidates("nhl", NOW + 120)
    feed.rows = [quote(team="FLA"), quote("nhl", "91", team="STL", stat="fantasy_points")]
    feed.poll(tmp_path, NOW + 240)
    assert feed.looked == [("nhl", "7")] * 2 and se.candidates("nhl", NOW + 240)[0]["team"] == "FLA"


def test_refused_lookup_is_never_negative_cached(tmp_path):
    feed = Feed(game())
    feed.players["nhl", "7"] = bp.FetchError("slow", 429, 300)
    st = feed.poll(tmp_path)
    assert not st.get("_extra_failed")
    del feed.players["nhl", "7"]
    feed.status = 304
    feed.poll(tmp_path, st["lookups_until"] + 1)
    assert feed.looked == [("nhl", "7")] * 2 and se.candidates("nhl", st["lookups_until"] + 1)


def test_same_named_sleeper_teammates_are_never_bound_by_name(tmp_path):
    feed = Feed(game() + [quote(sid="8"), quote(sid="9")])
    feed.players["nhl", "8"] = {"first_name": "test."}                 # "Test Nhl" twice on STL (spelling aside)
    feed.poll(tmp_path)
    assert [r["subject_id"] for r in se.candidates("nhl", NOW)] == ["9"]


def test_release_off_switch_restores_the_480_read(tmp_path, monkeypatch):
    import supplemental_quotes as sq
    monkeypatch.setenv("SCOUT_SLEEPER_EXTRA", "0")
    feed = Feed([line()] + [r for s in CASES for r in game(s)])
    st = feed.poll(tmp_path)
    assert feed.lines == [(cfg()["lines_url"], None)] and feed.looked == [("cs", "7")]
    assert st["requests"] == 2 and "_extra_source" not in st and "extra_rows" not in st
    assert se.leagues() == () and all(se.publication(s, NOW) == () and se.candidates(s, NOW) == [] for s in CASES)
    assert sq._inputs("nhl", NOW)[-1] == ()
    assert [x["sport"] for x in bp.offers("sleeper", now=NOW)] == ["cs2"]
    assert "extra_rows" not in next(h for h in bp.health(now=NOW) if h["id"] == "sleeper")
    monkeypatch.setenv("SCOUT_SLEEPER_EXTRA", "1")
    feed.status = 304
    feed.poll(tmp_path, NOW + 120)
    assert feed.lines[-1] == (cfg()["lines_url"] + "&sports[]=nhl&sports[]=cbb&sports[]=cfb", None)


@pytest.mark.parametrize("sport", ["nba", "nfl", "cfb"])
def test_rematch_not_hidden_by_unsupported_market_or_missing_roster(sport):
    gid, home, away, _, _ = CASES[sport]
    rows = game(sport)
    assert se._league(sport, rows, NOW, {})
    other = str(int(gid) + 1)
    for stat in ("fantasy_points", None):
        hidden = [quote(sport, str(i), team=t, stat=stat, game=other)
                  for i, t in enumerate((home, away), 101)]
        assert not se._league(sport, rows + hidden, NOW, {})
        assert not se._league(sport, hidden + rows, NOW, {})
