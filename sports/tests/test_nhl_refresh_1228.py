"""NHL collector advances while the analysis worker is between passes."""
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
import json
import sqlite3

import pytest

from sports.new_sports import current_quotes as cq, forecast, member, member_research, nhl_refresh, quotes, store
from sports.tests.test_nhl_pending_form_1226 import facts, NOW, at, UD


ENV = {member.SNAPSHOT_ENV: "1", member.switch_name("nhl"): "1", "SCOUT_MEMBER_WORKLOAD": "0"}


def capture(root, offers, seconds, app=UD, **changes):
    stamp = at(seconds)
    live = [dict(o, observed_at=stamp) for o in offers]
    data = quotes._inventory("nhl", app, stamp, dict(offers=live, received=len(live)))
    member.write(root / "nhl" / dict(member.SNAPSHOTS)[app], dict(data, **changes))


def worker(root, monkeypatch, *, damage=None, research=False):
    _, receipt, events, players, source = facts()
    o = receipt["shadow"]["offer"]
    receipt["inputs"] = [dict(used_for=["rate"], scope="full_game", known_at=at(-600),
                              value=i % 4, event_id=f"nhl:nhl:{800-i}",
                              start=at(-86400*(i+1))) for i in range(10)]
    if damage:
        damage(receipt)
    capture(root, [o], -120)
    monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp()-12)
    if research:
        monkeypatch.setattr(member_research.discover, "load", lambda *a: (events, players))
        store.append(root / "nhl/history.db", source)
    else:
        with closing(sqlite3.connect(root / forecast.DB_NAME)) as con, con:
            con.execute("CREATE TABLE forecasts(id, payload, sport, platform, offer_id, version, status, forecast_at)")
            con.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?)", ("nsf-"+"1"*32, json.dumps(receipt),
                        "nhl", UD, "a", forecast.VERSION, "ok", at(-115)))
    report = member.run(root, now=NOW, env=ENV, sports=["nhl"])
    assert report["status"] == "ok", report
    return o, report["sports"]["nhl"]["counts"]


def live(root, seconds, **options):
    return cq.current(root, "nhl", dict(ENV, **options), now=NOW+timedelta(seconds=seconds))


@pytest.mark.parametrize("research", [False, True])
def test_only_verified_games_survive_worker_gap_and_subsequent_price_change(tmp_path, monkeypatch, research):
    import workspace_newsports as web
    o, counts = worker(tmp_path, monkeypatch, research=research)
    original = live(tmp_path, 0)["rows"][0]
    assert ("forecast" in original) != research
    assert counts["nhl_verified_game_logs"] == 1
    path = tmp_path / "nhl" / nhl_refresh.NAME
    data = path.read_bytes()
    assert not any(field in data for field in (b'"forecast"', b'"projection"', b'"point"', b'"policy"',
                                              b'"line"', b'"revision"', b'"sides"', b'"chosen_side"'))
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: pytest.fail("DB opened during quote read"))
    capture(tmp_path, [o], 190)
    assert member.read_snapshot(tmp_path, "nhl", NOW+timedelta(seconds=200)) is None
    restored = live(tmp_path, 200)
    assert restored["analysis_at"] == at(0) and restored["built_at"] == at(190)
    assert restored["counts"]["nhl_verified_history"] == 1 and not restored["counts"]["rows_joined"]
    row, = restored["rows"]
    assert row.get("link") == (original.get("link") if research else dict(event_id="nhl:nhl:900", player_id="nhl:nhl:4"))
    assert set(row)-{"link"} == {"offer", "row_id", "no_forecast", "quote", "research_log"}
    assert row["quote"]["missing_reason"] == "refresh_pending"
    assert row["research_log"]["history_at"] == at(0)
    assert "point" not in row["research_log"]
    assert row["offer"]["observed_at"] == at(190)
    changed = dict(o, sides={"over": {"multiplier": 1.3}}, revision="c"*64, line=2.5)
    capture(tmp_path, [changed], 644)
    refreshed, = live(tmp_path, 783)["rows"]
    assert refreshed["research_log"] == row["research_log"]
    assert refreshed["offer"] == dict(changed, observed_at=at(644))
    assert not web._bare_problem(refreshed, "nhl", NOW.timestamp()+783)
    record = web._bare_record(refreshed, "nhl")
    assert record["history"]["l10"]["over"] == (0 if research else 2)
    assert record["player"]["id"] == row.get("link", row["offer"])["player_id"]
    assert record["research_only"] and not record["slip_ok"] and "point_estimate" not in record
    assert all(record["scout"][k] is None for k in ("grade", "projection", "side", "p_side", "units"))
    assert not member._validate_bare(refreshed, dict(rev="c"*64, line=2.5), "over",
                                     NOW+timedelta(seconds=783))["ok"]
    assert not live(tmp_path, 945)
    capture(tmp_path, [o], nhl_refresh.LIFE)
    assert "research_log" not in live(tmp_path, nhl_refresh.LIFE+1)["rows"][0]
    assert path.read_bytes() == data


def test_binding_rejects_changed_or_ambiguous_market_and_honors_retractions(tmp_path, monkeypatch):
    o, _ = worker(tmp_path, monkeypatch)
    for k, v in (("player_id", "nhl:underdog:123"), ("player", "Other"), ("event_id", "nhl:underdog:99"),
                 ("start", at(4400)), ("stat", "shots_on_goal"), ("role", "LW"), ("scope", "first_period"),
                 ("team", "CCC"), ("label", "Another"), ("offer_id", "b"), ("line", 2.5), ("revision", "d"*64)):
        capture(tmp_path, [dict(o, **{k:v})], 220)
        row, = live(tmp_path, 221)["rows"]
        assert "link" not in row and "research_log" not in row, k
    capture(tmp_path, [o, dict(o, line=3.5)], 225)
    assert not live(tmp_path, 226)["rows"]
    capture(tmp_path, [], 230)
    assert not live(tmp_path, 231)["rows"]
    capture(tmp_path, [o], 235, inventory_rows=2)
    assert live(tmp_path, 236) is None


def test_mid_pass_repricing_preserves_link_only_for_original_offer(tmp_path, monkeypatch):
    o, _ = worker(tmp_path, monkeypatch)
    prior, = live(tmp_path, 0)["rows"]
    moved = dict(o, revision="e"*64, sides={"under": {"multiplier": 1.4}})
    capture(tmp_path, [moved], 25)
    normal = live(tmp_path, 26, SCOUT_NHL_HISTORY_1228="0")["rows"][0]
    assert "research_log" in normal and "link" not in normal
    result = live(tmp_path, 26)
    assert result["counts"]["nhl_verified_links"] == result["counts"]["pending_history"] == 1
    assert result["rows"] == [dict(normal, link={k: prior["identity"][k] for k in nhl_refresh.IDS})]
    # The existing retired-ID path may carry a log but never a canonical ID.
    capture(tmp_path, [dict(moved, offer_id="b", line=2.5)], 27)
    assert "link" not in live(tmp_path, 28)["rows"][0]


def test_slate_size_and_conflicting_canonical_identity(tmp_path):
    _, receipt, *_ = facts()
    proof = receipt["identity"]
    worker_proofs = nhl_refresh.Proofs()
    rows = []
    games = [[f"nhl:nhl:{700-i}", at(-86400*(i+1)), 7, i % 4] for i in range(20)]
    for i in range(1067):
        pid = f"nhl:underdog:{i:08x}-04c9-11c7-ab34-131a6315a8bf"
        o = dict(receipt["shadow"]["offer"], player_id=pid, offer_id=f"line-{i}")
        evidence = dict(proof, player_id=f"nhl:nhl:{2000+i}", proof=dict(proof["proof"], provider_player_id=pid))
        row = member._bare_row("nhl", member.row_id("nhl", UD, o["offer_id"]), o, NOW)
        row["link"] = {k: evidence[k] for k in nhl_refresh.IDS}
        row["research_log"] = dict(row["link"], stat=o["stat"], scope=o["scope"], games=games)
        worker_proofs.observe(row, evidence, at(0))
        rows.append(row)
    path = tmp_path / "nhl"
    original = dict(schema=member.SCHEMA, sport="nhl", built_at=at(0), rows=rows,
                    source={"last_success": at(-20)}, feeds={UD: dict(state="ok", at=at(-120))})
    member.write(path / member.SNAPSHOT_NAME, original)
    assert worker_proofs.publish(path, original) == len(rows)
    assert (path / nhl_refresh.NAME).stat().st_size <= nhl_refresh.LIMIT
    capture(tmp_path, [r["offer"] for r in rows], 644)
    shown = live(tmp_path, 783)
    assert shown["counts"]["nhl_verified_history"] == 1067
    assert len(member._canon(shown)) < member.MAX_BYTES
    assert all(r["link"] == rows[int(r["offer"]["offer_id"][5:])]["link"] for r in shown["rows"])
    worker_proofs.observe(rows[-1], dict(evidence, player_id="nhl:nhl:99999"), at(0))
    assert worker_proofs.publish(path, original) == 1066
    after = live(tmp_path, 785)
    assert len(after["rows"]) == 1067 and after["counts"]["nhl_verified_history"] == 1066
    assert "link" not in next(r for r in after["rows"] if r["row_id"] == rows[-1]["row_id"])


@pytest.mark.parametrize("issue", ["roster", "stale_player", "stale_event", "stale_source", "duplicate",
                                   "current_game", "future_game", "wrong_provider", "other_source", "start", "role",
                                   "wrong_scope", "known_later"])
def test_proof_failures_never_become_game_logs(tmp_path, monkeypatch, issue):
    def damage(r):
        proof, games = r["identity"], r["inputs"]
        if issue == "roster":
            proof["proof"]["roster_basis"] = "inferred"
        if issue in ("stale_player", "stale_event"):
            proof["proof"][issue[6:]+"_observed_at"] = at(-member.SOURCE_MAX_AGE_S+401)
        if issue == "duplicate":
            games[0]["start"] = games[1]["start"]
        if issue == "current_game":
            games[0]["event_id"] = proof["event_id"]
        if issue == "future_game":
            games[0]["start"] = at(120)
        if issue == "wrong_provider":
            proof["proof"]["provider_player_id"] = "nhl:underdog:23"
        if issue == "other_source":
            proof["source"] = "another"
        if issue == "start":
            proof["source_start"] = at(86000)
        if issue == "role":
            proof["role"] = "C"
        if issue == "wrong_scope":
            games[0]["scope"] = "first_period"
        if issue == "known_later":
            games[0]["known_at"] = at(-22)
    o, _ = worker(tmp_path, monkeypatch, damage=damage)
    if issue == "stale_source":
        monkeypatch.setattr(member, "source_success", lambda *a: NOW.timestamp()-member.SOURCE_MAX_AGE_S+410)
        assert member.run(tmp_path, now=NOW, env=ENV, sports=["nhl"])["status"] == "ok"
    capture(tmp_path, [o], 410)
    row, = live(tmp_path, 411)["rows"]
    assert "research_log" not in row and "link" not in row


def test_supersession_kill_switch_cache_byte_limit_and_damaged_file(tmp_path, monkeypatch):
    o, _ = worker(tmp_path, monkeypatch)
    capture(tmp_path, [o], 300)
    doc = live(tmp_path, 301)
    assert "link" in doc["rows"][0]
    for switch in (nhl_refresh.SWITCH, "SCOUT_QUOTE_HISTORY"):
        assert "link" not in live(tmp_path, 302, **{switch: "0"})["rows"][0]
        assert "link" in live(tmp_path, 303)["rows"][0]
    path = tmp_path / "nhl" / nhl_refresh.NAME
    data = path.read_bytes()
    path.write_bytes(data[:-1])
    bare = live(tmp_path, 305)
    assert "research_log" not in bare["rows"][0]
    path.write_bytes(data)
    with monkeypatch.context() as local:
        local.setattr(member, "MAX_BYTES", len(member._canon(bare))+512)
        smaller = deepcopy(bare)
        nhl_refresh.restore(path.parent, smaller, at(0), NOW+timedelta(seconds=306))
        assert smaller == bare
    assert "link" in live(tmp_path, 307)["rows"][0]
    # A newer worker that refuses this identity retires even an intact old file.
    monkeypatch.setattr(member, "source_success", lambda *a: None)
    assert member.run(tmp_path, now=at(310), env=ENV, sports=["nhl"])["status"] == "ok"
    path.write_bytes(data)
    capture(tmp_path, [o], 505)
    assert "link" not in live(tmp_path, 510)["rows"][0]
