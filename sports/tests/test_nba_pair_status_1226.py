"""Only bounded reasons and counts for optional checked NBA pair data."""
import json

import pytest

from sports import listed_research, paired_games
from sports.tests.test_pair_games_1226 import slate, offers, send, run, PP, NOW


@pytest.mark.parametrize("case", ["ready", "disabled", "no_eligible", "identity", "wire_limit", "read_deadline"])
def test_pair_counts_private_and_regular_proof_unchanged(slate, monkeypatch, case):
    root, _ = slate
    rows = offers()
    if case == "disabled":
        monkeypatch.setenv("SPORTS_PAIRED_FORMS", "0")
    elif case == "no_eligible":
        rows.pop()
    elif case == "identity":
        rows[2][2] = "4"
    elif case == "wire_limit":
        saved = paired_games.extension

        def measured(*a, **kw):
            wire = saved(*a, **kw)
            size = len(json.dumps(dict(v=1, league="nba", at=NOW, token="0"*64, series=a[2]),
                                  separators=(",", ":")).encode())
            monkeypatch.setattr(listed_research, "WIRE_LIMIT", size + 1)
            return wire
        monkeypatch.setattr(paired_games, "extension", measured)
    elif case == "read_deadline":
        def timeout(*args):
            args[-1]["pair_state"] = "read_deadline"
            return {}
        monkeypatch.setattr(paired_games, "_read", timeout)
    send(root, PP, NOW, rows)
    proof = run(root, NOW)["research"]
    note = json.loads((root / "period-research.json").read_bytes())["leagues"]["nba"]
    assert note["pair_state"] == case
    assert len(proof["series"]) == 2 and "pair_state" not in proof
    assert note["pair_targets"] == int(case != "no_eligible")
    assert note["pair_matched"] == int(case in ("ready", "wire_limit", "read_deadline"))
    assert (case == "ready") == ("pair_games" in proof) == ("pair_bytes" in note)
    assert all(type(v) is int for k, v in note.items() if k.startswith("pair_") and k != "pair_state")
