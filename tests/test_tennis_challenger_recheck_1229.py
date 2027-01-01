"""Clock-only revisions recheck private Challenger finals, never the ITF match."""
from copy import deepcopy
from datetime import datetime
import json
import time
from types import SimpleNamespace

import pytest

from offer_contracts import expansion_context, tennis_challenger_log as log
from sports import expansion_history as history, expansion_offers, expansion_research as work
from sports import tennis_challenger_recheck as review
from sports.tests.test_tennis_challenger_log_1229 import draw  # noqa: F401
from tests.test_tennis_dynamic_links_1226 import NOW, at


def revise(o, **change):
    return expansion_offers.finish({**{k: v for k, v in o.items() if k != "revision"}, **change})


def board(offers):
    stamp = offers[0]["observed_at"]
    return dict(sport="tennis", built_at=stamp, offers=offers, sources={"underdog": dict(ok=True, checked_at=stamp)})


@pytest.fixture
def pair(draw, monkeypatch, tmp_path):
    o, catalog, sets, totals = draw
    past = catalog[sets[0]["event_id"]]
    opponent = past["participants"][1]
    other_id = "tennis:underdog:aaaaaaaa-bbbb-cccc-dddd-ffffffffffff"
    monkeypatch.setitem(log._PLAYERS, other_id, (opponent["name"], opponent["id"]))
    a = revise(o, opponent=opponent["name"], start=at(170), source_updated_at=at(-10),
               forecast=None, identity_status="provider_only")
    b = revise(a, player_id=other_id, offer_id="two", player=opponent["name"], opponent=a["player"])
    old = board([a, b])
    members = {work.key(q): q for q in old["offers"]}
    players = {k: dict(identity=None, games=[], scope="set1", checked_at=at(),
                       _member_start=q["start"], fixture_binding=expansion_context.binding(q))
               for k, q in members.items()}

    def read(path, sig, player, stat, period, now):
        if player == log.athlete(a):
            return sets if period == "set1" else totals
        assert player == opponent["id"]
        scores = past["set_scores"][player]
        return [dict(sets[0], value=scores[0] if period == "set1" else sum(scores))]

    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(history, "history_games", read)
    monkeypatch.setattr(work, "now_utc", at)
    monkeypatch.setattr(work, "time", SimpleNamespace(monotonic=time.monotonic, time=lambda: NOW + 30))
    proofs = work._finish_challenger_logs(old["offers"], members, set(members), players, set(),
                                          lambda _: tmp_path / "canonical.db", {log.LEVEL: catalog},
                                          None, time.monotonic() + 5)
    doc = work.document("tennis", players, {}, {}, at(-86400))
    review.retain(doc, old, proofs, work.key, work.READ_LIMIT)
    doc = json.loads(json.dumps(doc))
    assert set(doc[review.FIELD]) == set(members)
    monkeypatch.setattr(history, "history_games", lambda *a: pytest.fail("cannot read canonical history on a request"))
    monkeypatch.setattr(work, "saved", lambda _: doc)
    current = board([revise(q, start=at(260), observed_at=at(20), source_updated_at=at(15), line=5.5)
                     for q in old["offers"]])
    return doc, old, current


@pytest.mark.parametrize("start,line", [(90, 3.5), (260, 5.5)])
def test_rechecked_log_keeps_both_starts_price_gates_and_grade(pair, start, line, monkeypatch):
    import form_projection
    import grade_every as grades
    import workspace_expansion as web

    doc, old, newer = pair
    current = board([revise(q, start=at(start), line=line) for q in newer["offers"]])
    original = deepcopy(doc)
    old_out = work.attach("tennis", old)
    assert all(e.get("athlete_log") and not e["identity"] for e in old_out["research"].values())
    proofs = doc.pop(review.FIELD)
    before = work.attach("tennis", current)
    assert not before["research"]
    doc[review.FIELD] = proofs
    after = work.attach("tennis", current)
    assert len(after["research"]) == 2 and not after.get("forecasts") and not after.get("model_points")
    assert review.FIELD not in after and doc == original
    for q in current["offers"]:
        key = work.key(q)
        row, old_row = after["research"][key], doc["players"][key]
        assert not row["identity"] and not row["games"] and not log.games(q, old_row["athlete_log"], NOW + 30)
        block = row["athlete_log"]
        assert block["as_of"] == old_row["athlete_log"]["as_of"] == at()
        assert block["binding"] == row["fixture_binding"] == expansion_context.binding(q)
        assert log.games(q, block, NOW + 30) and not log.games(q, block, NOW + min(start, 170))
    for attr in ("_LINKED", "_SNAP", "_TAG", "_WATCH"):
        monkeypatch.setattr(web, attr, {})
    monkeypatch.setattr(web.time, "time", lambda: NOW + 30)
    monkeypatch.setattr(form_projection, "attach", lambda *a: pytest.fail("no cross-level projections"))
    for flag in ("SCOUT_RESEARCH_SAMPLES_1226", "SCOUT_GRADE_EVERY", "EXPANSION_VIEW_ONLY"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")

    def build(reply):
        monkeypatch.setattr(grades, "_OUT", {})
        monkeypatch.setattr(web, "_current_document", lambda *a, **k: (reply, False))
        status, body = web._build(None, "tennis")
        assert status == 200
        return json.loads(grades.build("tennis", body, now=NOW + 30)[0])

    baseline, checked = build(before), build(after)
    assert len(checked["records"]) == 2
    for r in checked["records"]:
        sample = r.pop("research_sample")
        assert sample["competition"] == log.LEVEL and sample["line"] == line
        assert sample["until"] == int((NOW + min(start, 170)) * 1000)
        assert not r["slip_ok"] and not r["scout"]["grade"] and r["view_only"]
        status, card = web.line_doc(None, "tennis", "underdog", r["offer"]["offer_id"])
        assert status == 200 and not card["forecast"]
        assert card["history"]["research_note"] == log.NOTE and card["history"]["tally"] == sample["l10"]
    assert checked == baseline


@pytest.mark.parametrize("case", [
    "withdrawn", "absent", "renamed", "other_id", "same_name", "duplicate_offer", "reverse",
    "wrong_event", "wrong_series", "conflicting_clock", "retired", "tampered", "wrong_score",
    "missing_total", "prior_start", "prior_clock", "old_quote", "stale_log", "future_log",
    "failed", "carried", "newer_conflict", "linked", "schedule", "source_rollback", "revision",
    "damaged", "oversized", "unreviewed", "newer_withdrawal", "changed_label", "wrong_bound",
])
def test_conflict_or_refusal_on_either_side_blocks_the_pair(pair, case):
    doc, _, current = pair
    a, b = current["offers"]
    k = work.key(a)
    source = current["sources"]["underdog"]
    proof = doc[review.FIELD][k]
    facts = doc["players"][k]
    game = next(iter(proof["finals"].values()))
    edits = {"withdrawn": dict(withdrawn=True), "renamed": dict(player="Other Name"),
             "other_id": dict(offer_id="replacement"), "reverse": dict(opponent="Other Opponent"),
             "wrong_event": dict(event_id="tennis:underdog:121"), "wrong_series": dict(competition="ITF (W)"),
             "conflicting_clock": dict(start=at(280)), "source_rollback": dict(source_updated_at=at(-100)),
             "changed_label": dict(match="Other draw"), "unreviewed": dict(player_id="tennis:underdog:12")}
    if case in edits:
        current["offers"][0] = revise(a, **edits[case])
    elif case == "absent":
        current["offers"].pop()
    elif case == "same_name":
        current["offers"].append(revise(b, event_id="tennis:underdog:123", player_id="tennis:underdog:23"))
    elif case == "duplicate_offer":
        current["offers"].append(deepcopy(b))
    elif case == "retired":
        game["retired"] = True
    elif case == "tampered":
        proof["sets"][0]["value"] = 9
    elif case == "wrong_score":
        proof["totals"][0]["value"] += 1
    elif case == "missing_total":
        proof["totals"].pop()
    elif case == "prior_start":
        proof["quote"]["start"] = at(10)
    elif case == "prior_clock":
        proof["quote"]["observed_at"] = at(-300)
    elif case == "old_quote":
        source["checked_at"] = at(-320)
        for q in current["offers"]:
            q["observed_at"] = at(-320)
    elif case == "stale_log":
        facts["athlete_log"]["as_of"] = at(-1200)
    elif case == "future_log":
        facts["athlete_log"]["as_of"] = at(50)
    elif case == "failed":
        source["ok"] = False
    elif case == "carried":
        source["carried"] = 1
    elif case == "newer_conflict":
        facts["error"] = "ambiguous"
    elif case == "linked":
        facts["identity"] = {"player_id": "uncertain"}
    elif case == "schedule":
        facts["schedule_history"] = {"games": [{}]}
    elif case == "revision":
        a["revision"] = "bad"
    elif case == "damaged":
        proof["finals"] = None
    elif case == "oversized":
        proof["padding"] = "a" * review.MAX_BYTES
    elif case == "newer_withdrawal":
        facts["draw_withdrawn"] = True
    elif case == "wrong_bound":
        facts["athlete_log"]["binding"] = "wrong"
    assert not work.attach("tennis", current)["research"]


def test_only_latest_publication_may_contribute_and_no_displacement(pair):
    doc, old, current = pair
    proofs = doc.pop(review.FIELD)
    original = deepcopy(doc)
    review.retain(doc, old, proofs, work.key, len(json.dumps(doc)) + 1)
    assert doc == original and not work.attach("tennis", current)["research"]
    review.retain(doc, old, proofs, work.key, work.READ_LIMIT)
    assert work.attach("tennis", current)["research"]
    doc["players"].pop(next(iter(proofs)))
    assert not work.attach("tennis", current)["research"]


def test_raw_research_cache_expires_at_prior_start_and_rejects_clock_rollback(pair, monkeypatch):
    from sports import expansion_board as boards

    _, _, current = pair
    stamp = [NOW + 30]
    monkeypatch.setattr(work.time, "time", lambda: stamp[0])
    monkeypatch.setattr(boards, "datetime", SimpleNamespace(now=lambda zone: datetime.fromtimestamp(stamp[0], zone)))
    monkeypatch.setattr(boards, "_RESEARCH_BODIES", {})
    monkeypatch.setattr(boards, "_PREPARED", {"test": {"data": current, "expires": NOW + 260}})
    bound = boards.research_body("tennis", current)
    assert len(json.loads(bound)["research"]) == 2
    assert review.FIELD not in json.loads(bound)
    stamp[0] = NOW + 169
    assert boards.research_body("tennis", current) is bound
    stamp[0] += 1
    assert not json.loads(boards.research_body("tennis", current))["research"]
    boards._RESEARCH_BODIES.clear()
    stamp[0] = NOW + 30
    assert len(json.loads(boards.research_body("tennis", current))["research"]) == 2
    stamp[0] = NOW + 19
    assert not json.loads(boards.research_body("tennis", current))["research"]
