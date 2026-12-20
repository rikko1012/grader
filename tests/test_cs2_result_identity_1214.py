"""The exact-match settlement path for final placeholders and two missed maps."""

from datetime import date, datetime, timezone, timedelta
import pytest
import hltv
import picklog
import cs2_result_identity as ci

START = datetime(2026, 12, 13, 10, tzinfo=timezone.utc)


def offer(**other):
    data = dict(
        id=80,
        player_id="1001",
        slug="hltvp-1001",
        player="A",
        team="North",
        opponent="East/South winner",
        match_slug="hltv-821",
        match_start=START.isoformat(),
        status="open",
        prop="kills",
        line=30.5,
        pick="Less",
        scope="123",
        book="underdog",
    )
    return {**data, **other}


def missing(**other):
    data = dict(scope="12", opponent="South", player_id=1099, slug="hltvp-1099", player="J")
    return offer(**{**data, **other})


class Fixture:
    def __init__(self):
        self.game = [(date(2026, 12, 13), "Open", "North", "South", 1, 3, "bo5")]
        self.maps = [(1, 4, 101, 18), (2, 1, 102, 20), (3, 5, 103, 21), (4, 9, 104, 17)]
        self.scores = []
        self.details = []
        self.overview = []
        self.rows = []
        self.prior = [(820, "South", "East", 2, 0, "bo3")]
        self.team = [(1,)]
        for num, m, s, n in self.maps:
            k = (10, 7, 13, 22)[num - 1]
            h = (6, 4, 4, 10)[num - 1]
            x = 13 if num == 3 else n - 13
            self.scores.extend([(m, 11, "North", x), (m, 22, "South", n - x)])
            if num <= 3:
                self.rows.append(
                    dict(
                        team="North",
                        number=num,
                        map="map" + str(num),
                        hltv_match=821,
                        opponent="South",
                        opponent_id=22,
                        partial=False,
                        rounds=n,
                        kills=k,
                        headshots=h,
                        date="2026-12-13",
                        won=num == 3,
                    )
                )
            for i in range(10):
                tid = 11 if i < 5 else 22
                self.overview.append((m, tid, 1001 + i, chr(65 + i) if i != 9 else "Other", k))
                self.details.append((s, tid, 1001 + i, k, h))

    def execute(self, sql, args):
        assert sql.strip().startswith("SELECT")
        if "mo.event=%s" in sql:
            assert "mo.date<%s" in sql and "q.status='done'" in sql and args[0] == "Open"
            assert args[3] == args[4] == ["east", "south"]
            self.reply = self.prior
        elif "ps.playerid=%s" in sql:
            assert "mo.date<%s" in sql and args[:3] == (1099, 11, "J")
            self.reply = self.team
        else:
            if "FROM map_player_stats" in sql:
                assert args == ([101, 102, 103, 104], 821)
                self.reply = self.details
            else:
                assert args == (821,)
                if "FROM match_overview mo" in sql:
                    assert "q.status='done'" in sql and "mo.forfeited_maps=0" in sql
                    self.reply = self.game
                elif "FROM match_maps mm" in sql:
                    self.reply = self.maps
                elif "FROM matches m" in sql:
                    assert "m.mapid<>0" in sql
                    self.reply = self.scores
                elif "FROM player_stats ps" in sql:
                    assert "ps.mapid<>0" in sql
                    self.reply = self.overview
                elif "SELECT forfeited_maps" in sql:
                    self.reply = [(0,)]
                elif "SELECT date" in sql:
                    self.reply = [(self.game[0][0],)]
                else:
                    raise AssertionError(sql)

    def fetchone(self):
        return self.reply[0] if self.reply else None

    def fetchall(self):
        return self.reply

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def close(self):
        pass

    def cursor(self):
        return self


@pytest.fixture
def data(monkeypatch):
    monkeypatch.delenv("CS2_EXACT_FINISHES_1214", raising=False)
    return Fixture()


@pytest.fixture
def replay(monkeypatch, data):
    saved = {}
    monkeypatch.setattr(hltv, "_connect", lambda: data)
    monkeypatch.setattr(hltv, "_series_rows", lambda *a, **kw: data.rows)
    monkeypatch.setattr(hltv, "opponent_rows", lambda *a: ([], None))
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: dict(found=False))
    monkeypatch.setattr(picklog, "_player_identity", lambda *a: ([1001], False))
    monkeypatch.setattr(picklog, "_map_state", lambda *a: ({1, 2, 3, 4}, {1, 2, 3, 4}, 4))
    monkeypatch.setattr(picklog, "_rename_roster_ok", lambda *a: True)
    monkeypatch.setattr(picklog, "_settle_teams", lambda *a: ["North"])
    monkeypatch.setattr(picklog, "schedule_obs", lambda *a: [])
    monkeypatch.setattr(picklog, "_save_obs", lambda *a: None)
    monkeypatch.setattr(picklog, "_save_result", lambda key, v: saved.update(v))
    monkeypatch.setattr(picklog, "_note_pending", lambda *a, **kw: saved.update(pending=True))
    monkeypatch.setattr(picklog, "_hltv_start_evidence", lambda *a: (START, START, "fixture"))
    monkeypatch.setattr(picklog, "_set_result", lambda r, u, now: u)
    return lambda r: picklog._settle_one(None, None, r, START + timedelta(hours=5)), saved


@pytest.mark.parametrize(
    "prop,line,total,state,result",
    [("kills", 30.5, 30, "settled", 1), ("hs", 13.5, 14, "settled", 0), ("hs", 14, 14, "push", None)],
)
def test_full_path_scoped_only_and_leaves_offer_intact(replay, prop, line, total, state, result):
    resolve, saved = replay
    r = offer(prop=prop, line=line)
    outcome = resolve(r)
    assert outcome[0] == state and outcome[2:] == (total, result)
    assert saved["bracket"] == dict(
        rule="confirmed_bracket_winner",
        opponent_id=22,
        opponent="South",
        qualifier=820,
        player_id=1001,
        mapstats=[101, 102, 103],
    )
    assert saved["identity"] == "hltv id" and saved["maps_used"] == [1, 2, 3]
    assert "schedule" in saved and r == offer(prop=prop, line=line)


def test_full_roster_void_never_zero(replay):
    resolve, saved = replay
    assert resolve(missing()) == ("void", None, None, None)
    assert saved["dnp"]["maps_absent"] == [1, 2, 3, 4] and saved["dnp"]["verified"]
    assert "schedule" in saved


@pytest.mark.parametrize("maker", [offer, missing])
def test_off_restores_previous_wait(replay, monkeypatch, maker):
    resolve, saved = replay
    monkeypatch.setenv("CS2_EXACT_FINISHES_1214", "0")
    assert resolve(maker()) is None and not saved


@pytest.mark.parametrize("maker", [offer, missing])
def test_timing_hold_precedes_outcome(replay, monkeypatch, maker):
    resolve, saved = replay
    monkeypatch.setattr(
        picklog, "settlement_timing", lambda *a: ({"action": "pending", "reason": "unknown"}, {})
    )
    assert resolve(maker()) is None and saved.get("pending")


@pytest.mark.parametrize(
    "change",
    [
        dict(status="settled"),
        dict(book="prizepicks"),
        dict(book=""),
        dict(prop="assists"),
        dict(slug="hltvp-12"),
        dict(player_id=1),
        dict(player_id=None),
        dict(player_id=1001.1),
        dict(match_slug="hltv-88"),
        dict(team="Unknown"),
        dict(scope="1"),
        dict(match_start="2026-11-01"),
        dict(match_start="unknown"),
    ],
)
def test_fail_closed_on_keys(data, change):
    assert ci.finalist(data, offer(**change), 821, [1001], data.rows) is None
    if "book" not in change:        # fix-cs2-1220: PrizePicks / no-book rows may use missed_series (tests below)
        assert ci.missed_series(data, missing(**change), 821) is None


@pytest.mark.parametrize("field", ["game", "maps", "scores", "details", "overview"])
def test_incomplete_tables_do_not_count(data, field):
    getattr(data, field).pop()
    assert not ci.finalist(data, offer(), 821, [1001], data.rows)
    assert not ci.missed_series(data, missing(), 821)


@pytest.mark.parametrize(
    "field,index,value",
    [
        ("game", 0, (date(2026, 12, 13), "Open", "North", "South", 2, 2, "bo5")),
        ("maps", 1, (2, 1, 102, 19)),
        ("maps", 1, (2, 1, 101, 20)),
        ("maps", 1, (3, 1, 102, 20)),
        ("scores", 0, (4, 11, "North", 6)),
        ("details", 0, (101, 11, 1001, 10, None)),
        ("details", 0, (101, 11, 1001, 9, 6)),
        ("overview", 0, (4, 22, 1001, "A", 10)),
    ],
)
def test_unfinished_or_disagreeing_box(data, field, index, value):
    getattr(data, field)[index] = value
    assert not ci.finalist(data, offer(), 821, [1001], data.rows)
    assert not ci.missed_series(data, missing(), 821)


@pytest.mark.parametrize(
    "prior",
    [
        [],
        [(820, "South", "East", 0, 2, "bo3")],
        [(820, "South", "East", 1, 0, "bo3")],
        [(820, "South", "East", 2, 0, "bo3")] * 2,
        [(820, "South", "Other", 2, 0, "bo3")],
    ],
)
def test_must_prove_one_winner(data, prior):
    data.prior = prior
    assert not ci.finalist(data, offer(), 821, [1001], data.rows)


@pytest.mark.parametrize(
    "wrong",
    [
        dict(partial=True),
        dict(team="East"),
        dict(opponent="East"),
        dict(opponent_id=11),
        dict(hltv_match=822),
        dict(number=3),
        dict(kills=1),
        dict(headshots=0),
        dict(rounds=17),
    ],
)
def test_each_map_must_be_the_selected_players_real_line(data, wrong):
    data.rows[0].update(wrong)
    assert not ci.finalist(data, offer(), 821, [1001], data.rows)


def test_wrong_prior_identity_cannot_cross(data):
    for opp in ["East/South loser", "East/South", "South/South winner", "North/South winner", "TBD"]:
        assert not ci.finalist(data, offer(opponent=opp), 821, [1001], data.rows)
    assert not ci.finalist(data, offer(player="Someone"), 821, [1001], data.rows)
    assert not ci.finalist(data, offer(), 821, [1001, 1099], data.rows)


def test_any_map_appearance_or_name_collision_blocks_absence(data):
    data.overview[0] = (4, 11, 1001, "j", 10)
    assert not ci.missed_series(data, missing(), 821)
    data.overview[0] = (4, 11, 1099, "X", 10)
    data.details[0] = (101, 11, 1099, 10, 6)
    assert not ci.missed_series(data, missing(), 821)


def test_unsupported_rule_or_no_prior_team_proof(data, monkeypatch):
    data.team = []
    assert not ci.missed_series(data, missing(), 821)
    data.team = [(1,)]
    monkeypatch.setattr(ci.platform_rules, "dnp_decision", lambda *a: dict(action="void", verified=False))
    assert not ci.missed_series(data, missing(), 821)


@pytest.mark.parametrize("found", [dict(found=False, transient=True), dict(found=True, partial=True)])
def test_transient_or_partial_remains_open(replay, monkeypatch, found):
    resolve, saved = replay
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: found)
    assert resolve(missing()) is None and not saved


# fix-cs2-1220 (DEF-1 / D1): a player absent from every map of a confirmed-final HLTV series is a did-not-play for
# PrizePicks (verified player_dnp_match) and for no-platform rows (no_platform_dnp); the bracket check stays Underdog-only.


def test_prizepicks_absent_from_every_map_voids_by_its_own_rule(data):
    out = ci.missed_series(data, missing(book="prizepicks"), 821)
    assert out["rule"] == "player_dnp_match" and out["platform"] == "prizepicks" and out["verified"] is True
    assert out["maps_absent"] == [1, 2, 3, 4] and out["player_id"] == 1099 and out["match"] == 821


def test_underdog_result_unchanged(data):
    out = ci.missed_series(data, missing(), 821)
    assert out["rule"] == "player_missed_map_in_scope" and out["platform"] == "underdog" and out["verified"] is True


@pytest.mark.parametrize("book", [None, "", "  "])
def test_no_book_row_absent_from_every_map_voids_unverified(data, book):
    out = ci.missed_series(data, missing(book=book), 821)
    assert out["rule"] == "no_platform_dnp" and out["platform"] is None and out["verified"] is False
    assert out["maps_absent"] == [1, 2, 3, 4]


@pytest.mark.parametrize("book", ["prizepicks", None, "underdog"])
def test_player_on_any_map_never_voids(data, book):
    data.overview[0] = (4, 11, 1099, "J", 10)       # J played map 1 (both tables agree)
    data.details[0] = (101, 11, 1099, 10, 6)
    assert ci.missed_series(data, missing(book=book), 821) is None


@pytest.mark.parametrize("book", ["draftkings", "unknown book"])
def test_unknown_book_name_is_not_no_platform(data, book):
    assert ci.missed_series(data, missing(book=book), 821) is None


@pytest.mark.parametrize("book", ["prizepicks", None])
def test_series_not_confirmed_final_never_voids(data, book):
    data.game = [(date(2026, 12, 13), "Open", "North", "South", 1, 2, "bo5")]     # 1-2 in a BO5: still being played
    assert ci.missed_series(data, missing(book=book), 821) is None
    data.game = []                                                                # not 'done' / forfeited: no row
    assert ci.missed_series(data, missing(book=book), 821) is None


@pytest.mark.parametrize("flag,book", [("CS2_DNP_PP_1220", "prizepicks"), ("CS2_DNP_NOBOOK_1220", None)])
def test_rollback_flags_restore_previous_wait(data, monkeypatch, flag, book):
    monkeypatch.setenv(flag, "0")
    assert ci.missed_series(data, missing(book=book), 821) is None
    assert ci.missed_series(data, missing(), 821)["rule"] == "player_missed_map_in_scope"      # Underdog unaffected


@pytest.mark.parametrize("book", ["prizepicks", None, ""])
def test_bracket_finalist_stays_underdog_only(data, book):
    assert ci.finalist(data, offer(book=book), 821, [1001], data.rows) is None
    assert ci.finalist(data, offer(), 821, [1001], data.rows)["rule"] == "confirmed_bracket_winner"


@pytest.mark.parametrize("book", ["prizepicks", None])
def test_full_path_voids_prizepicks_and_member_rows(replay, book):
    resolve, saved = replay
    assert resolve(missing(book=book)) == ("void", None, None, None)
    assert saved["dnp"]["rule"] == ("player_dnp_match" if book else "no_platform_dnp")
    assert saved["dnp"]["maps_absent"] == [1, 2, 3, 4] and saved["source"] == "hltv" and "schedule" in saved


@pytest.mark.parametrize("book", ["prizepicks", None])
@pytest.mark.parametrize("found", [dict(found=False, transient=True), dict(found=True, partial=True)])
def test_full_path_transient_or_partial_keeps_open(replay, monkeypatch, book, found):
    resolve, saved = replay
    monkeypatch.setattr(hltv, "settle_totals", lambda *a: found)
    assert resolve(missing(book=book)) is None and not saved


@pytest.mark.parametrize("book", ["prizepicks", None])
def test_full_path_database_failure_keeps_open(replay, monkeypatch, book):
    resolve, saved = replay

    def down():
        raise OSError("hltv db unreachable")

    monkeypatch.setattr(hltv, "_connect", down)
    assert resolve(missing(book=book)) is None and not saved
