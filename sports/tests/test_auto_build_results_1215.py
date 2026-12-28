"""Only the matched board display and exact current official settlement count."""

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from sports import archive, settlement, snapshots, store
from sports import auto_build_results as ab
from sports import results_public as rp
from sports.contracts import Event, Membership, SideQuote, Team
from sports.model import shown
from sports.tests import helpers as h

ROSTER = "2026-12-05T01:00:00Z"
OFFER = "2026-12-06T00:15:00Z"
FORECAST = "2026-12-06T00:30:00Z"
DISPLAY = "2026-12-06T00:35:00Z"
START = "2026-12-06T01:00:00Z"
FINAL = "2026-12-06T05:00:00Z"
NOW = "2026-12-07T08:00:00Z"
CAL = "cal-mi-1:624212f1c8bab7e9"


def _prices(a, b):
    return tuple(SideQuote(side, True, "payout_multiplier", multiplier=amount)
                 for side, amount in (("over", a), ("under", b)))


def _seed(
    con,
    lg="nfl",
    event=1,
    player=1,
    oid="prop",
    value=52.0,
    line=55.5,
    side="under",
    chance=0.68,
    push=0.0,
    display=DISPLAY,
    cal=CAL,
    fallback=False,
    overrides=None,
    fc_changes=None,
    shown_changes=None,
    member_changes=None,
    settlement_changes=None,
    later_event=None,
    book=None,
):
    pid = f"{lg}:player:espn:{player}"
    eid = f"{lg}:espn:{event}"
    home, away = [f"{lg}:team:espn:{k}" for k in (11, 22)]
    for key, abbr in ((home, "BUF"), (away, "LAC")):
        store.put(con, Team(team_id=key, league=lg, abbr=abbr, name=abbr, observed_at=ROSTER, known_at=ROSTER))
    m = Membership(player_id=pid, team_id=home, valid_from=ROSTER, observed_at=ROSTER, known_at=ROSTER)
    store.put(con, replace(m, **(member_changes or {})))
    scheduled = Event(
        event_id=eid,
        league=lg,
        season=2026,
        season_type="regular",
        home_team_id=home,
        away_team_id=away,
        start_source="espn",
        start_utc=START,
        status="scheduled",
        observed_at=ROSTER,
        known_at=ROSTER,
    )
    store.put(con, scheduled)
    stat, part = ("points", "pts") if lg == "nba" else ("rec_yds", "rec_yds")
    book = book or ("prizepicks" if lg == "nba" else "underdog")
    offer = h.offer(
        platform=book,
        oid=oid,
        team="BUF",
        league=lg,
        event_id=eid,
        player_id=pid,
        stat=stat,
        line=line,
        variant="standard" if book == "prizepicks" else "balanced",
        sides=_prices(1., 1.) if book == "underdog" else None,
        observed_at=OFFER,
        listed_start_utc=START,
    )
    offer = replace(offer, **(overrides or {}))
    rid = store.put(con, offer)["record_id"]
    version = ab._models(lg)[stat]
    win, lose = chance * (1 - push), (1 - chance) * (1 - push)
    over, under = (win, lose) if side == "over" else (lose, win)
    opts = {
        "league": lg,
        "event_id": eid,
        "player_id": pid,
        "stat": stat,
        "line": line,
        "model_version": "sm-1",
        "scope": offer.scope,
        "forecast_at": FORECAST,
        "observed_at": FORECAST,
        "known_at": FORECAST,
        "artifact_version": version[0],
        "calibration_version": version[1],
        "grade_policy_version": "sports-gp-1",
        "offer_snapshot_ids": (rid,),
        "input_snapshot_ids": (rid,),
        "p_over": over,
        "p_under": under,
        "p_push": push,
        "p_over_given_no_push": over / (1 - push),
        "p_under_given_no_push": under / (1 - push),
        "chosen_side": side,
        "sides_available": offer.offered_sides(),
        "projection_mean": line + (0.1 if side == "over" else -0.1),
    }
    opts.update(fc_changes or {})
    fc = h.forecast(**opts)
    fid = store.put(con, fc)["record_id"]
    x = {"ln": side, "pl": round(win, 4), "gr": "Lean" if fallback else "A", "gp": "sports-gp-1", "v": "cf-2"}
    if lg == "nba":
        x["pbasis"] = "excl_push" if push else "incl_push"
        if push:
            x.update(pd=round(chance, 4), plo=round(lose, 4), pp=round(push, 4))
    if fallback:
        x.update(cr="cf-1", cfb="identity-fallback:short")
    q = {
        "forecast_id": fid,
        "record_id": rid,
        "platform": book,
        "line": line,
        "sides": [
            s.to_dict() if hasattr(s, "to_dict") else {"side": s.side, "offered": s.offered} for s in offer.sides
        ],
        "x": x,
    }
    if cal:
        q["cal"] = {"f": fid, "po": round(over, 6), "pu": round(under, 6), "pp": round(push, 6), "v": cal}
    (entry,) = snapshots.as_shown_entries(lg, [{"stat": stat, "quotes": [q]}], {fid: fc.to_dict()}, display)
    entry.update(shown_changes or {})
    if display:
        shown.record_as_shown([entry], display)
    final = replace(scheduled, status="final", observed_at=FINAL, known_at=FINAL)
    store.put(con, replace(final, **(later_event or {})))
    fact = replace(h.stat(pid=pid, eid=eid, part=part, value=value, observed_at=FINAL), league=lg)
    out = settlement.settle_offer(offer, {part: fact}, final, FINAL)
    settlement.record(con, [replace(s, **(settlement_changes or {})) for s in out])
    return fc, offer, entry, out


def _build(con, lg="nfl", at=NOW):
    return rp._league(con, lg, at).get("auto_build", {})


def test_exact_shape_and_event_balancing():
    with store.opened() as con:
        _seed(con, player=1, oid="one", chance=0.72, fallback=True)
        _seed(con, player=2, oid="two", chance=0.72, fallback=True)
        _seed(con, player=3, oid="three", chance=0.72, fallback=True)
        _seed(con, event=2, player=4, oid="four", value=70, chance=0.66, fallback=True)
        out = _build(con)
        assert out.get("version") == "ab-results-2" and out["basis"] == "as_shown_decided", out
        assert out["sport"] == "nfl" and out["as_of"] == NOW and out["audit"]["accepted"] == 4, out
        assert out["cells"] == [
            {
                "model": "sm-1",
                "stat": "rec_yds",
                "period": "full_game",
                "side": "under",
                "band": "65%+",
                "artifact": "sm-1:cc56aeb8b88c31d8",
                "calibration": "cal-1:0.98,0.98",
                "display_cal": CAL,
                "uncalibrated": True,
                "platform": "underdog",
                "variant": "balanced",
                "payout_terms": "1x/1x",
                "sm3": None,
                "shown_basis": "incl_push",
                "matches": 2,
                "n": 4,
                "wins": 3,
                "losses": 1,
                "pushes": 0,
                "printed": 0.69,
                "observed": 0.5,
                "through": FINAL,
            }
        ]


def test_original_pricing_and_residual_are_separate_before_game_weighting():
    with store.opened() as con:
        for n, (book, overrides, residual, value) in enumerate((
            ("prizepicks", {}, None, 52.),
            ("prizepicks", {"sides": _prices(1., 1.)}, None, 59.),
            ("underdog", {}, None, 59.),
            ("underdog", {}, "sm3-2", 52.),
            ("underdog", {"variant": "standard"}, None, 52.),
        ), 1):
            versions = {"as": "sh-2", "gp": "sports-gp-1", "conf": "cf-2", "cal": CAL}
            if residual:
                versions["sm3"] = residual
            _seed(con, player=n, oid=f"real{n}", book=book, value=value, overrides=overrides,
                  shown_changes={"versions": versions})
        result = _build(con)
        assert result["audit"]["accepted"] == 5
        assert {(c["platform"], c["variant"], c["payout_terms"], c["sm3"]): c["observed"]
                for c in result["cells"]} == {
            ("prizepicks", "standard", "no_modifier", None): 1.,
            ("prizepicks", "standard", "1x/1x", None): 0.,
            ("underdog", "balanced", "1x/1x", None): 0.,
            ("underdog", "balanced", "1x/1x", "sm3-2"): 1.,
            ("underdog", "standard", "1x/1x", None): 1.,
        }
        assert all(c["matches"] == c["n"] == 1 for c in result["cells"])


@pytest.mark.parametrize("book,sides", [
    ("underdog", _prices(.95, 1.04)),
    ("underdog", _prices(1, .91)),
    ("underdog", _prices(None, 1)),
    ("underdog", (SideQuote("over", True), SideQuote("under", True))),
    ("prizepicks", _prices(1, None)),
    ("prizepicks", _prices(1.01, 1)),
    ("prizepicks", (SideQuote("over", True, "decimal", price=1.9), SideQuote("under", True))),
    ("underdog", (replace(_prices(1, 1)[0], ask=.47), _prices(1, 1)[1])),
])
def test_missing_or_adjusted_pair_never_supplies_history(book, sides):
    with store.opened() as con:
        _seed(con, book=book, overrides={"sides": sides})
        result = _build(con)
        assert result["cells"] == []
        assert result["audit"]["rejected"] == {"price_terms": 1}


@pytest.mark.parametrize("modified_first", [False, True])
def test_first_per_platform_never_replaced_by_a_later_eligible_price(modified_first):
    with store.opened() as con:
        _seed(con, book="prizepicks", oid="pp")
        _seed(con, book="underdog", oid="ud-first", overrides={"sides": _prices(.95 if modified_first else 1., 1.)})
        _seed(con, book="underdog", oid="ud-later", fc_changes={"forecast_at": "2026-12-06T00:32:00Z"})
        sample = ab.Reliability("nfl", NOW, rp.BANDS)
        for row in reversed(rp.rows_for(con, "nfl")):
            sample.add(row)
        result = sample.result(con)["auto_build"]
        assert result["audit"]["scanned"] == 3
        assert result["audit"]["accepted"] == (1 if modified_first else 2)
        rejected = {"duplicate_prop": 1, **({"price_terms": 1} if modified_first else {})}
        assert result["audit"]["rejected"] == rejected
        assert {c["platform"] for c in result["cells"]} == (
            {"prizepicks"} if modified_first else {"prizepicks", "underdog"})


def test_push_basis_cell_and_repeated_alternatives(monkeypatch):
    monkeypatch.setenv("SPORTS_LATEST_LINE", "0")
    with store.opened() as con:
        for i in (1, 2):
            # The exact same player and game receive two standard lines and two
            # offer ids at one line. Results must pick at most one.
            _seed(
                con,
                "nba",
                event=i,
                player=i,
                oid=f"p{i}",
                value=56.0,
                line=55.0,
                push=0.15,
                chance=0.61,
                side="over",
            )
            _seed(
                con,
                "nba",
                event=i,
                player=i,
                oid=f"alt{i}",
                value=56.0,
                line=54.0,
                push=0.15,
                chance=0.61,
                side="over",
            )
            _seed(
                con,
                "nba",
                event=i,
                player=i,
                oid=f"other{i}",
                value=56.0,
                line=55.0,
                push=0.15,
                chance=0.61,
                side="over",
            )
        _seed(
            con, "nba", event=3, player=3, oid="push", value=55.0, line=55.0, push=0.15, chance=0.61, side="over"
        )
        result = _build(con, "nba")
        assert result["audit"]["scanned"] == 3 and result["audit"]["accepted"] == 3, result
        (row,) = result["cells"]
        assert row["printed"] == 0.61 and row["observed"] == 1
        assert row["band"] == "60-65%" and row["side"] == "over" and row["shown_basis"] == "excl_push"
        assert (row["n"], row["wins"], row["matches"], row["pushes"]) == (2, 2, 2, 1)


def test_display_calibration_and_side_groups():
    with store.opened() as con:
        for i, (side, cal, fallback) in enumerate(
            (
                ("over", CAL, False),
                ("over", CAL, True),
                ("under", CAL, False),
                ("over", None, False),
                ("over", "pc-1:9d8d987b2a801b67", False),
            ),
            1,
        ):
            _seed(con, event=i, player=i, oid=str(i), side=side, cal=cal, fallback=fallback)
        cells = _build(con)["cells"]
        assert len(cells) == 5 and all(c["matches"] == 1 for c in cells)
        assert len({(c["side"], c["display_cal"], c["uncalibrated"]) for c in cells}) == 5


@pytest.mark.parametrize(
    "options",
    [
        {"display": None},
        {"display": START},
        {"display": OFFER},
        {"overrides": {"variant": "one_sided"}},
        {"overrides": {"variant": "demon"}},
        {"overrides": {"variant": "ladder_rung"}},
        {"overrides": {"scope": "first_half"}},
        {"overrides": {"team": "LAC"}},
        {"overrides": {"promotional": True}},
        {"overrides": {"listed_start_utc": "2026-12-06T02:30:00Z"}},
        {"overrides": {"listed_start_utc": DISPLAY}},
        {"later_event": {"start_utc": "2026-12-06T01:15:00Z"}},
        {"later_event": {"away_team_id": "nfl:team:espn:44"}},
        {"member_changes": {"team_id": "nfl:team:espn:23"}},
        {"member_changes": {"valid_to": FORECAST}},
        {"member_changes": {"observed_at": FINAL, "known_at": FINAL}},
        {"fc_changes": {"artifact_version": "sm-1:wrong"}},
        {"fc_changes": {"calibration_version": "cal-1:1,1"}},
        {"fc_changes": {"grade_policy_version": "sports-gp-2"}},
        {"fc_changes": {"model_version": "mi-1"}},
        {"shown_changes": {"line": 54.5}},
        {"shown_changes": {"stat": "rush_yds"}},
        {"shown_changes": {"offered": [True, False]}},
        {"shown_changes": {"basis": "excl_push"}},
        {"shown_changes": {"p_loss": 0.5}},
        {"shown_changes": {"chance": 0.55}},
        {"shown_changes": {"p_push": 0.05}},
        {"shown_changes": {"reason": "hold:cap"}},
        {"shown_changes": {"versions": {"as": "sh-2", "gp": "obsolete"}}},
        {"shown_changes": {"versions": {"as": "sh-2", "gp": "sports-gp-1", "cal": "unknown"}}},
        {"shown_changes": {"versions": {"as": "sh-1", "gp": "sports-gp-1"}}},
        {"settlement_changes": {"line": 56.5}},
        {"settlement_changes": {"player_id": "nfl:player:espn:8888"}},
        {"settlement_changes": {"stat": "rush_yds"}},
        {"settlement_changes": {"source": "other"}},
        {"settlement_changes": {"source_ref": None}},
        {"settlement_changes": {"known_at": "2026-12-10T12:00:00Z"}},
    ],
)
def test_missing_or_mismatched_evidence(options):
    with store.opened() as con:
        _seed(con, **options)
        assert not _build(con).get("cells"), options


def test_first_display_controls_and_cutoff(monkeypatch):
    with store.opened() as con:
        fc, _offer, entry, _ = _seed(con)
        shown.record_as_shown([dict(entry, side="over", shown_at="2026-12-06T00:50:00Z")], "2026-12-06T00:50:00Z")
        (row,) = _build(con)["cells"]
        assert row["wins"] == 1 and row["side"] == "under"
        assert not _build(con, at=START).get("cells")
        assert not _build(con, at="2027-02-05T00:00:00Z").get("cells")
        with monkeypatch.context() as m:
            m.setenv("SPORTS_AUTO_BUILD_RESULTS", "0")
            assert not _build(con)
        shown.append_correction(
            fc.forecast_id,
            entry["record_id"],
            {"grade": "Lean", "side": "under", "chance": 0.65},
            "manual correction",
            NOW,
        )
        assert not _build(con).get("cells")


def test_public_build_cache_archive_and_later_corrections(monkeypatch):
    with store.opened() as con:
        _fc, _offer, _entry, before = _seed(con)

    def published(cache):
        monkeypatch.setenv("SPORTS_RESULTS_CACHE", "1" if cache else "0")
        with store.opened(read_only=True) as con:
            assert rp.build(con, now=NOW)["ok"]
        return json.loads(rp.path().read_bytes())["leagues"]["nfl"]

    full = published(False)
    assert full["auto_build"]["cells"][0]["wins"] == 1
    assert published(True) == full
    with store.opened() as con:
        result = archive.run_pass(con, now=datetime(2026, 12, 12, 12, tzinfo=UTC))
        assert not result["error"] and result["rows"] >= 1, result
    from sports import results_cache

    with store.opened(read_only=True) as con:
        warm = results_cache.fill(con)
        assert warm["nfl"]["hits"] == 1 and warm["nfl"]["read"] == 0, warm
    assert published(True) == full
    assert published(False) == full
    with store.opened() as con:
        correction = "2026-12-06T11:00:00Z"
        rows = [
            replace(
                s,
                settlement_id=s.settlement_id + "2",
                source_value=60,
                outcome="over",
                status="win" if s.side == "over" else "loss",
                settled_at=correction,
                observed_at=correction,
                known_at=correction,
            )
            for s in before
        ]
        settlement.record(con, rows)
    corrected = published(True)
    assert corrected == published(False)
    (cell,) = corrected["auto_build"]["cells"]
    assert cell["losses"] == cell["n"] == 1 and cell["through"] == correction


def test_bounded_selection_and_timeout(monkeypatch):
    monkeypatch.setattr(ab, "MAX_PROPS", 2)
    with store.opened() as con:
        for n in range(1, 5):
            _seed(con, player=n, oid=str(n))
        first = _build(con)
        assert first["audit"]["accepted"] == 2 and first["audit"]["rejected"] == {"bounded_window": 2}
        monkeypatch.setattr(ab, "SECONDS", 0)
        partial = _build(con)
        assert not partial["cells"] and partial["audit"]["rejected"] == {"incomplete_read": 4}


def test_official_start_still_controls():
    later_tip = "2026-12-06T01:10:00Z"
    with store.opened() as con:
        _seed(con, "nba", overrides={"listed_start_utc": later_tip})
        _seed(con, "nba", player=2, oid="late", display=START, overrides={"listed_start_utc": later_tip})
        result = _build(con, "nba")
        assert result["audit"]["accepted"] == 1 and result["audit"]["rejected"] == {"start": 1}


def test_optional_archive_damage_does_not_break_results(monkeypatch):
    import lzma

    def broken(*args, **kwargs):
        raise lzma.LZMAError("corrupt archive")

    with store.opened() as con:
        _seed(con)
        before = rp._league(con, "nfl", NOW)
        monkeypatch.setattr(ab, "_records", broken)
        after = rp._league(con, "nfl", NOW)
        assert after["auto_build"]["cells"] == []
        assert after["auto_build"]["audit"]["rejected"] == {"incomplete_read": 1}
        assert after["bands"] == before["bands"]


def test_conflicting_memberships_not_accepted():
    with store.opened() as con:
        fc, *_ = _seed(con)
        store.put(
            con,
            Membership(
                player_id=fc.player_id,
                team_id="nfl:team:espn:22",
                valid_from=ROSTER,
                observed_at=ROSTER,
                known_at=ROSTER,
            ),
        )
        assert _build(con)["audit"]["rejected"] == {"membership": 1}


@pytest.mark.parametrize("change", ["late", "unmatched_index", "future_known"])
def test_archiving_never_makes_an_ineligible_observation_eligible(change):
    with store.opened() as con:
        _, _, entry, _ = _seed(con)
        rid = entry["record_id"]
        if change == "late":
            con.execute("UPDATE records SET late=1 WHERE record_id=?", (rid,))
        elif change == "unmatched_index":
            con.execute("UPDATE records SET event_id='nfl:espn:9999' WHERE record_id=?", (rid,))
        else:
            con.execute("UPDATE records SET known_at=? WHERE record_id=?", (FINAL, rid))
        con.commit()
        first = _build(con)
        assert first["audit"]["rejected"] == {"missing_offer": 1}
        result = archive.run_pass(con, now=datetime(2026, 12, 12, 12, tzinfo=UTC))
        assert not result["error"] and result["rows"] >= 1, result
    with store.opened(read_only=True) as con:
        again = _build(con)
        assert again == first and not again["cells"]


def test_precise_display_probability_takes_precedence_over_raw():
    with store.opened() as con:
        _seed(
            con,
            chance=0.61,
            shown_changes={"p_over": 0.29, "p_under": 0.71, "p_win": 0.71, "p_loss": 0.29, "chance": 0.71},
        )
        (row,) = _build(con)["cells"]
        assert row["band"] == "65%+" and row["printed"] == 0.71
        _seed(
            con,
            event=2,
            player=2,
            oid="fallback",
            chance=0.61,
            fallback=True,
            shown_changes={"p_over": 0.29, "p_under": 0.71, "p_win": 0.71, "p_loss": 0.29, "chance": 0.71},
        )
        assert _build(con)["audit"]["rejected"] == {"raw_chance": 1}


@pytest.mark.parametrize(
    "time,accept",
    [
        ("2026-12-06T00:31:00Z", False),
        ("2026-12-06T00:45:00Z", False),
        (START, True),
        (FINAL, True),
    ],
)
def test_roster_change_is_scoped_to_what_was_known_before_lock(time, accept):
    with store.opened() as con:
        fc, _, _, _ = _seed(con)
        store.put(
            con,
            Membership(
                player_id=fc.player_id,
                team_id="nfl:team:espn:11",
                valid_from=ROSTER,
                valid_to=FORECAST,
                observed_at=time,
                known_at=time,
            ),
        )
        store.put(
            con,
            Membership(
                player_id=fc.player_id,
                team_id="nfl:team:espn:22",
                valid_from=FORECAST,
                observed_at=time,
                known_at=time,
            ),
        )
        result = _build(con)
        assert bool(result["cells"]) == accept, result
