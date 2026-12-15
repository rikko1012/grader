"""Independent BO3 constraints, using synthetic controls and no observed outcomes."""

import hashlib

import pytest

from forecast_feedback import opportunity as op
from forecast_feedback import tail_probability as tail
from sports import expansion_forecasts as ff
from sports import expansion_offers as offers
from sports import expansion_research as ar
from sports.projection_candidates import tennis_matchup as model
from sports.research import tennis_bo3_audit_1215 as audit

BASE = "2026-12-15T07:00:00+00:00"
QUOTE = "2026-12-15T07:01:00+00:00"
STAMP = "2026-12-15T07:02:00+00:00"
CUTOFF = "2026-12-15T07:03:00+00:00"
START = "2026-12-15T10:00:00+00:00"
EVENT = "atp:365scores:atp_challenger:9182:12345"
PEOPLE = ["atp:player:365scores:1", "atp:player:365scores:2"]


def observations(left, right):
    bags = [{}, {}]
    for i, count in enumerate((left, right)):
        for j in range(count):
            score = (6, 2) if i == 0 else (2, 6)
            bags[i][f"{i}-{j}"] = (op.ts(BASE) - 200, op.ts(BASE) - 100, None, score, "fingerprint")
    return bags


@pytest.mark.parametrize("left,right", [(1, 1), (2, 7), (12, 8), (1, 80), (200, 4), (90, 90)])
def test_existing_set_law_equals_independent_aggregated_urn(left, right):
    distribution = model.distribution("sets", observations(left, right), PEOPLE, EVENT, None, BASE)
    margins = distribution["margins"]
    total = margins[PEOPLE[0], "full_game", "sets_played"]
    assert total == margins[PEOPLE[1], "full_game", "sets_played"]
    p = [margins[player, "full_game", "sets_won"] for player in PEOPLE]
    proof = audit.check([sum(v[1:]) for v in p] + [total[3]], [v[1] + 2 * v[2] for v in p] + [2 + total[3]])
    assert proof["compatible"]
    assert tuple(proof["implied_scores"].values()) == pytest.approx(audit.score_law(left, right), abs=1e-11)
    assert sum(total) == pytest.approx(1, abs=1e-12)


def test_service_draws_and_padding_obey_completed_match_law():
    games, mass, _ = model._service([(40, 20, 34, 23), (30, 21, 32, 19)], 73)
    assert len(games) == len(mass) == 8192
    assert sum(mass) == pytest.approx(1)
    valid = {(6, i) for i in range(5)} | {(7, 5), (7, 6)}
    a = b = third = 0
    for row in games:
        scores = [(x, y) for x, y in row if x or y]
        assert len(scores) in (2, 3) and all((max(x, y), min(x, y)) in valid for x, y in scores)
        wins = sum(int(x > y) for x, y in scores)
        assert max(wins, len(scores) - wins) == 2
        assert len(scores) == 2 or (scores[0][0] > scores[0][1]) != (scores[1][0] > scores[1][1])
        assert len(scores) == 3 or tuple(row[2]) == (0, 0)
        a += wins > 0
        b += wins < len(scores)
        third += len(scores) == 3
    assert a + b == len(games) + third


def test_members_can_disagree_even_if_one_identity_holds():
    assert audit.check([0.75, 0.75, 0.5], [1.25, 1.25, 2.5])["compatible"]
    assert not audit.check([0.75, 0.75, 0.5], [0.8, 1.7, 2.5])["compatible"]
    assert not audit.check([0.75, 0.75, 0.5], [1.2, 1.2, 2.5])["compatible"]
    assert not audit.check([0.75, 0.75, 0.4], [1.25, 1.25, 2.5])["compatible"]
    with pytest.raises(ValueError):
        audit.check([True, 0.75, 0.5], [1.25, 1.25, 2.5])


def fixture():
    rows = []
    doc = {
        "sport": "tennis",
        "built_at": STAMP,
        "forecasts_at": STAMP,
        "research_at": STAMP,
        "offers": [],
        "forecasts": {},
        "research": {},
    }
    for i, (stat, idx) in enumerate([("sets_won", 0), ("sets_won", 1), ("sets_played", 0)]):
        label, line = audit.MARKET[stat]
        name, rival = (("A", "B"), ("B", "A"))[idx]
        code = str(i + 1)
        ident = {"competition": "atp_challenger", "event_id": EVENT, "player_id": PEOPLE[idx]}
        o = offers.finish(
            {
                "sport": "tennis",
                "stat": stat,
                "label": label,
                "scope": "full_game",
                "variant": "balanced",
                "offer_id": code,
                "platform": "underdog",
                "player": name,
                "opponent": rival,
                "player_id": "tennis:underdog:" + str(idx + 1),
                "event_id": "tennis:underdog:123",
                "ud_ids": ["market-" + code, 123, "SoloGame"],
                "tour": "atp",
                "competition": "ATP Challenger Example",
                "start": START,
                "observed_at": QUOTE,
                "source_updated_at": BASE,
                "sides": {"over": {"multiplier": 0.8}, "under": {"multiplier": 1.2}},
                "line": line,
            }
        )
        doc["offers"].append(o)
        p = 0.75 if i < 2 else 0.5
        native = {
            "side": "over",
            "p_over": p,
            "p_under": 1 - p,
            "p_side": p,
            "p_push": 0,
            "projection": 1.25 if i < 2 else 2.5,
            "model_version": "native",
            "grade": "Lean",
        }
        f = dict(
            native,
            identity=ident,
            id=op.digest([code]),
            sport="tennis",
            scope="full_game",
            history_scope="full_game",
            context_used={"best_of": 3},
            stat=stat,
            platform="underdog",
            offer_id=code,
            offer_revision=o["revision"],
            line=line,
            start=START,
            made_at=BASE,
        )
        doc["forecasts"][ff.offer_key(o)] = f
        doc["research"][ar.key(o)] = {
            "identity": ident,
            "scope": "full_game",
            "checked_at": QUOTE,
            "event": {"event_id": EVENT, "start": START, "status": "scheduled"},
        }
        rows.append(
            {
                "sport": "tennis",
                "event": {
                    "id": EVENT,
                    "id_kind": "canonical",
                    "competition": "atp_challenger",
                    "status": "scheduled",
                    "start_utc": START,
                    "lock_utc": START,
                },
                "player": {"id": PEOPLE[idx], "name": name, "opponent": rival},
                "market": {"stat": stat, "stat_label": label, "period": "full_game", "line_type": "standard"},
                "offer": {
                    "offer_id": "e-" + hashlib.sha256(code.encode()).hexdigest()[:24],
                    "platform": "underdog",
                    "line": line,
                    "seen_at": QUOTE,
                    "revision": o["revision"],
                    "revision_kind": "exact",
                    "over": {"payout": 0.8, "offered": True},
                    "under": {"payout": 1.2, "offered": True},
                },
                "scout": dict(native, read_rev=f["id"], forecast_at=BASE),
            }
        )
    page = {
        "sport": "tennis",
        "basis": "production",
        "rows": [],
        "status": "no_capture",
        "next": None,
        "protocol": op.PROTOCOL,
    }
    return {"board": {"sport": "tennis", "records": rows}, "stamp": op.ts(STAMP)}, doc, [page]


def journal(doc):
    page = {
        "sport": "tennis",
        "basis": "production",
        "rows": [],
        "status": "ok",
        "next": None,
        "protocol": op.PROTOCOL,
    }
    for o in doc["offers"]:
        f = doc["forecasts"][ff.offer_key(o)]
        evidence = {
            "arm": "sets",
            "scope_protocol": model.PROTOCOL,
            "players": PEOPLE,
            "legal_paths": 1470,
            "history_hash": "a" * 64,
            "conditions": "no_verified_target_surface",
            "target_court": None,
            "input_cutoff": BASE,
            "latest_stat": BASE,
            "sides": audit.SIDES,
            "variant": "balanced",
            "baseline_side": "over",
            "quote_observed": QUOTE,
            "scheduled": START,
            "quote_start": START,
        }
        row = op.prediction(
            sport="tennis",
            event="atp_challenger:" + EVENT,
            player=f["identity"]["player_id"],
            stat=o["stat"],
            period=o["scope"],
            platform=o["platform"],
            offer=o["offer_id"],
            revision=o["revision"],
            line=f["line"],
            base=f["projection"],
            model="native",
            variant=audit.hook.version("sets"),
            baseline_at=BASE,
            known=STAMP,
            start=START,
            ref=f["id"],
            locator=f["id"],
            result=op.estimate(f["projection"], **evidence),
            quote=("balanced", o["sides"], QUOTE),
        )
        row.update(issued=STAMP, environment="production", quote_until=op.iso(op.ts(QUOTE) + 300))
        tail.attach(row, tail.triple(f), "posterior_sets", lambda f=f: tail.triple(f))
        body = {"registered": op.REGISTERED, "sealed": STAMP, "forecasts": [row]}
        page["rows"].append(
            {
                "batch": op.identity(row).hex(),
                "row": row,
                "digest": op.digest(body),
                "registered": op.REGISTERED,
                "sealed": STAMP,
                "count": 1,
                "seq": 0,
                "result": {"actual": 12345},
            }
        )
    return [page]


def test_exact_trio_and_sealed_same_law_without_reading_any_result():
    m, d, empty = fixture()
    proof = audit.report(m, d, empty, CUTOFF)
    assert proof["controls"] == 1 and "no_unique_same_revision" in proof["comparisons"]["sets"]
    pages = journal(d)
    a = audit.report(m, d, pages, CUTOFF)
    assert a["comparisons"]["sets"] == {"compatible": 1}
    for fact in pages[0]["rows"]:
        fact.pop("result")
    assert a == audit.report(m, d, pages, CUTOFF)
    pages[0]["rows"][0]["row"]["raw_candidate_over"] = 0.1
    with pytest.raises(ValueError, match="changed batch"):
        audit.report(m, d, pages, CUTOFF)


@pytest.mark.parametrize(
    "field,value",
    [
        ("players", PEOPLE[::-1]),
        ("input_cutoff", START),
        ("target_court", ["Clay", START, "a"]),
        ("history_hash", "b" * 64),
        ("scheduled", STAMP),
        ("latest_stat", QUOTE),
    ],
)
def test_verified_rows_can_still_be_unpairable(field, value):
    m, d, _ = fixture()
    pages = journal(d)
    fact = pages[0]["rows"][0]
    fact["row"]["evidence"][field] = value
    fact["digest"] = op.digest({"registered": op.REGISTERED, "sealed": STAMP, "forecasts": [fact["row"]]})
    r = audit.report(m, d, pages, CUTOFF)
    assert not r["comparisons"]["sets"].get("compatible")


@pytest.mark.parametrize(
    "change",
    [
        "period",
        "price",
        "offered",
        "raw_price",
        "label",
        "event",
        "identity",
        "format",
        "start",
        "withdrawn",
        "future",
        "stale",
        "grade",
        "withheld",
        "duplicate",
        "missing",
        "postgame",
    ],
)
def test_never_build_approximate_trio(change):
    m, d, pages = fixture()
    rows = m["board"]["records"]
    o = d["offers"][0]
    f = d["forecasts"][ff.offer_key(o)]
    if change == "period":
        rows[0]["market"]["period"] = "set1"
    if change == "price":
        rows[0]["offer"]["over"]["payout"] = 0.9
    if change == "offered":
        rows[0]["offer"]["under"]["offered"] = False
    if change == "raw_price":
        o["sides"]["under"]["multiplier"] = 1.4
    if change == "label":
        rows[-1]["market"]["stat_label"] = "Sets Won"
    if change == "event":
        rows[-1]["event"]["id"] = "different"
    if change == "identity":
        rows[-1]["player"]["id"] = PEOPLE[1]
    if change == "format":
        f["context_used"]["best_of"] = 5
    if change == "start":
        rows[-1]["event"]["lock_utc"] = QUOTE
    if change == "withdrawn":
        d["research"][ar.key(o)]["draw_withdrawn"] = True
    if change == "future":
        o["observed_at"] = CUTOFF
    if change == "stale":
        rows[0]["offer"]["seen_at"] = "2026-12-15T06:52:00Z"
    if change == "grade":
        rows[-1]["scout"]["read_rev"] = "new"
    if change == "withheld":
        rows[-1]["scout"]["p_over"] = None
    if change == "duplicate":
        rows.append(rows[0])
    if change == "missing":
        rows.pop()
    if change == "postgame":
        d["research"][ar.key(o)]["event"]["status"] = "retired"
    assert audit.report(m, d, pages, CUTOFF)["controls"] == 0
