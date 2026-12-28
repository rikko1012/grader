import pytest

from gradecore import side_reliability as rel

KEY = ("soccer", "passes_attempted", "full_game", "v1")


def sample(**updates):
    r = dict(sport="soccer", period="full_game", stat="passes_attempted", side="over",
             line_type="standard", player_id="p", game_group="e", line_key="key",
             platform="pp", model_version="v1", sides_offered_basis="recorded",
             sides_offered='["over", "under"]', result_over="win", actual="13",
             forecast_at="2026-11-01T12:00:00Z", start_utc="2026-11-01T13:00:00Z",
             settled_at="2026-11-01T15:00:00Z", line="12", model_p_over=".48",
             model_p_under=".32", model_p_push=".2", source_outcome_disagree="",
             notes="sample=10", result_source="box")
    return dict(r, **updates)


def test_clock_and_decided_basis():
    r = next(rel.read_rows([sample()]))
    assert r[0] == KEY and r[8] == pytest.approx(.6)


@pytest.mark.parametrize("change", [
    dict(notes="sample=0"), dict(notes=""), dict(actual="12"), dict(line="nan"),
    dict(model_p_push=".1"), dict(source_outcome_disagree="true"),
    dict(sport="cs2", population="board_old_projection"),
    dict(result_source="bo3.gg provisional"), dict(sides_offered_basis="inferred"),
    dict(forecast_at="2026-11-01T13:00:00Z"), dict(forecast_at="2026-11-01T12:00:00"),
    dict(settled_at="2026-11-01T12:00:00Z")])
def test_invalid_evidence_excluded(change):
    assert not list(rel.read_rows([sample(**change)]))


def test_unique_previous_player_games_strictly_before_forecast():
    def r(event, end, key, y=13, player="p"):
        return KEY, event, player, 10, 20, end, 12, y, .6, key
    rows = [(KEY,e,player,1,2,end,12,y,.6,k) for _,e,player,_,_,end,_,y,_,k in [
        r("A",5,"app1"), r("A",6,"app2"), r("B",10,"late"),
        r("C",None,"missing"), r("D",6,"other",player="q"),
        r("E",7,"conflict",5), r("E",8,"contradiction",11)]]
    rows += [r("Z",30,"target")]*2
    key, group = next(rel.examples(rows))
    assert [g[4][2] for g in group if g[0]=="Z"] == [1/9]
    assert not any(g[0]=="E" for g in group)
    assert all(g[4][2] == 0 for g in group if g[0]!="Z")


def test_outcome_only_used_in_a_later_fold():
    pytest.importorskip("numpy")
    train = [(str(i),1,2,3,rel.features(.55,5,[]),i%2,.55) for i in range(300)]
    assert "insufficient" in rel.run(KEY,train[:-1],10)["status"]
    for late in (None,21,20,19):
        rows = train + [("a",11,13,late,rel.features(.6,5,[]),1,.6),
                        ("b",20,23,24,rel.features(.4,5,[]),0,.4)]
        result = rel.run(KEY,rows,10,step=10)
        assert [f["train"] for f in result["folds"]] == [300, 301 if late==19 else 300]
        assert result["status"] == "limited test sample"



def test_market_is_available_at_the_actual_forecast_or_excluded():
    def quote(clock):
        return sample(book_p_source="mc-1 consensus", book_p_at=clock,
                      book_p_over_novig=".53", settled_at="")
    rows = [quote("2026-11-01T12:00:01Z"), quote("2026-11-01T11:54:59Z")]
    assert rel.market_comparison(rows, 0) == []
    report = rel.market_comparison(rows+[quote("2026-11-01T11:55:00Z")], 0)
    assert report[0]["test"] == 1
    assert report[0]["market"]["mean_under"] == pytest.approx(.47)
