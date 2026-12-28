"""Admin Auto-build audit only. No wager or provider settlement is observed."""
import itertools
import json

import pytest

import slip_audit


def log_row(kind, labels, book="prizepicks"):
    legs = [dict(sport="nba", book=book, row_id=str(i), stat="points", player="P" + str(i),
                 period="full_game", line=10.5, side="over", event="e" + str(i),
                 settle=dict(key=f"k{i}", ref={"id": str(i)}))
            for i in range(len(labels))]
    return dict(platform=book, entry_type=kind, decision_id="abc", legs=legs,
                at="2026-12-19T14:00:00Z", batch="b", position=1)


def page(tmp_path, kind, labels, book="prizepicks"):
    path = tmp_path / "autobuild.jsonl"
    path.write_text(json.dumps(log_row(kind, labels, book)) + "\n", encoding="utf8")
    raw = path.read_bytes()

    def read(rows):
        return {row["settle_key"]: {"result": labels[int(row["ref"]["id"])]} for row in rows}

    doc = slip_audit.page("autobuild", n=len(labels), limit=1, paths={"autobuild": path}, settlers={"nba": read})
    assert doc["next"] is None and doc["offset"] == 0 and len(doc["slips"]) == 1
    slip = doc["slips"][0]
    assert slip["id"] == "abc" and slip["used"] == {"batch": "b", "position": 1}
    assert slip["member"] is None and path.read_bytes() == raw
    assert [l["result"] for l in slip["legs"]] == list(labels)
    assert "_settle" not in json.dumps(doc)
    return slip


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
@pytest.mark.parametrize("size", [3, 4, 5, 6])
def test_one_miss_flex_is_no_proof_of_a_loss(tmp_path, book, size):
    s = page(tmp_path, "flex", ["hit"] * (size - 1) + ["miss"], book)
    assert s["result"] == "pending" and s["result_basis"] == "flex_terms_unknown"
    assert s["legs_complete"] and s["payout_status"] == "not_recorded"
    assert s["leg_counts"] == {"hit": size - 1, "miss": 1, "push": 0, "void": 0, "pending": 0}
    assert s["all_hit_result"] == "any_miss"


@pytest.mark.parametrize("book,kind", [("prizepicks", "power"), ("underdog", "standard"), ("prizepicks", "flex")])
def test_open_leg_is_not_closed_by_a_miss(tmp_path, book, kind):
    s = page(tmp_path, kind, ["miss", None, "hit"], book)
    assert s["result"] == "pending" and s["result_basis"] == "legs_pending"
    assert not s["legs_complete"] and s["leg_counts"]["pending"] == 1
    assert s["all_hit_result"] == "any_miss"


@pytest.mark.parametrize("kind,labels,expected,basis,metric", [
    ("power", ["miss","hit"], "lost", "all_or_nothing_miss", "any_miss"),
    ("flex", ["hit","hit","hit"], "won", "all_hit", "all_hit"),
    ("flex", ["miss","miss","miss"], "pending", "flex_terms_unknown", "any_miss"),
    ("flex", ["hit","push","hit"], "pending", "push_or_void", "push_or_void"),
    ("power", ["hit","void"], "pending", "push_or_void", "push_or_void"),
    ("power", ["miss","void"], "pending", "push_or_void", "any_miss"),
    ("power", ["hit",None], "pending", "legs_pending", "pending"),
    ("unknown", ["miss","hit"], "pending", "entry_terms_unknown", "any_miss"),
])
def test_draft_api(tmp_path, kind, labels, expected, basis, metric):
    s = page(tmp_path, kind, labels)
    assert (s["result"], s["result_basis"], s["all_hit_result"]) == (expected, basis, metric)
    assert s["legs_complete"] == (None not in labels)
    assert s["payout_status"] == "not_recorded"


def test_all_flex_permutations_and_partial_updates():
    for size in range(2,7):
        for labels in itertools.product(("hit","miss","push","void",None), repeat=size):
            s = slip_audit._draft_result("prizepicks", "flex", labels)
            assert s["result"] == ("won" if all(x == "hit" for x in labels) else "pending")
            assert s["legs_complete"] == (None not in labels)
            assert (s["all_hit_result"] == "any_miss") == ("miss" in labels)
            assert (s["all_hit_result"] == "all_hit") == (labels.count("hit") == size)
            assert sum(s["leg_counts"].values()) == size
            assert s["payout_status"] == "not_recorded"
    for results in ([], ["hit","reopened"], ["miss","unknown"]):
        assert slip_audit._draft_result("underdog","standard",results)["result_basis"] == "legs_pending"


def test_hub_and_tracked_are_separate():
    def row(source):
        return dict(source=source, book="underdog", entry_type="flex",
                    legs=[dict(sport="nba", result=r) for r in ("hit", "miss", "hit")])
    hub, tracked, studio = slip_audit._settle([row("hub"),row("tracked"),row("studio")], None)
    assert hub["result_basis"] == "flex_terms_unknown"
    for original in (tracked, studio):
        assert original == {**row(original["source"]), "result": "lost"}
