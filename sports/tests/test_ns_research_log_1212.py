from datetime import timedelta

from sports.new_sports import member, member_research, store
from sports.tests.test_new_sports_member_1211 import source_ok
from sports.tests.test_new_sports_shadow_1211 import NOW, build, game, iso, offer


def test_current_game_logs_without_estimates_require_exact_identity_and_period(tmp_path):
    build(tmp_path, [offer(), dict(offer("mismatch"), player="Pat Two"),
                     dict(offer("q1"), scope="first_quarter"), dict(offer("opp"), teams=["AAA", "XXX"])])
    source_ok(tmp_path, "wnba", NOW)
    # This correction first became available after the snapshot.
    late = game("p1", 0, pts=55)
    late["observed_at"] = late["known_at"] = iso(NOW + timedelta(minutes=5))
    store.append(tmp_path / "wnba" / "history.db", [late])
    doc = member.build(tmp_path, "wnba", now=iso(NOW))
    assert doc["counts"]["research_logs"] == 1
    assert doc["counts"]["rows_joined"] == 0 and len(doc["rows"]) == 4
    row, = [r for r in doc["rows"] if "research_log" in r]
    assert row["offer"]["offer_id"] == "o1" and "forecast" not in row and "policy" not in row
    assert [g[-1] for g in row["research_log"]["games"]] == [16] * 10
    source_ok(tmp_path, "wnba", False)
    assert not any("research_log" in r for r in member.build(tmp_path, "wnba", now=iso(NOW))["rows"])


def test_optional_log_never_displaces_offers_or_blocks_board(tmp_path, monkeypatch):
    build(tmp_path, [offer()])
    source_ok(tmp_path, "wnba", NOW)
    def broken(*a, **kw):
        raise OSError("history busy")
    monkeypatch.setattr(member_research, "attach", broken)
    doc = member.build(tmp_path, "wnba", now=iso(NOW))
    assert len(doc["rows"]) == 1 and doc["counts"]["research_unavailable"] == 1
    monkeypatch.undo()
    limited = member.build(tmp_path, "wnba", now=iso(NOW), max_bytes=len(member._canon(doc).encode())+16)
    assert len(limited["rows"]) == 1 and "research_log" not in limited["rows"][0]
