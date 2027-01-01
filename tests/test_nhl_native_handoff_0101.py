"""A plain NHL board and one price attachment built for an unrelated board."""
import pytest

import board_handoff as bh
import league_ready as lr
import server
import supplemental_quotes as sq
import workspace_newsports as wn
import workspace_ready as wr
from tests.test_league_ready_1223 import site  # noqa: F401


@pytest.mark.parametrize("case", [
    "native", "copy", "own_pending", "comparison_rows", "novig_rows", "exchange_rows",
    "missing_due", "unbounded", "no_publication", "not_built", "expired", "exact",
])
def test_foreign_cache_keeps_only_unmodified_priced_snapshot_until_prompt_retry(site, monkeypatch, case):
    now = site["now"][0]
    monkeypatch.setattr(bh, "_NOTED", {})
    monkeypatch.setattr(wr, "_READY", {})
    monkeypatch.setattr(lr, "_first_page", lambda *_: None)
    lr._ASKED["nhl"] = now
    snap = wn._SNAP["nhl"]
    snap.update(pub=17, log=(), price_due=now + 30, history_until=now + 8, hold_rev=7)
    if case.endswith("_rows"):
        snap["body"] = snap["body"][:-1] + b',"' + case.encode() + b'":[{}]}'
    if case == "missing_due":
        del snap["price_due"]
    if case == "unbounded":
        snap["price_due"] = float("inf")
    if case == "no_publication":
        del snap["pub"]
    if case == "not_built":
        del snap["built_at"]
    if case == "expired":
        snap["price_due"] = now
    body = snap["body"]
    if case == "copy":
        body = memoryview(body).tobytes()
        assert body is not snap["body"] and body == snap["body"]
    raw = body if case in ("own_pending", "exact") else b'{"records":[]}'
    quoted = body if case == "exact" else b'{"records":[],"comparison_rows":[{}]}'
    sq._keep("nhl", raw, None, None, now, now + 1.25, quoted, now + 1.25)
    e = lr._keep(server, "nhl", body, snap, lr._sources("nhl", now))
    assert lr._READY.get("nhl") is e
    if case not in ("native", "exact"):
        assert e["unknown_prices"]
        assert "nhl" not in dict(bh._answers(server, now))
        return
    assert not e["unknown_prices"]
    end = now + (1.25 if case == "exact" else lr.UNKNOWN_S)
    assert e["until"] == end
    assert e["br"]
    assert lr._why_not("nhl", e, end - .001) is None
    assert bh._hockey_current(e, None, end - .001)
    offered = dict(bh._answers(server, end - .001))["nhl"]
    assert offered["until"] == end and offered["proof_until"] == now + 8
    assert "nhl" not in dict(bh._answers(server, end))
    snap["hold_rev"] = 23
    assert "nhl" not in dict(bh._answers(server, now))


def test_renewed_ladder_with_previous_board_cache(tmp_path, monkeypatch):
    from tests.test_pp_nhl_renewal_expiry_1226 import test_renewed_nhl_ladder_keeps_every_price_without_outliving_evidence
    monkeypatch.setattr(sq, "CACHE", {})
    sq._keep("nhl", b'{"records":[]}', None, None, 0, 10, b'{"records":[],"comparison_rows":[]}', 10)
    test_renewed_nhl_ladder_keeps_every_price_without_outliving_evidence(tmp_path, monkeypatch, 160)
