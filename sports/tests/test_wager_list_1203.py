"""wl-1 (2026-12-03, Codex decision G, then Codex decision 5): every allowed_wager_types SHAPE x PrizePicks VARIANT through
the full sports path. One rule, sports/pp_wager.py, read by all three sports PrizePicks readers:
  UNKNOWN or CONFLICTING value (any variant, standard too) -> QUARANTINED: no side (adapters.pp_offers: quarantine reason
                     unknown_wager_types / conflicting_wager_types; sports/lines + soccer / tennis: pp_wager.QUARANTINED
                     count + one log line per value). Codex decision 5: never invent both sides from a value we cannot read.
  standard (also promo / flash, and NBA / NFL lines without odds_type), field absent / null or known -> both sides, the
                     verified PrizePicks standard-line convention (owner 2026-10-18 + 2026-12-01, f3777b6d)
  goblin / demon  known sides -> the feed's sides; field absent -> More only
Paths followed past the parsers:
  soccer / tennis: body -> expansion_offers.prizepicks -> expansion_board.save -> expansion_board.board -> make_forecast
  NBA / NFL:       body -> adapters.pp_offers -> worker._store_offers -> store.offers -> snapshots.offer_view ->
                   snapshots.compact_quote, and sports/lines.pp_parse on the same body (the two must agree).
Found by the offered-side e2e tests (PR #108): a list raised TypeError in the soccer / tennis read, a list on an NBA / NFL
standard line was quarantined while sports/lines.pp_parse read it two-sided, NBA / NFL gave a goblin / demon WITHOUT the
field an Under the feed never stated, and sports/lines.pp_parse read a goblin / demon 'under' as Over. Players and numbers
are TEST FIXTURES; the NBA / NFL body is the saved real pp_nba.json with one projection's fields set. Every null / list /
unknown / conflicting value is SYNTHETIC (no saved real body sends one: 2026-11-20 bodies + repo fixtures)."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from sports import adapters, config, expansion_offers, lines, pp_wager, snapshots, store, worker
from sports import expansion_board as board, expansion_forecasts as model
from sports.contracts import utc
from sports.tests import helpers as h
from sports.tests import test_offered_side_e2e_sports as e2e

MISSING = object()
SHAPES = {"over": "over", "under": "under", "under_or_over": "under_or_over", "list_over": ["over"],
          "list_under": ["under"], "list_both": ["over", "under"], "null": None, "missing": MISSING,
          "list_bogus": ["bogus"], "bogus": "bogus", "list_empty": [], "list_over_bogus": ["over", "bogus"],
          "comma_both": "over,under", "empty_string": "", "number": 3, "list_dict": [{"over": 1}],
          "over_or_bogus": "over_or_bogus", "list_under_null": ["under", None]}
KNOWN = {"over": ("over",), "under": ("under",), "under_or_over": ("over", "under"), "list_over": ("over",),
         "list_under": ("under",), "list_both": ("over", "under"), "comma_both": ("over", "under")}
BOTH = ("over", "under")
UNKNOWN = ("list_bogus", "bogus", "list_empty", "empty_string", "number", "list_dict")
CONFLICTING = ("list_over_bogus", "over_or_bogus", "list_under_null")
QUARANTINED = UNKNOWN + CONFLICTING


def reason(shape):
    return "unknown_wager_types" if shape in UNKNOWN else "conflicting_wager_types"


def expected(shape, variant):
    """The rule: the sides offered, or None = left out / quarantined."""
    if shape in QUARANTINED:
        return None
    if variant in ("standard", "promo", "flash"):
        return BOTH
    if shape in KNOWN:
        return KNOWN[shape]
    return ("over",) if shape in ("null", "missing") else None


def _set(attrs, shape, variant):
    attrs.pop("allowed_wager_types", None)
    if SHAPES[shape] is not MISSING:
        attrs["allowed_wager_types"] = SHAPES[shape]
    attrs["odds_type"] = variant if variant in ("goblin", "demon") else "standard"
    attrs["adjusted_odds"] = variant in ("goblin", "demon")
    attrs["is_promo"] = variant == "promo"
    attrs["flash_sale_line_score"] = 3.5 if variant == "flash" else None


# ---------------------------------------------------------------- the rule itself

@pytest.mark.parametrize("raw,kind,toks", [
    (None, "absent", None), ("over", "known", {"over"}), ("under", "known", {"under"}),
    ("under_or_over", "known", {"over", "under"}), ("over_or_under", "known", {"over", "under"}),
    ("Under_Or_Over", "known", {"over", "under"}), (["over"], "known", {"over"}), (("under",), "known", {"under"}),
    (["Over", "under"], "known", {"over", "under"}), (["under_or_over"], "known", {"over", "under"}),
    ("bogus", "unknown", None), ("", "unknown", None), ([], "unknown", None), (["bogus"], "unknown", None),
    ([None], "unknown", None), ({"over": 1}, "unknown", None), (3, "unknown", None),
    ("over_or_bogus", "conflicting", None), (["over", "bogus"], "conflicting", None), (["under", None], "conflicting", None),
])
def test_classify(raw, kind, toks):
    k, t = pp_wager.classify(raw)
    assert k == kind and (t == toks if toks is not None else t is None)
    assert pp_wager.classify() == ("absent", None)


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon"])
def test_sides_rule(shape, variant):
    a = {}
    _set(a, shape, variant)
    assert pp_wager.from_attributes(a, a["odds_type"]) == expected(shape, variant)


@pytest.mark.parametrize("shape", list(SHAPES))
def test_unknown_odds_type_never_gets_a_side_the_feed_did_not_state(shape):
    assert pp_wager.sides(None if SHAPES[shape] is MISSING else SHAPES[shape], "boost") == KNOWN.get(shape)


# ---------------------------------------------------------------- soccer / tennis: parser -> board -> forecast

def _exp_body(sport, shape, variant):
    start = utc(datetime.now(timezone.utc) + timedelta(hours=6))
    body = e2e._exp_body(sport, start, None)
    _set(body["data"][0]["attributes"], shape, variant)
    return body


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon"])
def test_soccer_tennis_full_path(sport, shape, variant, monkeypatch, tmp_path):
    for k in ('SOCCER_HALF_THIN_GUARD', 'TENNIS_HISTORY_DEPTH', 'SOCCER_GA_PRIOR', 'TENNIS_POP_SHRINK',
              'TENNIS_THIN_LEAN_CAP', 'SOCCER_FM_ZERO_FILL', 'SOCCER_SA_INPUTS', 'TENNIS_UD_CHANCE_LETTER'):
        monkeypatch.delenv(k, raising=False)
    want = expected(shape, variant)
    now = utc(datetime.now(timezone.utc).replace(microsecond=0))
    parsed = expansion_offers.prizepicks(_exp_body(sport, shape, variant), sport, now)    # never raises on any shape
    if want is None:
        assert parsed == []                                       # no side can be stated: left out, never given one
        return
    assert len(parsed) == 1 and tuple(parsed[0]["sides"]) == want and parsed[0]["variant"] == variant
    monkeypatch.setenv(f'SCOUT_{sport.upper()}_ENABLED', '1')
    monkeypatch.setattr(board, 'root', lambda _: tmp_path)
    board.save(sport, parsed, {'prizepicks': {'ok': True, 'checked_at': now, 'offers': 1}}, now, tmp_path)
    status, data = board.board(SimpleNamespace(query={'sport': sport}))
    assert status == 200 and len(data['offers']) == 1
    offer = data['offers'][0]
    assert tuple(offer['sides']) == want                          # the offers the publisher reads
    f, reason = model.make_forecast(offer, e2e._facts(sport, offer, now), now)
    assert reason is None and f is not None and f['grade']
    assert f['side'] in want                                      # the graded side is always an offered side
    if want == BOTH:                                              # two-sided: the model's own higher-chance side (Under)
        assert f['side'] == 'under'


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["promo", "flash"])
def test_soccer_promo_and_flash_lines_stay_out_on_every_shape(sport, shape, variant):
    now = utc(datetime.now(timezone.utc))
    assert expansion_offers.prizepicks(_exp_body(sport, shape, variant), sport, now) == []


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("shape", list(SHAPES))
def test_soccer_tennis_missing_odds_type_is_not_read_as_standard(sport, shape):
    """Accepted difference (wl-1 review 2026-12-03, recorded in SHAPES.md): the soccer / tennis reader does NOT read a
    missing odds_type as standard (NBA / NFL, CS2 and LoL do) - such a line gets the feed's sides when known, otherwise it
    is left out, and its variant stays 'unknown'. No saved real body omits odds_type."""
    now = utc(datetime.now(timezone.utc))
    body = _exp_body(sport, shape, "standard")
    body["data"][0]["attributes"].pop("odds_type")
    parsed = expansion_offers.prizepicks(body, sport, now)
    want = KNOWN.get(shape)
    if want is None:
        assert parsed == []
    else:
        assert len(parsed) == 1 and tuple(parsed[0]["sides"]) == want and parsed[0]["variant"] == "unknown"


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("shape", list(SHAPES))
def test_soccer_tennis_adjusted_standard_line_is_two_sided(sport, shape):
    """standard + adjusted_odds=true (13 EPL, 6 tennis, 1 soccer rows in the 2026-11-20 bodies): both sides - the sports
    rule reads odds_type only. CS2 / the LoL center read adjusted_odds as goblin / demon: an owner-pending divergence
    pinned in tests/test_wager_shapes_cs2_1203 and lol/tests/test_wager_shapes_lol_1203."""
    now = utc(datetime.now(timezone.utc))
    body = _exp_body(sport, shape, "standard")
    body["data"][0]["attributes"]["adjusted_odds"] = True
    parsed = expansion_offers.prizepicks(body, sport, now)
    if shape in QUARANTINED:                                      # Codex decision 5: quarantined on every variant
        assert parsed == []
        return
    assert len(parsed) == 1 and tuple(parsed[0]["sides"]) == BOTH


# ---------------------------------------------------------------- NBA / NFL: adapter -> store -> board quote; lines archive

def _nba_body(league, shape, variant):
    body = e2e._pp_body(league, "over")
    p, = [x for x in body["data"] if x["id"] == e2e.REAL_STD_OVER]
    _set(p["attributes"], shape, variant)
    return body


@pytest.fixture
def db(tmp_path):
    d = store.connect(tmp_path / "wl1.db")
    yield d
    d.close()


@pytest.mark.parametrize("league", ["nba", "nfl"])
@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("variant", ["standard", "goblin", "demon", "promo", "flash"])
def test_nba_nfl_full_path_and_lines_archive_agree(league, shape, variant, db):
    want = expected(shape, variant)
    oid = f"pp:{e2e.REAL_STD_OVER}"
    lg = config.league(league)
    b = adapters.pp_offers(_nba_body(league, shape, variant), lg, h.T0, None)
    mine = [r for r in b.records if r.offer_id == oid]
    held = [q for q in b.quarantine if q.get("source_key") == e2e.REAL_STD_OVER]
    archived = [r for r in lines.pp_parse(_nba_body(league, shape, variant), lg) if r["offer_id"] == oid]
    if want is None:
        assert not mine and len(held) == 1 and held[0]["reason"] == reason(shape)
        assert not archived                                       # the lines archive leaves the same line out
        return
    assert len(mine) == 1 and not held and mine[0].offered_sides() == want
    assert mine[0].promotional == (variant in ("promo", "flash"))
    worker._store_offers(db, "prizepicks", league, b, h.T0, True)
    cur = [(rid, o) for rid, o in store.offers(db, league=league) if o.offer_id == oid]
    assert len(cur) == 1
    rid, o = cur[0]
    assert o.offered_sides() == want
    q = snapshots.offer_view(rid, o, {"revision": 1})
    assert {s["side"]: s["offered"] for s in q["sides"]} == {"over": "over" in want, "under": "under" in want}
    cq = snapshots.compact_quote(dict(q, last_seen_at=h.T0))
    assert cq["o"] == [int("over" in want), int("under" in want)]
    if variant in ("promo", "flash"):
        assert not archived                                       # the lines archive keeps no promotional line (unchanged)
    else:
        assert len(archived) == 1
        assert (archived[0]["sides"]["over"]["offered"], archived[0]["sides"]["under"]["offered"]) == \
            ("over" in want, "under" in want)


@pytest.mark.parametrize("shape", QUARANTINED)
def test_unknown_or_conflicting_value_on_a_standard_line_is_quarantined_not_two_sided(shape):
    """Codex decision 5 (reverses the wl-1 'standard = both sides whatever the field says' for values we cannot read, and
    restores d5f5338b's 'unknown field values still excluded'): the line is quarantined with its raw value, never stored
    with sides; the lines archive leaves it out and counts it."""
    lg = config.league("nba")
    b = adapters.pp_offers(_nba_body("nba", shape, "standard"), lg, h.T0, None)
    assert not [r for r in b.records if r.offer_id == f"pp:{e2e.REAL_STD_OVER}"]
    held, = [q for q in b.quarantine if q.get("source_key") == e2e.REAL_STD_OVER]
    assert held["reason"] == reason(shape) and held["payload"]["allowed_wager_types"] == SHAPES[shape]
    assert all("pp_allowed_wager_types" not in dict(r.extras) for r in b.records)     # the old verbatim-extras path is gone
    was = pp_wager.QUARANTINED.get(("sports.lines", reason(shape)), 0)
    assert not [r for r in lines.pp_parse(_nba_body("nba", shape, "standard"), lg) if r["offer_id"] == f"pp:{e2e.REAL_STD_OVER}"]
    assert pp_wager.QUARANTINED.get(("sports.lines", reason(shape)), 0) == was + 1


def test_soccer_tennis_quarantine_is_counted_and_logged_once_per_value(capsys):
    now = utc(datetime.now(timezone.utc))
    key_u, key_c = ("expansion_offers", "unknown_wager_types"), ("expansion_offers", "conflicting_wager_types")
    u0, c0 = pp_wager.QUARANTINED.get(key_u, 0), pp_wager.QUARANTINED.get(key_c, 0)
    for _ in range(2):
        assert expansion_offers.prizepicks(_exp_body("soccer", "bogus", "standard"), "soccer", now) == []
    assert expansion_offers.prizepicks(_exp_body("tennis", "list_over_bogus", "demon"), "tennis", now) == []
    assert pp_wager.QUARANTINED.get(key_u, 0) == u0 + 2 and pp_wager.QUARANTINED.get(key_c, 0) == c0 + 1
    assert capsys.readouterr().out.count("expansion_offers") <= 2          # once per distinct value per reader
    assert expansion_offers.prizepicks(_exp_body("soccer", "over", "standard"), "soccer", now)    # known: read, not counted
    assert pp_wager.QUARANTINED.get(key_u, 0) == u0 + 2


def test_unknown_odds_type_without_the_field_is_quarantined_not_given_sides():
    body = _nba_body("nba", "null", "standard")
    p, = [x for x in body["data"] if x["id"] == e2e.REAL_STD_OVER]
    p["attributes"]["odds_type"] = "boost"
    b = adapters.pp_offers(body, config.league("nba"), h.T0, None)
    held = [q for q in b.quarantine if q.get("source_key") == e2e.REAL_STD_OVER]
    assert [q["reason"] for q in held] == ["sides_not_stated"]
    assert not [r for r in lines.pp_parse(body, config.league("nba")) if r["offer_id"] == f"pp:{e2e.REAL_STD_OVER}"]


@pytest.mark.parametrize("league", ["nba", "nfl"])
@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("adjusted", [False, True])
def test_nba_nfl_missing_odds_type_reads_as_standard_in_both_readers(league, shape, adjusted):
    """NBA / NFL: a projection with no odds_type is a standard line in BOTH readers (adapters.pp_offers and
    sports/lines.pp_parse: `odds_type or "standard"`) - both sides whatever allowed_wager_types / adjusted_odds say. The
    wl-1 review mutation (dropping the fallback in both readers) survived every earlier test."""
    lg = config.league(league)
    oid = f"pp:{e2e.REAL_STD_OVER}"
    body = _nba_body(league, shape, "standard")
    p, = [x for x in body["data"] if x["id"] == e2e.REAL_STD_OVER]
    p["attributes"].pop("odds_type")
    p["attributes"]["adjusted_odds"] = adjusted
    b = adapters.pp_offers(body, lg, h.T0, None)
    mine = [r for r in b.records if r.offer_id == oid]
    if shape in QUARANTINED:                                      # Codex decision 5: quarantined on every variant
        assert not mine and [q["reason"] for q in b.quarantine if q.get("source_key") == e2e.REAL_STD_OVER] == [reason(shape)]
        assert not [r for r in lines.pp_parse(body, lg) if r["offer_id"] == oid]
        return
    assert len(mine) == 1 and mine[0].offered_sides() == BOTH
    assert not [q for q in b.quarantine if q.get("source_key") == e2e.REAL_STD_OVER]
    archived = [r for r in lines.pp_parse(body, lg) if r["offer_id"] == oid]
    assert len(archived) == 1 and archived[0]["odds_type"] == "standard"
    assert (archived[0]["sides"]["over"]["offered"], archived[0]["sides"]["under"]["offered"]) == (True, True)


def test_classify_matches_the_shared_table():
    """The same table every PrizePicks reader is tested against (CS2 prizepicks.wager_kind, the LoL center and scout)."""
    import json
    from pathlib import Path
    table = json.loads((Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "pp_wager_kind_1203.json")
                       .read_text(encoding="utf-8"))["cases"]
    for raw, kind in table:
        assert pp_wager.classify(raw)[0] == kind, raw


# ---------------------------------------------------------------- GENUINE saved bodies, as sent

def _fixture(name):
    import json
    from pathlib import Path
    return json.loads((Path(__file__).resolve().parent / "fixtures" / name).read_text(encoding="utf-8"))


def test_saved_real_tennis_body_reads_by_the_verified_convention():
    """GENUINE (2026-11-20 tennis body, trimmed to every class it holds): standard with no field / 'over' /
    'under_or_over' -> both sides (the verified standard-line convention); goblin / demon 'over' -> More only; goblin /
    demon with no field -> More only. Nothing quarantined."""
    body = _fixture("pp_tennis_2026-11-20_wager.json")
    sent = {str(p["id"]): (p["attributes"]["odds_type"], p["attributes"].get("allowed_wager_types", "<absent>"))
            for p in body["data"]}
    assert set(sent.values()) == {("standard", "<absent>"), ("standard", "over"), ("standard", "under_or_over"),
                                  ("goblin", "over"), ("demon", "over"), ("goblin", "<absent>"), ("demon", "<absent>")}
    q0 = {k: v for k, v in pp_wager.QUARANTINED.items() if k[0] == "expansion_offers"}
    rows = expansion_offers.prizepicks(body, "tennis", "2026-11-20T01:00:00Z")
    assert len(rows) == len(sent) == 21
    for r in rows:
        ot, _ = sent[r["offer_id"].split(":")[-1]]
        assert tuple(r["sides"]) == (BOTH if ot == "standard" else ("over",)), r["offer_id"]
    assert {k: v for k, v in pp_wager.QUARANTINED.items() if k[0] == "expansion_offers"} == q0


@pytest.mark.parametrize("league", ["nba"])
def test_saved_real_nba_body_reads_by_the_verified_convention(league):
    """GENUINE (sports/tests/fixtures/pp_nba.json as sent): standard 'over' / 'under_or_over' / no field -> both sides;
    goblin / demon 'over' -> More only; goblin / demon 'under_or_over' -> both (the feed's sides). No wager quarantine in
    either NBA / NFL reader, and the two agree."""
    body = _fixture("pp_nba.json")
    lg = config.league(league)
    sent = {f"pp:{p['id']}": (p["attributes"].get("odds_type") or "standard", p["attributes"].get("allowed_wager_types"))
            for p in body["data"]}
    b = adapters.pp_offers(body, lg, h.T0, None)
    assert not [q for q in b.quarantine if q["reason"].endswith("_wager_types") or q["reason"] == "sides_not_stated"]
    archive = {r["offer_id"]: (r["sides"]["over"]["offered"], r["sides"]["under"]["offered"]) for r in lines.pp_parse(body, lg)}
    assert b.records and archive
    for r in b.records:
        ot, w = sent[r.offer_id]
        want = BOTH if ot == "standard" or w == "under_or_over" else ("over",)
        assert r.offered_sides() == want, (r.offer_id, ot, w)
        if r.offer_id in archive:
            assert archive[r.offer_id] == ("over" in want, "under" in want)
