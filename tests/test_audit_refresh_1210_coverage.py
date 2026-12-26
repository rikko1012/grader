"""audit-refresh-1210: the admin source-health page (/admin/coverage) keeps each sport's source fetch, snapshot and page
ages apart, and words an error that a later good read followed as recovered (with its time), never as an outage."""
import json

import admin_coverage as ac

NOW = 1_796_929_835.0          # 2026-12-10 ~19:10:35 UTC


def _iso(t):
    return ac._iso(t)


def test_freshness_row_reports_three_ages_and_flags_the_one_over_its_limit():
    r = ac.freshness_row("NBA", _iso(NOW - 38 * 60), _iso(NOW - 9 * 60), NOW - 10, NOW, source_label="pick'em")
    assert (r["source_age_s"], r["snapshot_age_s"], r["page_age_s"]) == (2280.0, 540.0, 10.0)
    assert r["state"] == "stale" and r["detail"].startswith("pick'em fetch 38m · snapshot 9m · page 10s")
    assert r["detail"].endswith("over limit: source")
    ok = ac.freshness_row("NBA", NOW - 4 * 60, NOW - 3 * 60, NOW - 5, NOW)
    assert ok["state"] == "ok" and "over limit" not in ok["detail"]
    # a missing age is never fresh
    assert ac.freshness_row("NBA", None, NOW, NOW, NOW)["state"] == "stale"


def test_error_note_calls_an_error_recovered_only_when_a_later_good_read_proves_it():
    kind, text = ac.error_note("HTTP 404", NOW - 600, NOW - 60, NOW)
    assert kind == "recovered" and text.startswith("recovered: good read 60s ago (") and "after an error 10m ago" in text
    assert ac.error_note("HTTP 404", NOW - 60, NOW - 600, NOW)[0] == "ongoing"        # error after the last good read
    assert ac.error_note("HTTP 404", NOW - 60, None, NOW)[0] == "ongoing"
    assert ac.error_note("HTTP 404", NOW - 60, NOW - 60, NOW)[0] == "ongoing"         # same moment: not proven
    assert ac.error_note("HTTP 404", None, NOW - 60, NOW)[0] == "time_unknown"
    assert ac.error_note(None, NOW - 60, NOW, NOW) == (None, None)


def test_moneyline_rows_word_a_failing_source_with_its_error_time(monkeypatch):
    import moneyline
    st = {"kalshi": {"ok": False, "consecutive_failures": 2, "last_error": "HTTPError: 503", "quotes": 3,
                     "last_attempt": _iso(NOW - 30), "last_success": _iso(NOW - 900)},
          "polymarket": {"ok": True, "consecutive_failures": 0, "last_error": None, "quotes": 42,
                         "last_attempt": _iso(NOW - 5), "last_success": _iso(NOW - 5)}}
    monkeypatch.setattr(moneyline, "status", lambda: st)
    k, p = ac._moneyline(NOW)
    assert k["state"] == "failing" and k["error_state"] == "ongoing"
    assert k["detail"].startswith("error 30s ago (") and k["detail"].endswith("no good read since: HTTPError: 503")
    assert p["state"] == "ok" and p["error_state"] is None and p["detail"] is None


def _rec(platform, seen_at):
    return json.dumps({"offer": {"platform": platform, "seen_at": seen_at}}).encode()


def test_sports_rows_split_the_source_read_from_the_board_build(monkeypatch):
    """Live 2026-12-10 19:11Z: NBA PrizePicks (board) read 'ok, 13m' from the build time while its lines were last read
    38 min before. Now the board row is the newest source read, and a Freshness row gives all three ages."""
    import workspace_sports
    as_of = _iso(NOW - 9 * 60)
    snap = {"as_of": as_of, "at": NOW - 12, "props": {},
            "feeds": {"prizepicks": {"state": "ok", "at": as_of}, "underdog": {"state": "ok", "at": as_of}},
            "index": {("prizepicks", "1"): {"rec": _rec("prizepicks", _iso(NOW - 38 * 60))},
                      ("prizepicks", "2"): {"rec": _rec("prizepicks", _iso(NOW - 40 * 60))},
                      ("underdog", "3"): {"rec": _rec("underdog", _iso(NOW - 20 * 60))}}}
    monkeypatch.setitem(workspace_sports._SNAP, "nba", dict(snap, body=b"cached"))
    rows = ac._sports(None, "nba", NOW)
    fr = rows[0]
    assert fr["source"].startswith("Freshness") and fr["state"] == "stale"
    assert (fr["source_age_s"], fr["snapshot_age_s"], fr["page_age_s"]) == (38 * 60.0, 540.0, 12.0)
    pp = next(r for r in rows if r["source"] == "PrizePicks (board)")
    ud = next(r for r in rows if r["source"] == "Underdog (board)")
    assert pp["age_s"] == 38 * 60 and pp["state"] == "stale" and pp["snapshot_at"] == as_of
    assert ud["age_s"] == 20 * 60 and ud["state"] == "ok"
    page = ac.page({"at": _iso(NOW), "summary": {}, "rows": rows})
    assert "pick&#x27;em fetch 38m · snapshot 9m · page 12s" in page


def test_esports_boards_get_a_freshness_row(monkeypatch):
    import workspace_api as api
    snap = {"at": NOW - 20, "index": {}, "feeds": {b: {"state": "ok", "at": _iso(NOW - 120)} for b in api.BOOKS}}
    monkeypatch.setattr(api, "_SNAP", dict(snap, body=b"cached"))
    rows = ac._cs2(None, NOW)
    assert rows[0]["group"] == "CS2" and rows[0]["state"] == "ok"
    assert (rows[0]["source_age_s"], rows[0]["snapshot_age_s"], rows[0]["page_age_s"]) == (120.0, 20.0, 20.0)
