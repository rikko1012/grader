import json

from sports.new_sports import identity, capture_health


def test_cbb_verified_alias_and_exact_event_identity():
    now, start = "2026-12-12T14:00:00Z", "2026-12-12T18:00:00Z"
    event = dict(id="cbb:espn:E", source="espn", sport="cbb", start=start,
                 observed_at=now, status="scheduled",
                 teams=[dict(id="84", aliases=["IU"]), dict(id="77", aliases=["NU"])])
    person = dict(id="cbb:espn:5177691", sport="cbb", observed_at=now, name="David Terrell Jr.", team_id="84")
    offer = dict(sport="cbb", start=start, team="IND", opponent="NW", player="David Terrell",
                 player_id="P", event_id="E", platform="prizepicks")
    players, events, memo = [person], [event], {}

    def check(**kw):
        return identity.resolve(dict(offer, **kw), events, players, now=now, memo=memo)

    assert check()["player_id"] == person["id"]
    assert check(stat="reb") == check(stat="pts")
    assert check(player_id="P2")["proof"]["provider_player_id"] == "P2"
    assert not check(opponent="UCF")["resolved"]
    assert not check(player="David Terrell III")["resolved"]
    assert not check(start="2026-12-12T19:00:00Z")["resolved"]
    assert not check(sport="cfb")["resolved"]
    other = dict(person, id="cbb:espn:2")
    assert not identity.resolve(offer, events, [other], now=now)["resolved"]
    assert identity.resolve(offer, events, [person, dict(other, name="David Terrell")],
                            now=now)["reason"] == "ambiguous_identity"
    assert "ind" not in identity.team_keys(dict(event, sport="cfb"), event["teams"][0])
    assert "ind" not in identity.team_keys(event, dict(id="85", aliases=["IU"]))
    assert "ind" not in identity.team_keys(event, dict(id="84", aliases=["XY"]))


def test_health_ignores_partial_or_broken_report_and_keeps_only_metrics(tmp_path):
    assert capture_health.shadow_status(tmp_path) == {}
    data = dict(now="2026-12-12T14:00:00Z", capture_by_sport={"cbb": {"ok": 20, "other": "secret"}},
                errors=["secret"], phase_s={"capture": 56}, forecasts_attempted=21)
    path = tmp_path / "shadow-runs.jsonl"
    path.write_text("x"*80000 + "\n" + json.dumps(data) + "\n{broken\n{")
    got = capture_health.shadow_status(tmp_path)
    assert got["phase_s"]["capture"] == 56 and got["forecasts_attempted"] == 21
    assert got["capture_by_sport"] == {"cbb": {"ok": 20}}
    assert "secret" not in str(got)


def test_capture_commits_complete_and_partial_batches_after_receipts(tmp_path):
    import sqlite3
    from contextlib import closing
    from sports.new_sports import shadow, receipt_archive
    from sports.tests.test_new_sports_shadow_1211 import NOW, ON, build, iso, offer, receipts

    build(tmp_path, [offer(str(i), 10.5 + i) for i in range(35)])
    result = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50.0)
    assert result["forecasts_attempted"] == len(receipts(tmp_path)) == 35
    path = tmp_path / shadow.LEDGER
    with closing(sqlite3.connect(path)) as con:
        assert receipt_archive.live_bytes(path) == receipt_archive.live_bytes(path, connection=con)
        assert con.execute("SELECT count(*) FROM capture_attempts JOIN capture_outcomes "
                           "USING(offer_key,quote_hash) WHERE last_attempt=at AND status='ok'").fetchone()[0] == 35
    retry = shadow.run(tmp_path, env=ON, now=iso(NOW), rss=lambda: 50.0)
    assert retry["capture"]["recent_capture"] == 35 and retry["forecasts_attempted"] == 0
