"""A tennis log found by two exact names shows results only on the card. Made-up players."""
import workspace_expansion as web
from offer_contracts import tennis_player_log as log
from tests.test_own_form_1228 import copies, document
from tests.test_tennis_player_log_1226 import data as singles  # noqa: F401


def test_the_card_makes_no_projection_or_letter_of_it(singles, monkeypatch):
    doc = document(singles, monkeypatch)
    (facts,), o = doc["research"].values(), doc["offers"][0]
    assert copies()[0]["scout"]["projection"]                     # a reviewed player keeps his form number
    monkeypatch.setattr(log, "_PLAYERS", {})
    facts["athlete_log"]["name_link"] = dict(rule="name-1", provider=o["player_id"], event=o["event_id"], name=o["player"],
                                             rival=o["opponent"], athlete=facts["athlete_log"]["athlete"],
                                             rival_id=facts["athlete_log"]["athlete"] + "9")
    web._SNAP.clear()
    row, card, _ = copies()
    assert len(card["history"]["series"]) == 8
    for scout in (row["scout"], card["record"]["scout"]):
        assert not any(scout.get(k) for k in ("side", "p_side", "projection", "grade", "model_grade", "units"))
