"""The P1 comparison must never substitute, reissue or promote a forecast."""

import json
import os

import pytest

import history_point
from forecast_feedback import opportunity as op, workload_evidence
from scripts import opportunity_report
from sports import board_view, config, snapshots
from sports.model import fwdrec, n8r1, nba_p1_receipt as receipt
from sports.tests import test_n8r1_1214 as native
from sports.tests import test_n8r1_recheck_1214 as refresh

PLAYER = "nba:player:espn:42"
EVENT = native.EVENT
AT = native.AT
START = native.START
EARLY = "2026-12-15T17:59:50Z"
AS_OF = "2026-12-15T17:59:52Z"
BUILT = "2026-12-15T17:59:53Z"
PUBLISHED = "2026-12-15T17:59:56Z"
FINAL = "2026-12-15T23:20:00Z"
CUT = "2026-12-15T23:21:00Z"


def _files(tmp_path, mutate=None, stamp=PUBLISHED):
    root = tmp_path / "snapshots" / "nba"
    meta = dict(league="nba", version="ui-snap-1", as_of=AS_OF, built_at=BUILT)
    games = []
    for j in range(24, 0, -1):
        parts = dict(pts=j, reb=2, ast=3)
        games.append(dict(event_id="nba:espn:" + str(300+j), start_utc=f"2026-11-{j:02d}T01:30:00Z",
                          observed_at=f"2026-11-{j:02d}T04:55:00Z", participation="played",
                          parts=parts, record_ids={k: k + str(j) for k in parts},
                          values={k: sum(parts[c] for c in cs) for k, cs in receipt.MARKETS.items()}))
    games[1]["participation"] = "did_not_play"
    games[2]["values"]["pra"] = None  # no partial totals
    markets = []
    for stat in receipt.MARKETS:
        q = dict(record_id=stat, offer_id="o:" + stat, platform="underdog", line=2.5, variant="balanced",
                 promotional=False, scope="full_game", last_seen_at=EARLY, observed_at=EARLY, availability="open",
                 revision=2, sides=[dict(side=s, offered=True, price_format="none") for s in ("over", "under")])
        markets.append(dict(player_id=PLAYER, event_id=EVENT, scope="full_game", stat=stat,
                            key=EVENT+"|"+PLAYER+"|"+stat+"|full_game", quotes=[q]))
    hist = dict(meta, player_id=PLAYER, family="basketball", games=games)
    player = dict(meta, player_id=PLAYER, markets=markets, history=dict(games=len(games)),
                  events={EVENT: dict(start_utc=START, event_id=EVENT)})
    if mutate:
        mutate(player, hist)
    for folder, obj in (("players", player), ("history", hist), (None, meta)):
        path = root / folder / "nba_player_espn_42.json" if folder else root / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj), encoding="utf-8")
        os.utime(path, (op.ts(stamp), op.ts(stamp)))
    return markets, games


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(native, "PLAYER", PLAYER)
    monkeypatch.setattr(refresh, "PLAYER", PLAYER)
    monkeypatch.setattr(receipt, "REGISTERED", "2026-12-15T17:59:00Z")
    for env in ("SPORTS_NBA_P1_RECEIPTS", "SCOUT_OPPORTUNITY_TRIALS", "SCOUT_SETTLED_FEEDBACK",
                "SCOUT_OPPORTUNITY_NBA", "SPORTS_SHADOW_N8R1", "SPORTS_FWD_SETTLE"):
        monkeypatch.setenv(env, "1")
    return native._controls(tmp_path, monkeypatch)


def _page(tmp_path):
    code, page = workload_evidence.response(tmp_path, "nba", {"basis": "history"})
    assert code == 200
    return page


def _run(ctx, **kwargs):
    parent, upcoming, path, _ = ctx
    return n8r1.run(parent, upcoming, path=path, **kwargs)


def _settle(ctx, monkeypatch, verified=True):
    def result(_, sport, eid, pid, stat):
        assert sport == "nba" and eid == EVENT and pid == PLAYER
        parts = receipt.MARKETS.get(stat, (stat,))
        return ("played", 21., FINAL,
                [dict(stat=k, record_id=k+"1", observed_at=FINAL) for k in parts], None)

    facts = dict(status="final", start_utc=START, final_at=FINAL,
                 not_started=dict(seen_at="2026-12-15T18:45:00Z", observed_at=AT,
                                  record_id="scheduled") if verified else None,
                 first_live=dict(observed_at="2026-12-15T20:15:00Z", status="in_progress", record_id="live"))
    monkeypatch.setattr(fwdrec, "_event_facts", lambda *args: facts)
    monkeypatch.setattr(fwdrec, "_stat_result", result)
    out = fwdrec.settle(None, now=CUT, path=ctx[2], only_events=[EVENT])
    assert out["played"] == 8, out


def _group(page, stat="pra"):
    report = opportunity_report.evaluate([page], now=op.ts(CUT))
    return next(g for g in report["groups"] if g["stat"] == stat)


def test_real_recorder_uses_the_same_member_stat_and_original_seal(tmp_path, monkeypatch):
    ctx = _setup(tmp_path, monkeypatch)
    markets, games = _files(tmp_path)
    expected = board_view.player_rows(markets, games)
    result = _run(ctx)
    assert result["written"] == 8 and result["p1_diagnostic"]["matched"] == 4, result
    pending = _page(tmp_path)
    for f in pending["rows"]:
        row = f["row"]
        assert row["control"] == "research" and row["version"].startswith("research:nba8-1:")
        if row["stat"] not in receipt.MARKETS:
            assert "p1_reference" not in row
            continue
        point = receipt.validate(row, f["sealed"])
        reference = expected[EVENT+"|"+PLAYER+"|"+row["stat"]+"|full_game"]["point"]
        assert {k: point[k] for k in reference} == reference
        assert point["n"] == 20 and point["model"] == history_point.VERSION
        assert row["forecast_at"] == row["stored_control_at"] == AT
        assert not set(point) & {"side", "grade", "units", "p_over", "p_under"}
        assert fwdrec._forecast_content(row) == fwdrec._forecast_content(
            {k: v for k, v in row.items() if k != "p1_reference"})
    assert _group(pending)["p1_comparison"]["excluded"] == {"pending": 1}
    # A later snapshot cannot update or reseal an unchanged comparison.
    _files(tmp_path, stamp=CUT)
    assert _run(ctx)["unchanged"] == 8
    _settle(ctx, monkeypatch)
    completed = _page(tmp_path)
    assert [r["row"] for r in completed["rows"]] == [r["row"] for r in pending["rows"]]
    for f in completed["rows"]:
        row = f["row"]
        g = _group(completed, row["stat"])
        if row["stat"] not in receipt.MARKETS:
            assert "p1_comparison" not in g
            continue
        compare = g["p1_comparison"]
        assert not compare["automatic_release"] and not g["projection_review"]
        group = compare["original"]
        assert group["n"] == group["events"] == group["players"] == 1
        assert group["mae"]["history_p1"] == abs(row["p1_reference"]["projection"]-21)
        assert group["mae"]["nba8"] == abs(row["baseline"]-21)
        assert group["mae"]["n8r1"] == abs(row["candidate"]-21)
        assert compare["recomputed_at_recheck"]["n"] == 0


@pytest.mark.parametrize("mutation", [
    lambda p, h: h.update(as_of=START),
    lambda p, h: h.update(family="football"),
    lambda p, h: p.update(league="nfl"),
    lambda p, h: p.update(player_id="nba:player:espn:999"),
    lambda p, h: p["events"][EVENT].update(start_utc=CUT),
    lambda p, h: h["games"][0].update(event_id=EVENT),
    lambda p, h: h["games"][0].update(event_id="nfl:espn:123"),
    lambda p, h: h["games"][0].update(observed_at=CUT),
    lambda p, h: h["games"][0]["values"].update(pra=999),
    lambda p, h: h["games"][0].update(event_id=h["games"][3]["event_id"]),
    lambda p, h: p["markets"][0].update(scope="first_half"),
    lambda p, h: p["markets"][0]["quotes"][0].update(record_id="other"),
    lambda p, h: p["markets"][0]["quotes"][0].update(revision=3),
    lambda p, h: p["markets"][0]["quotes"][0].update(line=3.5),
    lambda p, h: p["markets"][0]["quotes"][0].update(source_stat="Points"),
    lambda p, h: p["markets"][0]["quotes"][0].update(availability="suspended"),
    lambda p, h: p["markets"][0]["quotes"][0].update(forecast_id="validated"),
    lambda p, h: p["markets"][0]["quotes"][0].update(promotional=True),
    lambda p, h: p["markets"][0]["quotes"][0].update(x={"wh": 1}),
    lambda p, h: p["markets"][0]["quotes"][0].update(last_seen_at=START),
    lambda p, h: p["markets"][0]["quotes"][0].update(observed_at=START),
    lambda p, h: p["markets"][0]["quotes"][0]["sides"][0].update(offered=False),
    lambda p, h: p["markets"][0]["quotes"][0]["sides"][0].update(multiplier=1.25),
])
def test_rejects_unmatched_or_unsafe_source_without_losing_control(tmp_path, monkeypatch, mutation):
    ctx = _setup(tmp_path, monkeypatch)
    _files(tmp_path, mutation)
    assert _run(ctx)["written"] == 8
    p = next(f["row"] for f in _page(tmp_path)["rows"] if f["row"]["stat"] == "pra")
    assert "p1_reference" not in p


@pytest.mark.parametrize("reason", ["disabled", "feedback_off", "before_registration", "file_limit",
                                    "player_limit", "budget", "full", "missing", "future_publication"])
def test_limits_cannot_displace_or_delay_capture(tmp_path, monkeypatch, reason):
    ctx = _setup(tmp_path, monkeypatch)
    if reason != "missing":
        _files(tmp_path, stamp=CUT if reason == "future_publication" else PUBLISHED)
    if reason == "disabled":
        monkeypatch.setenv("SPORTS_NBA_P1_RECEIPTS", "0")
    elif reason == "feedback_off":
        monkeypatch.setenv("SCOUT_OPPORTUNITY_NBA", "0")
    elif reason == "before_registration":
        monkeypatch.setattr(receipt, "REGISTERED", CUT)
    elif reason == "file_limit":
        monkeypatch.setattr(receipt, "MAX_FILE", 100)
    elif reason == "player_limit":
        monkeypatch.setattr(receipt, "MAX_PLAYERS", 0)
    elif reason == "budget":
        monkeypatch.setattr(receipt, "BUDGET", 0)
    elif reason == "full":
        calls = iter([True, False])
        monkeypatch.setattr(n8r1.Recorder, "_over_cap",
                            lambda self, n, size: next(calls, False))
    result = _run(ctx)
    assert result["written"] == 8, result
    if reason == "full":
        assert result.get("p1_no_space") == 1 and result["cap_skipped"] == 0
    else:
        assert all("p1_reference" not in f["row"] for f in _page(tmp_path)["rows"])


def test_verified_recheck_is_separate_and_unproven_clock_is_never_scored(tmp_path, monkeypatch):
    ctx = _setup(tmp_path, monkeypatch)
    _files(tmp_path)
    proof = refresh.scan(ctx, monkeypatch)
    assert _run(ctx, rechecked=proof)["written"] == 8
    _settle(ctx, monkeypatch)
    page = _page(tmp_path)
    group = _group(page)["p1_comparison"]
    assert group["original"]["n"] == 0
    assert group["recomputed_at_recheck"]["n"] == 1
    f = next(x for x in page["rows"] if x["row"]["stat"] == "pra")
    f["result"]["timing_unresolved"] = True
    invalid = _group(page)["p1_comparison"]
    assert invalid["excluded"] == {"result_unverified": 1}
    assert invalid["recomputed_at_recheck"]["n"] == 0
    f["result"]["timing_unresolved"] = False
    source = f["result"]["actual_start"]["not_started_source"]
    source["record_id"] = None
    assert _group(page)["p1_comparison"]["excluded"] == {"result_unverified": 1}
    source["record_id"] = "scheduled"
    f["result"]["result_sources"].pop()
    assert _group(page)["p1_comparison"]["excluded"] == {"result_unverified": 1}
    f["row"]["p1_reference"]["projection"] = 100.
    with pytest.raises(ValueError, match="changed batch"):
        _group(page)


def test_snapshot_serializer_and_expiration_between_issue_and_seal(tmp_path, monkeypatch):
    ctx = _setup(tmp_path, monkeypatch)

    def native_quotes(player, _):
        for m in player["markets"]:
            stat = m["stat"]
            offer = ctx[-1][stat]
            vars(offer).update(league="nba", source_stat=stat, availability="open",
                               rule_version="standard", listed_start_utc=START,
                               listed_time_kind="start", source_updated_at=None,
                               observed_at=EARLY, source_time_unknown=True, liquidity=())
            m["quotes"] = [snapshots.offer_view(stat, offer, dict(last_seen_at=EARLY, revision=2))]

    _files(tmp_path, native_quotes)
    times = iter(["2026-12-15T18:29:49Z", "2026-12-15T18:29:51Z"])
    monkeypatch.setattr(fwdrec, "_now", lambda: next(times, "2026-12-15T18:29:51Z"))
    result = _run(ctx)
    assert result["written"] == 8 and result["p1_diagnostic"]["matched"] == 1
    assert result["p1_expired"] == 1
    page = _page(tmp_path)
    assert all("p1_reference" not in f["row"] for f in page["rows"])
    assert _group(page)["p1_comparison"]["excluded"] == {"no_reference": 1}


def test_no_reference_can_be_backfilled_from_a_later_snapshot(tmp_path, monkeypatch):
    ctx = _setup(tmp_path, monkeypatch)
    assert _run(ctx)["written"] == 8
    _files(tmp_path, stamp="2026-12-15T18:00:24Z")
    proof = refresh.scan(ctx, monkeypatch)
    assert _run(ctx, rechecked=proof)["unchanged"] == 8
    assert all("p1_reference" not in f["row"] for f in _page(tmp_path)["rows"])


def test_void_and_push_never_become_wins(tmp_path, monkeypatch):
    from scripts import nba_p1_report
    records = [dict(event="E", player="P", history_p1=19., nba8=21., n8r1=22., line=20., actual=20.)]
    metrics = nba_p1_report._measure(records)
    assert metrics["pushes"] == 1 and metrics["decisions"] == 0 and not any(metrics["correct"].values())
    ctx = _setup(tmp_path, monkeypatch)
    _files(tmp_path)
    _run(ctx)
    _settle(ctx, monkeypatch)
    page = _page(tmp_path)
    f = next(x for x in page["rows"] if x["row"]["stat"] == "pra")
    f["result"].update(status="void", actual=None, void_reason="did_not_play")
    comparison = _group(page)["p1_comparison"]
    assert comparison["excluded"] == {"void": 1} and comparison["original"]["n"] == 0
