"""A newer combined capture must not invalidate a still-current older board."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from sports import expansion_board as board, expansion_ladder as ladder, expansion_images, pp_slate
from sports.contracts import parse_utc


START = parse_utc("2026-12-26T10:09:05.230530Z").timestamp()


def stamp(offset=0):
    return datetime.fromtimestamp(START+offset, timezone.utc).isoformat().replace("+00:00", "Z")


def fields(i):
    return dict(sport="soccer", platform="prizepicks", event_id="soccer:prizepicks:fixture",
                player_id="soccer:prizepicks:"+str(i), player=f"Athlete {i}", team="AA", teams=["AA", "BB"],
                start=stamp(600), match="AA vs BB", stat="shots", label="Shots", scope="full_game")


def rows(at):
    return [dict(fields(0), offer_id="99", revision="standard", variant="standard", observed_at=at)]


def fill(self, body, lid):
    for i in range(4):
        rungs = [["goblin", i+1.5, 1, str(100+i), self.at],
                 ["demon", i+2.5, 3, str(200+i), self.at]]
        self.groups[str(i)] = [fields(i), rungs]


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "1")
    monkeypatch.setattr(pp_slate, "enabled", lambda: True)
    monkeypatch.setattr(board, "pp_leagues_on", lambda: True)
    monkeypatch.setattr(board, "root", lambda _: tmp_path)
    monkeypatch.setattr(board.adapters, "PP_SOCCER_LEAGUES", {14: ("EPL", "eng.1")})
    monkeypatch.setattr(board.adapters, "prizepicks", lambda _, sport, at, lid: rows(at))
    monkeypatch.setattr(board, "pp_reduce", lambda *a: dict(seen=9, alt_seen=8, alt_kept=0))
    monkeypatch.setattr(expansion_images, "remember", lambda *a, **kw: None)
    monkeypatch.setattr(ladder.Capture, "add", fill)
    monkeypatch.setitem(ladder.MAX_EXTRAS, "soccer", 1)
    monkeypatch.setattr(board, "_RESEARCH_BODIES", {})
    monkeypatch.setattr(board, "_PREPARED", {})

    class Read:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def league(self, _):
            return dict(data=[], included=[])

    def capture(t, *, publish=False):
        Read.observed = stamp(t)
        monkeypatch.setattr(pp_slate, "Current", Read)
        offers, src = board._shared_pp("soccer")
        doc = dict(sport="soccer", sources={"prizepicks":src}, offers=offers, built_at=stamp(t), version=str(t))
        if publish:
            (tmp_path/"board.json").write_text(json.dumps(doc))
        return doc
    return capture


def sent(tmp_path, doc, offset):
    body = ladder.append(b'{"ordinary":true}', tmp_path, "soccer", doc, START+offset)
    parsed = json.loads(body)
    assert parsed["ordinary"] is True
    return parsed.get("pp_ladder") or {}


def test_an_inflight_slate_cannot_erase_or_restamp_the_published_one(tmp_path, source):
    a = source(0, publish=True)
    original = sent(tmp_path, a, 5)
    assert len(original["extra"]) == 1
    b = source(124)
    assert sent(tmp_path, a, 198) == original
    assert sent(tmp_path, b, 198)["at"] == stamp(124)
    assert sent(tmp_path, a, 299.9) == original
    assert sent(tmp_path, a, 300) == {}
    assert sent(tmp_path, b, 124-.1) == {}


def test_failed_or_repeated_publication_preserves_exact_active_generation(tmp_path, source):
    first = source(0, publish=True)
    for n in (75, 75, 150, 210):
        candidate = source(n)
        assert sent(tmp_path, first, 220)["at"] == stamp(0)
        assert sent(tmp_path, candidate, 220)["at"] == stamp(n)
    b = source(210, publish=True)
    c = source(225)
    assert sent(tmp_path, b, 230)["at"] == stamp(210)
    assert sent(tmp_path, c, 230)["at"] == stamp(225)
    assert len(list(tmp_path.glob("pp-alternates*.json"))) <= 2


def test_capture_and_delivery_report_verified_quotes_separately_from_groups(tmp_path, source):
    d = source(0, publish=True)
    source_receipt = d["sources"]["prizepicks"]["ladder"]
    assert source_receipt == {"state":"read", "at":stamp(0), "groups":4, "prices":8}
    delivery = sent(tmp_path, d, 3)
    assert delivery["state"] == "read"
    assert delivery["counts"] == dict(linked_groups=1, linked_prices=1, extra_groups=1, extra_prices=1,
                                      more_groups=2, more_prices=2, omitted_groups=0, omitted_prices=0)
    assert all([r[0] for r in group[-1]] == ["demon"] for group in delivery["extra"] + delivery["linked"])
    import base64, zlib
    more = zlib.decompress(base64.b64decode(delivery["more"])).splitlines()
    assert len(more) == 2 and all([r[0] for r in json.loads(line)[-1]] == ["demon"] for line in more)


@pytest.mark.parametrize("why", ["missing", "bad_json", "other_sport", "different_time", "wrong_count"])
def test_unmatched_receipt_cannot_imply_a_healthy_empty_or_reuse_other_quotes(tmp_path, source, why):
    d = source(0, publish=True)
    path = tmp_path/ladder.FILE
    payload = json.loads(path.read_text())
    if why == "missing":
        path.rename(tmp_path/"missing-file.fixture")
    elif why == "bad_json":
        path.write_text("{")
    else:
        if why == "other_sport":
            payload["sport"] = "tennis"
        if why == "different_time":
            payload["observed_at"] = stamp(1)
        if why == "wrong_count":
            payload["groups"].pop()
        path.write_text(json.dumps(payload))
    marker = sent(tmp_path, d, 10)
    assert marker["state"] == "unmatched" and marker["at"] == stamp(0)
    assert not any(marker.get(k) for k in ("linked", "extra", "more"))
    assert not any(marker["counts"].values())


def test_a_current_empty_is_distinct_from_a_failed_capture_and_from_disabled(tmp_path, source, monkeypatch):
    monkeypatch.setattr(ladder.Capture, "add", lambda *a: None)
    d = source(0, publish=True)
    assert d["sources"]["prizepicks"]["ladder"]["prices"] == 0
    assert sent(tmp_path, d, 10)["state"] == "empty"
    def fail(*args, **kwargs):
        raise ValueError("broken optional feed")
    monkeypatch.setattr(ladder.Capture, "add", fail)
    other = source(90)
    assert other["sources"]["prizepicks"]["ladder"] == {"state":"unread", "at":stamp(90)}
    assert sent(tmp_path, other, 100) == {}
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "0")
    assert "ladder" not in source(120)["sources"]["prizepicks"]
    assert not sent(tmp_path, d, 180)


def test_a_failed_side_write_neither_clears_the_old_data_nor_reports_new_quotes(tmp_path, source, monkeypatch):
    first = source(0, publish=True)
    def fail(*a, **kw):
        raise OSError("optional storage unavailable")
    monkeypatch.setattr(ladder.Capture, "save", fail)
    next_doc = source(120)
    assert next_doc["sources"]["prizepicks"]["ladder"]["state"] == "unread"
    assert next_doc["offers"] == rows(stamp(120))
    assert sent(tmp_path, first, 180)["at"] == stamp(0)
    assert not sent(tmp_path, next_doc, 180)


def test_size_limit_counts_only_the_groups_and_prices_actually_attached(tmp_path, source, monkeypatch):
    doc = source(0)
    answer = sent(tmp_path, doc, 5)
    no_more = dict(answer)
    no_more.pop("more")
    monkeypatch.setattr(ladder, "MAX_APPEND", len(json.dumps(no_more, separators=(",",":"))) + 30)
    smaller = sent(tmp_path, doc, 5)
    assert smaller["state"] == "limited" and "more" not in smaller
    assert smaller["counts"]["more_groups"] == smaller["counts"]["more_prices"] == 0
    assert smaller["counts"]["omitted_groups"] == 2 and smaller["counts"]["omitted_prices"] == 2
    assert len(smaller["extra"]) == len(smaller["linked"]) == 1
    monkeypatch.setattr(ladder, "MAX_APPEND", 5)
    assert not sent(tmp_path, doc, 5)


@pytest.mark.parametrize("bad", [dict(ok=False), dict(combined=False), dict(carried=1)])
def test_neither_old_slot_nor_counts_can_authorize_a_carried_or_failed_source(tmp_path, source, bad):
    d = source(0, publish=True)
    source(100)
    d["sources"]["prizepicks"].update(bad)
    assert not sent(tmp_path, d, 150)


def test_goblin_only_capture_is_healthy_and_does_not_consume_a_soccer_slot(tmp_path, source, monkeypatch):
    def only(self, body, lid):
        fill(self, body, lid)
        for _, rungs in self.groups.values():
            rungs.pop()
    monkeypatch.setattr(ladder.Capture, "add", only)
    doc = source(0)
    assert doc["sources"]["prizepicks"]["ladder"]["prices"] == 4
    marker = sent(tmp_path, doc, 5)
    assert marker["state"] == "empty"
    assert not any(marker["counts"].values())
