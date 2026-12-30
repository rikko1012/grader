"""NFL review holds must stay binding without stalling unrelated player cards."""
import json

import pytest

import grade_every as grades
import self_audit
import workspace_api as api
import workspace_listings as listings
from tests.test_current_player_grades_1229 import _expired, _get, _never_wait, _replace_rows


def _review(monkeypatch, book="prizepicks", *, which="unrelated", slow=False):
    p = _expired(monkeypatch, "nfl", book)
    old, main = json.loads(p.view["body"])["records"]
    # The unmodified inventory fixture gives its half and full game different
    # names. Both must be in this player's group to exercise the period check.
    old["player"] = dict(main["player"])
    assert old["market"]["period"] != main["market"]["period"]
    alias = dict(main, player=dict(main["player"], name=main["player"]["name"] + " Jr."),
                 offer=dict(main["offer"], platform="polymarket", offer_id="s-other"))
    other = dict(alias, player=dict(main["player"], id="nfl:player:espn:1234", key="other", name="Different Player"))
    held = alias if which == "alias" else other
    records = [held, old, main] if which != "last" else [old, main, held]
    _replace_rows(p, records)
    k = self_audit.rkey(held)
    p.snap["index"][k] = {} if slow else dict(rec=listings._dump(held))
    holds = {k: {"player": held["player"]["name"], "prop": self_audit.pkey(held), "line": held["offer"]["line"]}}
    if which == "main":
        holds[p.key] = {"player": main["player"]["name"]}
    monkeypatch.setattr(self_audit, "_CACHE", {})
    monkeypatch.setattr(self_audit, "holds_of", lambda sport: holds if sport == p.lg else {})
    p.holds = holds
    p.reviewed = api._held_body(p.lg, p.view["body"], p.snap)
    assert p.reviewed is not p.view["body"]
    assert next(r for r in json.loads(p.reviewed)["records"] if self_audit.rkey(r) == k)["scout"]["chance_withheld"]
    return p


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
@pytest.mark.parametrize(("which", "slow"), [("unrelated", False), ("last", False), ("unrelated", True)])
def test_unrelated_review_keeps_card_identical_to_audited_full_grade(monkeypatch, book, which, slow):
    p = _review(monkeypatch, book, which=which, slow=slow)
    monkeypatch.setattr(api, "std_ready", _never_wait)
    raw = api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1]
    real = grades.current_player_card
    boards = []

    def checked(sport, source, rid, body, board, groups, *args):
        assert board is p.reviewed and groups[0] is board
        boards.append(board)
        return real(sport, source, rid, body, board, groups, *args)

    monkeypatch.setattr(grades, "current_player_card", checked)
    status, answer = _get(p)
    assert status == 200 and boards == [p.reviewed]
    assert grades._OUT[p.lg, None] is p.old
    grades.board_body(p.lg, p.reviewed, wait=True)
    assert answer == grades.card_body(p.lg, *p.key, raw)


@pytest.mark.parametrize("case", ["main", "alias", "bad_name", "missing", "shift", "replaced",
                                  "wrong_source", "revision", "changed_card", "new_hold", "other_period",
                                  "missing_name", "stale_offsets", "scrubbed_books"])
def test_a_held_or_unverifiable_scope_still_waits_for_full_review(monkeypatch, case):
    p = _review(monkeypatch, which="alias" if case == "bad_name" else case)
    if case == "bad_name":
        next(iter(p.holds.values()))["player"] = "Different Player"
    if case == "other_period":
        half = json.loads(p.view["body"])["records"][1]
        # Key still binds if the provider supplied a different display name.
        p.holds[self_audit.rkey(half)] = {"player": "Unresolved"}
    if case == "missing_name":
        next(iter(p.holds.values())).pop("player")
    if case == "stale_offsets":
        groups = p.view["card_groups"][1]
        groups[grades._name("nfl", p.x["name"])][0] = (12, 19)
    if case == "scrubbed_books":
        held_key = next(iter(p.holds))
        next(iter(p.holds.values()))["player"] = p.x["name"]
        doc = json.loads(api._line_for(p.srv, p.lg, *p.key, (p.snap, p.view))[1])
        doc["books"].append(dict(platform=held_key[0], row_id=held_key[1], grade="A"))
        raw = listings._dump(doc)
        assert json.loads(self_audit.card_body(p.lg, *p.key, raw))["books"][-1]["grade"] is None
        monkeypatch.setattr(api, "_line_for", lambda *a: (200, raw))
    if case in ("missing", "shift", "replaced"):
        rows = json.loads(p.reviewed)["records"]
        if case == "missing":
            del rows[1]
        elif case == "shift":
            rows.reverse()
        else:
            rows[1]["offer"]["line"] += 1
        monkeypatch.setattr(api, "_held_body", lambda *a: listings._dump({"records": rows}))
    if case == "wrong_source":
        p.view["body"] = bytes(bytearray(p.view["body"]))
    if case == "changed_card":
        monkeypatch.setattr(self_audit, "card_body", lambda *a: bytes(bytearray(a[-1])))
    if case in ("revision", "new_hold"):
        generation = [71]
        original = grades.current_player_card
        monkeypatch.setattr(self_audit, "gen", lambda: generation[0])

        def reviewed(*args):
            result = original(*args)
            generation[0] += 1
            if case == "new_hold":
                p.holds[p.key] = {"player": p.x["name"]}
            return result

        monkeypatch.setattr(grades, "current_player_card", reviewed)
    waits = []
    monkeypatch.setattr(api, "std_ready", lambda *a, **kw: waits.append(kw) or False)
    assert _get(p)[0] == 404
    assert waits == [dict(card=p.key, published=(p.snap, p.view))]
